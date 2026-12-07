"""
TEGG Touch - core/held_keys.py
Is a key (or a '+' combination) physically held right now? For the stick's "hold to drag"
activation (2026-12-03, user feedback xCsIxAlfUSsHWdbJ).

Only keys you can hold count: keyboard keys (the editor's key names, resolved through the
same scan codes input_engine sends, so left / right Shift are told apart) and the mouse's
left / right / middle / side buttons. The wheel, gamepad buttons, macros and apps cannot be
held and are rejected by is_holdable().
"""

from __future__ import annotations

import ctypes

MOUSE_VK = {'mouse:left': 0x01, 'mouse:right': 0x02, 'mouse:middle': 0x04,
            'mouse:x1': 0x05, 'mouse:x2': 0x06}
# which of the stick's "other mouse button" fields a held mouse button would also fire
MOUSE_FIELD = {'mouse:left': 'lclick', 'mouse:right': 'rclick', 'mouse:middle': 'mclick',
               'mouse:x1': 'xbutton1', 'mouse:x2': 'xbutton2'}
MAPVK_VSC_TO_VK_EX = 3
# 小键盘数字: 扫描码换出来的是 NumLock 关时的导航键 (num 1 → End); NumLock 开时 Windows 报 VK_NUMPADx。两个都认
_NUMPAD_VK = {f'num {i}': 0x60 + i for i in range(10)}
_NUMPAD_VK['num .'] = 0x6E

_vk_cache: dict = {}


def split(keys: str) -> list:
    return [k.strip() for k in (keys or '').split('+') if k.strip()]


def vk_for(tag: str) -> int:
    """Virtual-key code for a key name, 0 if it is not a key you can hold."""
    if tag in MOUSE_VK:
        return MOUSE_VK[tag]
    if ':' in tag:
        return 0
    if tag in _vk_cache:
        return _vk_cache[tag]
    from core.input_engine import _resolve_scan
    scan, ext = _resolve_scan(tag)
    vk = 0
    if scan:
        try:
            vk = ctypes.windll.user32.MapVirtualKeyW(scan | (0xE000 if ext else 0), MAPVK_VSC_TO_VK_EX)
        except Exception:
            vk = 0
    _vk_cache[tag] = vk
    return vk


def is_holdable(tag: str) -> bool:
    return vk_for(tag) != 0


def all_held(keys: str, get_state=None) -> bool:
    """True when every key of the combination is down (an empty combination is never held)."""
    tags = split(keys)
    if not tags:
        return False
    if get_state is None:
        get_state = ctypes.windll.user32.GetAsyncKeyState
    for tag in tags:
        vks = [v for v in (vk_for(tag), _NUMPAD_VK.get(tag, 0)) if v]
        if not vks or not any(get_state(v) & 0x8000 for v in vks):
            return False
    return True


def mouse_fields(keys: str) -> set:
    """The stick's mouse-action fields taken over by the activation keys (e.g. {'lclick'})."""
    return {MOUSE_FIELD[t] for t in split(keys) if t in MOUSE_FIELD}
