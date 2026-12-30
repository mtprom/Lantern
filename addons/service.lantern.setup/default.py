"""Entry point for "Set up media sources" in the add-on's settings and in the add-on list."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "lib"))

from lantern import service  # noqa: E402

if __name__ == "__main__":
    if sys.argv[1:] in (["settings"], ["accounts"], ["trakt"]):
        from lantern import streaming
        if sys.argv[1] == "trakt":
            streaming.connect("Trakt")
        elif sys.argv[1] == "accounts":
            streaming.accounts()
        else:
            streaming.settings()
    elif sys.argv[1:] == ["search"]:
        service.search()
    else:
        service.request_open()
