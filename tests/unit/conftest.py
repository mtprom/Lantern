import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
ADDON = ROOT / "addons" / "service.lantern.setup"
sys.path.insert(0, str(ADDON / "resources" / "lib"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
