"""Entry point of the background service."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "lib"))

from lantern import service  # noqa: E402

if __name__ == "__main__":
    service.main()
