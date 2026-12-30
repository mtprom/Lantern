"""Runs under Umbrella's add-on context. No account secrets cross the bridge."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from functools import lru_cache

IMAGE = "https://image.tmdb.org/t/p/"
KINDS = {"movie": "movies", "tv": "shows"}


def art(path, size="w342"):
    return IMAGE + size + path if path else ""


def card(item, kind):
    title = item.get("title") or item.get("name")
    premiered = item.get("release_date") or item.get("first_air_date") or ""
    ids = item.get("external_ids", {})
    return dict(kind=kind, tmdb=item["id"], imdb=ids.get("imdb_id") or "",
                tvdb=ids.get("tvdb_id") or "", title=title, year=premiered[:4],
                premiered=premiered, plot=item.get("overview") or "",
                rating=round(item.get("vote_average") or 0, 1),
                poster=art(item.get("poster_path")), fanart=art(item.get("backdrop_path"), "w1280"),
                genres=item.get("genre_ids") or [g["id"] for g in item.get("genres", [])],
                language=item.get("original_language", ""))


def episode_card(show, ep):
    # A series status is never an episode bookmark, even if the same card is reused.
    show = {k: v for k, v in show.items() if k not in ("watched", "percent", "resume_seconds", "stamp")}
    return dict(show, kind="episode", tvshowtitle=show["title"],
                title=ep.get("name") or "Episode %s" % ep["episode_number"],
                season=ep["season_number"], episode=ep["episode_number"],
                premiered=ep.get("air_date") or "", plot=ep.get("overview") or "",
                thumb=art(ep.get("still_path"), "w500"), duration=(ep.get("runtime") or 0) * 60,
                rating=round(ep.get("vote_average") or 0, 1))


def discovery(kind, feed, options):
    today = date.today()
    field = "primary_release_date" if kind == "movie" else "first_air_date"
    params = {"sort_by": "popularity.desc"}
    if feed == "upcoming":
        params[field + ".gte"] = str(today + timedelta(days=1))
    else:
        params[field + ".lte"] = str(today)
    if feed == "recent":
        params[field + ".gte"] = str(today - timedelta(days=90))
        params["sort_by"] = field + ".desc"
        params["vote_count.gte"] = 10
    if feed == "rated":
        params.update({"sort_by": "vote_average.desc", "vote_count.gte": 300})
    if options.get("service"):
        params.update(watch_region="US", with_watch_providers=options["service"],
                      with_watch_monetization_types="flatrate")
    if options.get("year"):
        params["primary_release_year" if kind == "movie" else "first_air_date_year"] = options["year"]
    if options.get("genre"):
        params["with_genres"] = options["genre"]
    if options.get("language"):
        params["with_original_language"] = options["language"]
    return "discover/" + kind, params


@lru_cache(maxsize=1)
def client():
    from resources.lib.indexers.tmdb import TMDb
    return TMDb()


def tmdb(path, **query):
    import requests
    query.update(api_key=client().API_key, language="en-US")
    result = requests.get("https://api.themoviedb.org/3/" + path, params=query, timeout=(4, 9))
    result.raise_for_status()
    return result.json()


def trakt_data(path, body=None):
    from resources.lib.modules import trakt
    data = trakt.getTraktAsJson("https://api.trakt.tv/" + path, post=body, silent=True)
    if data is None:
        raise RuntimeError("Trakt unavailable")
    return data


def catalog(request):
    kind, feed = request["kind"], request["feed"]
    filters = request.get("filters", {})
    page = request.get("page", 1)
    if feed == "search":
        path, params = "search/" + kind, {"query": request["term"]}
    elif feed == "similar":
        path, params = "%s/%d/recommendations" % (kind, int(request["tmdb"])), {}
    elif feed == "trending":
        path, params = "trending/%s/week" % kind, {}
    elif feed == "watched":
        return trakt_page(KINDS[kind] + "/watched/weekly", page)
    else:
        path, params = discovery(kind, feed, filters)
    data = tmdb(path, page=page, **params)
    items = [card(i, i.get("media_type", kind)) for i in data["results"]
             if i.get("media_type", kind) in KINDS and not i.get("adult")]
    return {"items": items, "more": page < min(500, data.get("total_pages", 1))}


def watched(item):
    from resources.lib.modules import playcount
    imdb, tvdb = item.get("imdb"), item.get("tvdb")
    if item["kind"] == "movie":
        return playcount.getMovieOverlay(playcount.getMovieIndicators(), imdb) == "5"
    if item["kind"] == "tv":
        seasons = playcount.getSeasonIndicators(imdb, tvdb, tmdb=str(item["tmdb"]))
        return bool(seasons and playcount.getTVShowOverlay(seasons[1], imdb, tvdb) == "5")
    indicators = playcount.getTVShowIndicators()
    return playcount.getEpisodeOverlay(indicators, imdb, tvdb, item["season"], item["episode"],
                                       str(item["tmdb"])) == "5"


@lru_cache(maxsize=50)
def metadata(kind, ident):
    return tmdb("%s/%d" % (kind, int(ident)), append_to_response="credits,external_ids,videos")


def attach_resume(items):
    """Read the same bookmark stores used by the player, once per page."""
    if not items or items[0]["kind"] == "tv":
        return
    from resources.lib.modules import control, trakt
    episode = items[0]["kind"] == "episode"
    if control.setting("scrobble.source") == "1" and trakt.getTraktCredentialsInfo():
        from resources.lib.database import traktsync
        rows = traktsync.fetch_bookmarks("", ret_all=True, ret_type="episodes" if episode else "movies")
        if not isinstance(rows, list):
            return
    else:
        from resources.lib.database import watchedcache
        rows = (watchedcache.get_episodes_in_progress() if episode
                else watchedcache.get_movies_in_progress())
    apply_resume(items, rows, int(control.setting("markwatched.percent") or 85))


def apply_resume(items, rows, cutoff):
    def marker(row):
        # Movies and episodes come from separate stores. Episode IDs use the
        # parent show, season and episode, never the episode's own TMDB ID.
        tmdb = row.get("tmdb") or row.get("tmdb_id")
        if not tmdb or str(tmdb) == "0":
            return None
        return (str(tmdb), int(row.get("season") or 0), int(row.get("episode") or 0))

    points = {}
    for row in rows:
        try:
            percent = float(row.get("progress") or row.get("resume_point") or 0)
            seconds = float(row.get("curr_time") or 0)
            ident = marker(row)
            if not ident or not 0 < percent < cutoff or (not seconds and percent < 2):
                continue
            stamp = str(row.get("paused_at") or row.get("last_played") or "")
            if ident not in points or stamp > points[ident][0]:
                points[ident] = (stamp, percent, seconds)
        except (TypeError, ValueError):
            continue
    for item in items:
        point = points.get(marker(item))
        if point:
            item["percent"] = point[1]
            if point[2] > 0:
                item["resume_seconds"] = point[2]


def details(request):
    item = request["item"]
    kind = "movie" if item["kind"] == "movie" else "tv"
    data = metadata(kind, item["tmdb"])
    result = card(data, kind)
    result.update(cast=[actor["name"] for actor in data["credits"]["cast"][:8]],
                  duration=(data.get("runtime") or (data.get("episode_run_time") or [0])[0]) * 60,
                  seasons=[(s["season_number"], s["name"]) for s in data.get("seasons", [])
                           if s.get("episode_count") and s["season_number"] > 0],
                  genre=[g["name"] for g in data.get("genres", [])])
    if item["kind"] == "episode":
        ep = tmdb("tv/%d/season/%d/episode/%d" % (int(item["tmdb"]), int(item["season"]), int(item["episode"])))
        result = episode_card(result, ep)
    videos = data.get("videos", {}).get("results", [])
    result["trailer"] = next((v["key"] for v in videos if v.get("site") == "YouTube"
                              and v.get("type") == "Trailer" and v.get("key")), "")
    result["watched"] = watched(result)
    attach_resume([result])
    return result


def episodes(request):
    item = request["item"]
    data = tmdb("tv/%d/season/%d" % (int(item["tmdb"]), int(request["season"])))
    items = [episode_card(item, ep) for ep in data["episodes"]]
    attach_resume(items)
    return {"items": items}


def enrich(row):
    try:
        src = row.get("movie") or row.get("show") or row
        kind = "movie" if "movie" in row or row.get("type") == "movie" else "tv"
        data = metadata(kind, src["ids"]["tmdb"])
        item = card(data, kind)
        item["duration"] = (data.get("runtime") or 0) * 60
        if row.get("episode"):
            ep = row["episode"]
            item = episode_card(item, dict(episode_number=ep["number"], season_number=ep["season"],
                                          name=ep.get("title"), overview=ep.get("overview"),
                                          runtime=ep.get("runtime"), air_date=(ep.get("first_aired") or "")[:10]))
        item.update(percent=float(row.get("progress") or 0), stamp=row.get("paused_at") or "")
        return item
    except (KeyError, ValueError, TypeError):
        return None


def enrich_rows(rows):
    with ThreadPoolExecutor(max_workers=4) as pool:
        return [i for i in pool.map(enrich, rows) if i]


def trakt_page(path, page, raw_kind=""):
    query = "?extended=full&page=%d&limit=20" % page
    rows = trakt_data(path + query)
    if raw_kind:
        rows = [{raw_kind: i} for i in rows]
    return {"items": enrich_rows(rows), "more": len(rows) == 20}


def personal(request):
    feed, page = request["feed"], request.get("page", 1)
    if feed in ("personal", "liked"):
        path = "users/me/lists" if feed == "personal" else "users/likes/lists"
        rows = trakt_data(path + "?page=%d&limit=20" % page)
        lists = [row.get("list", row) for row in rows]
        return {"items": [dict(kind="list", title=i["name"], ident=i["ids"]["trakt"],
                               owner=i["user"]["ids"]["slug"]) for i in lists], "more": len(rows) == 20}
    if feed == "list":
        from urllib.parse import quote
        path = "users/%s/lists/%d/items" % (quote(request["owner"], safe=""), int(request["ident"]))
        return trakt_page(path, page)
    if feed == "recommendations":
        kind = request["kind"]
        return trakt_page("recommendations/" + KINDS[kind], page, "movie" if kind == "movie" else "show")
    return trakt_page({"watchlist": "sync/watchlist", "history": "sync/history",
                       "progress": "sync/playback"}[feed], page)


def progress(connected):
    if connected:
        return personal({"feed": "progress"})["items"]
    from resources.lib.database import watchedcache
    rows = []
    for i in watchedcache.get_movies_in_progress() + watchedcache.get_episodes_in_progress():
        kind = "show" if i["media_type"] == "episode" else "movie"
        row = {kind: {"ids": {"tmdb": i["tmdb_id"]}}, "progress": i["resume_point"],
               "paused_at": int(i["last_played"])}
        if kind == "show":
            row["episode"] = {"season": i["season"], "number": i["episode"], "title": i["title"]}
        rows.append(row)
    return enrich_rows(sorted(rows, key=lambda r: r["paused_at"], reverse=True)[:20])


def next_episodes(connected):
    from resources.lib.menus.episodes import Episodes
    menu = Episodes(notifications=False)
    rows = (menu.trakt_progress_list(menu.progress_link, menu.trakt_user, menu.lang)
            if connected else menu.local_progress_list()) or []
    result = []
    for i in sorted(rows, key=lambda x: x.get("lastplayed") or "", reverse=True):
        if (not i.get("tmdb") or i.get("unaired") == "true"
                or i.get("season") in (None, "") or not i.get("episode")):
            continue
        item = {k: i.get(k) or "" for k in ("tmdb", "imdb", "tvdb", "year", "poster", "fanart", "thumb",
                                              "plot", "title", "tvshowtitle", "premiered", "season", "episode")}
        item.update(kind="episode", duration=int(i.get("duration") or 0), percent=0,
                    season=int(i["season"]), episode=int(i["episode"]))
        result.append(item)
    return result[:30]


def watchlist(request):
    from resources.lib.modules import control
    if control.setting("trakt.readonly") == "true":
        raise PermissionError()
    item = request["item"]
    kind = "movies" if item["kind"] == "movie" else "shows"
    key = "deleted" if request["remove"] else "added"
    path = "sync/watchlist" + ("/remove" if request["remove"] else "")
    response = trakt_data(path, {kind: [{"ids": {"tmdb": int(item["tmdb"])}}]})
    return response.get(key, {}).get(kind, 0) > 0 or bool(response.get("existing", {}).get(kind))


def dispatch(request):
    command = request["command"]
    if command in ("next", "progress"):
        from resources.lib.modules import trakt
        function = next_episodes if command == "next" else progress
        if trakt.getTraktCredentialsInfo():
            try:
                return function(True)
            except (RuntimeError, TimeoutError):
                pass
        return function(False)
    return {"catalog": catalog, "personal": personal, "details": details, "episodes": episodes,
            "watchlist": watchlist}[command](request)


def serve(params):
    """Take one request from the home window, consuming its single-use ticket."""
    import xbmcgui
    import xbmc
    key = params.get("ticket", "")
    if not re.fullmatch(r"ln\.data\.[0-9a-f]{32}", key):
        return
    home = xbmcgui.Window(10000)
    data = home.getProperty(key)
    if not data:
        return
    home.clearProperty(key)
    try:
        reply = {"result": dispatch(json.loads(data))}
        encoded = json.dumps(reply, separators=(",", ":"))
    except Exception as exc:
        xbmc.log("Lantern catalog unavailable (%s)" % type(exc).__name__, xbmc.LOGWARNING)
        encoded = '{"error":true}'
    if home.getProperty(key + ".waiting"):
        home.setProperty(key + ".result", encoded)
