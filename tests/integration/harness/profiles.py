def profile(server, *folders, username="", password="", **extra):
    """A profile with one source per (folder, content) pair on server."""
    sources = []
    for folder, content in folders or (("movies/", "movies"),):
        source = {"name": folder.strip("/").title(), "url": server.url(folder), "content": content}
        if username:
            source.update(username=username, password=password)
        sources.append(source)
    return {"version": 1, "name": "Test", "sources": sources, "settings": {}, "autoplay": None, **extra}
