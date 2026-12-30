"""Host-only checks of the walker's decisions, using dialogs dumped from stock Kodi 21.3 on API 31."""
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from walk import find_target, next_key, nodes  # noqa: E402


def dialog(n):
    with open(os.path.join(HERE, "baseline", "fixtures", f"dialog-{n}.xml")) as f:
        return nodes(f.read())


@pytest.mark.parametrize("n,text", [(1, "continue"), (2, "While using the app"), (3, "Allow")])
def test_stock_dialogs_need_one_ok_press(n, text):
    ns = dialog(n)
    target = find_target(ns)
    assert target["text"] == text
    assert next_key(ns, target) == "DPAD_CENTER"


def test_moves_towards_an_unfocused_target():
    ns = [{"text": "Don't allow", "clickable": "true", "focused": "true", "bounds": "[0,100][50,120]"},
          {"text": "Allow", "clickable": "true", "focused": "false", "bounds": "[0,0][50,20]"}]
    assert next_key(ns, find_target(ns)) == "DPAD_UP"


def test_no_dialog_means_no_key():
    assert find_target(nodes("")) is None
