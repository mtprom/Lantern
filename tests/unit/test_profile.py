import copy
import json

import pytest
from conftest import ROOT
from lantern import profile as p

GOOD = {
    "version": 1, "name": "Living room",
    "sources": [{"name": "Movies", "url": "smb://NAS/movies", "content": "movies", "username": "u", "password": "p"}],
    "settings": {"locale.language": "resource.language.en_gb"}, "autoplay": None,
}


def with_source(**changes):
    out = copy.deepcopy(GOOD)
    out["sources"][0].update(changes)
    return out


def with_top(**changes):
    return {**copy.deepcopy(GOOD), **changes}


GOODS = [
    GOOD, {"version": 1, "sources": [], "settings": {"screensaver.time": 5}},
    with_source(url="nfs://10.0.0.2/export/My Films/", username="", password=""),
    with_source(url="davs://cloud.example:8443/dav/a%20b/"), with_source(url="http://10.0.0.2"),
    with_source(url="smb://[fe80::1]/x/"), with_source(url="smb://nas/a;b#c/"), with_top(autoplay="first"),
    with_top(live_tv="https://example.com/get.php?username=u&password=p&type=m3u_plus"),
    {"version": 1, "sources": [], "live_tv": "HTTP://Example.com:8080"},
]
# Refused by both the parser and the schema.
BADS = [
    [], {}, with_top(version=2), with_top(version="1"), with_top(extra=1), with_top(sources=[]) | {"settings": {}},
    with_source(url="sftp://nas/x/"), with_source(url="file:///etc/"), with_source(url="plugin://x/"),
    with_source(url="smb://u:p@nas/x/"), with_source(url="smb://nas/"), with_source(url="smb://nas"),
    with_source(url="http://nas/x|User-Agent=a"), with_source(url="http://nas/x?y=1"), with_source(url="/sdcard/"),
    with_source(url="smb:\\\\nas\\x"), with_source(content="games"), with_source(name=" "), with_source(name="x" * 81),
    with_source(name=3), with_source(password="x", username=""), with_source(url="nfs://nas/x/"), with_source(foo=1),
    with_source(url="smb://nas/" + "x" * 1024), with_top(settings={"services.webserver": True}),
    with_top(settings={"locale.language": "plugin.video.x"}), with_top(settings={"screensaver.time": 0}),
    with_top(settings={"videolibrary.updateonstartup": "yes"}), with_top(autoplay="smb://nas/x"),
    with_top(sources=[GOOD["sources"][0]] * 33),
    with_top(live_tv=""), with_top(live_tv=None), with_top(live_tv="ftp://example.com/x"), with_top(live_tv="plugin://x/"),
    with_top(live_tv="/sdcard/list.m3u"), with_top(live_tv="http://u:p@example.com/x"), with_top(live_tv="http://example.com/x|a=b"),
    with_top(live_tv="http://example.com/a b"), with_top(live_tv="http://example.com/" + "x" * 2048),
]
# Refused by the parser only; a schema cannot say these.
STRICTER = [
    with_top(version=1.0), with_source(url="smb://na s/x/"), with_source(url="smb://nas:0/x/"),
    with_source(url="smb://nas:99999/x/"), with_source(url="smb://nas:/x/"), with_source(url="smb://-nas/x/"),
    with_source(url="smb://[::zz]/x/"), with_source(url="smb://nas/../x/"), with_source(url="http://nas/%2e%2E/x/"),
    with_source(url="http://nas/%zz/"), with_source(url="http://nas/a%0d%0ab/"), with_source(name="a\nb"),
    with_source(password="a\x00"), with_source(name="a\u202eb"), with_source(name="\ud800"),
    with_top(live_tv="http://exa$mple.com/"), with_top(live_tv="http://example.com:0/"),
    with_top(sources=[GOOD["sources"][0], dict(GOOD["sources"][0], name="B", url="smb://nas/movies/")]),
    with_top(sources=[GOOD["sources"][0], dict(GOOD["sources"][0], url="smb://nas/movies/b/", password="other")]),
]


@pytest.fixture(scope="module")
def schema():
    jsonschema = pytest.importorskip("jsonschema")
    text = json.loads((ROOT / "distro" / "profile.schema.json").read_text())
    jsonschema.Draft202012Validator.check_schema(text)
    return jsonschema.Draft202012Validator(text)


@pytest.mark.parametrize("obj", GOODS)
def test_good(obj, schema):
    p.parse(json.dumps(obj))
    schema.validate(obj)


@pytest.mark.parametrize("obj", BADS, ids=range(len(BADS)))
def test_bad_in_both(obj, schema):
    with pytest.raises(p.ProfileError):
        p.parse(json.dumps(obj))
    assert not schema.is_valid(obj)


@pytest.mark.parametrize("obj", STRICTER, ids=range(len(STRICTER)))
def test_parser_is_stricter(obj):
    with pytest.raises(p.ProfileError):
        p.parse(json.dumps(obj))


def test_schema_and_parser_list_the_same_settings(schema):
    assert set(schema.schema["properties"]["settings"]["properties"]) == set(p.SETTINGS)


def test_normalised_output_is_valid_and_stable(schema):
    for obj in GOODS:
        first = p.parse(json.dumps(obj))
        schema.validate(first.to_dict())
        again = p.parse(json.dumps(first.to_dict()))
        assert again == first and again.content_hash() == first.content_hash()


@pytest.mark.parametrize("text", [
    b"", b"{", b"\xff\xfe", b'{"version":1,"version":1,"sources":[]}', b"[" * 60000,
    b'{"version":1,"sources":[],"settings":{"screensaver.time":NaN}}', b" " * (p.MAX_BYTES + 1), b"9" * 5000])
def test_bad_text(text):
    with pytest.raises(p.ProfileError):
        p.parse(text)


def test_hash_ignores_spelling_but_not_meaning():
    base = p.validate(GOOD).content_hash()
    same = {k: GOOD[k] for k in reversed(list(GOOD))}
    same["sources"] = [dict(GOOD["sources"][0], url="SMB://nas//movies/")]
    del same["autoplay"]
    assert p.parse(json.dumps(same, indent=4)).content_hash() == base
    assert p.validate(with_source(password="q")).content_hash() != base


def test_urls():
    n = p.normalise_url
    assert n("HTTP://Host:080/a b/ü") == "http://host:80/a%20b/%C3%BC/"
    assert n("dav://h/a%20b") == "dav://h/a%20b/"
    assert n("smb://h/a%20b/ü") == "smb://h/a%20b/ü/"
    assert p.split_url("smb://[fe80::1]:99/a/b/") == ("smb", "fe80::1", 99, "/a/b/")
    assert p.lookup_key("http://h:81/a/b/") == "http://h/a"
    assert p.lookup_key("http://h/") == "http://h/"


def test_password_never_in_messages_or_repr():
    prof = p.validate(with_source(password="hunter2secret"))
    assert "hunter2secret" not in repr(prof) and "hunter2secret" not in str(prof.sources[0])
    for change in ({"content": "x"}, {"url": "smb://nas"}, {"username": ""}, {"password": "hunter2secret\n"}):
        with pytest.raises(p.ProfileError) as err:
            p.validate(with_source(**{"password": "hunter2secret", **change}))
        assert "hunter2" not in str(err.value)


def test_playlist_address():
    def live(url):
        return p.validate(with_top(live_tv=url))
    assert live("HTTPS://Example.com:0443/Get//a%20b/ü?T=A").live_tv == "https://example.com:443/Get//a%20b/%C3%BC?T=A"
    assert live("http://tv.example.com/x").hosts == ["nas", "tv.example.com"]
    assert "Example" not in repr(live("http://Example.com/")) and "example.com" not in str(live("http://example.com/"))
    assert "live_tv" not in p.validate(GOOD).to_dict()  # so hashes of older profiles stay the same
    assert live("http://a/").content_hash() != live("http://b/").content_hash()
    for bad in ("http://hunter2:x@a/", "http://a/hunter2 x", "hunter2", "http://a/hunter2\n", "http://hunter2$/"):
        with pytest.raises(p.ProfileError) as err:
            live(bad)
        assert "hunter2" not in str(err.value)
