"""
TEGG Touch - 左右修饰键 / 小键盘区分回归测试

线上问题 (2026-12-02):
  - 按键编辑器的修饰键只有 ctrl/shift/alt (全是左边), 选不到右 Shift 等;
  - 软键盘左右两个 Shift / Ctrl / Alt 是同一个键, 且走 keyboard 库发送:
    右 Ctrl 发成 Pause、小键盘回车发成主回车、方向键缺扩展标志;
  - keyboard 库按字符查扫描码: '/' '-' 发成小键盘, 'num 1' 发成主键盘 1, 'num .' 发不出。
"""

import os
import sys

project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from core import input_engine as ie  # noqa: E402
from core import keyboard_hook as kh  # noqa: E402

EXPECTED = {
    # 左右修饰键
    "shift": (0x2A, False), "right shift": (0x36, False),
    "ctrl": (0x1D, False), "right ctrl": (0x1D, True),
    "alt": (0x38, False), "right alt": (0x38, True),
    "windows": (0x5B, True), "right windows": (0x5C, True),
    # 两个回车
    "enter": (0x1C, False), "num enter": (0x1C, True),
    # 主键盘 vs 小键盘同字符
    "/": (0x35, False), "num /": (0x35, True),
    "-": (0x0C, False), "num -": (0x4A, False),
    "1": (0x02, False), "num 1": (0x4F, False),
    "0": (0x0B, False), "num 0": (0x52, False),
    ".": (0x34, False), "num .": (0x53, False),
    "num *": (0x37, False), "num +": (0x4E, False), "num lock": (0x45, False),
    # 方向键 / 编辑键是扩展键, 不能和小键盘撞
    "up": (0x48, True), "num 8": (0x48, False),
    "end": (0x4F, True), "home": (0x47, True), "num 7": (0x47, False),
}


@pytest.mark.parametrize("name,expected", sorted(EXPECTED.items()))
def test_resolve_scan(name, expected):
    assert ie._resolve_scan(name) == expected


def test_capture_names_round_trip():
    """录入物理键 → 键名 → 发送, 每个候选键都要回到自己 (不能被同码的另一个键抢走)。"""
    for name in kh._CAPTURE_NAME_POOL:
        sc, ext = ie._resolve_scan(name)
        assert sc, name
        assert kh.scan_to_name(sc, ext) == name, name


def test_editor_offers_right_modifiers():
    from views.button_editor_dialog import _get_key_categories
    keys = {k for _, ks in _get_key_categories() for k in ks}
    for k in ("shift", "right shift", "ctrl", "right ctrl", "alt", "right alt",
              "windows", "right windows", "enter", "num enter"):
        assert k in keys, k


def test_soft_keyboard_left_right_are_different_keys():
    from views.virtual_keyboard import _ALL_KEYS, STICKY_HOLD
    names = [k[1] for k in _ALL_KEYS]
    for left, right in (("shift", "right shift"), ("ctrl", "right ctrl"), ("alt", "right alt")):
        assert names.count(left) == 1 and names.count(right) == 1
        assert left in STICKY_HOLD and right in STICKY_HOLD


_app = None


@pytest.fixture
def vkb(monkeypatch):
    global _app
    from PyQt6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])    # 留住引用, 否则被回收即崩
    import views.virtual_keyboard as vk
    sent = []
    monkeypatch.setattr(vk, "trigger", lambda keys, action: sent.append((keys, action)))
    kb = vk.VirtualKeyboard()
    monkeypatch.setattr(kb, "_find_focused_input", lambda: None)
    yield kb, sent
    kb.deleteLater()


def test_soft_keyboard_sends_through_input_engine(vkb):
    kb, sent = vkb
    kb._on_key("num enter")
    kb._on_key("up")
    assert sent == [("num enter", "c"), ("up", "c")]


def test_soft_keyboard_right_shift_holds_and_releases_itself(vkb):
    kb, sent = vkb
    kb._on_key("right shift")          # 按住右 Shift
    assert kb._shift_on()
    kb._on_key("a")                    # 打一个字, 粘滞键自动松开
    assert sent == [("right shift", "p"), ("a", "c"), ("right shift", "r")]
    assert not kb._shift_on()


def test_right_modifiers_show_short_names_but_store_full_ones():
    from PyQt6.QtWidgets import QApplication
    global _app
    _app = QApplication.instance() or QApplication([])
    from core.key_names import display
    from views.button_editor_dialog import TagInput, _FlowWidget
    assert display('right shift') == 'R-Shift' and display('right windows') == 'R-Win'
    assert display('shift') == 'shift' and display('a') == 'a'
    clicked = []
    flow = _FlowWidget(['shift', 'right shift'], clicked.append, 'Segoe UI')
    assert [b.text() for b in flow._buttons] == ['shift', 'R-Shift']
    flow._buttons[1].click()
    assert clicked == ['right shift']                       # what gets stored
    tags = TagInput('ctrl+right alt')
    assert tags.get_value() == 'ctrl+right alt'
    from PyQt6.QtWidgets import QLabel
    assert 'R-Alt' in [lbl.text() for lbl in tags.findChildren(QLabel)]
