"""Keep MediaPipe offline.

libmediapipe.dll (1.2.3) contains Google's usage logger ("clearcut", uploads to
play.googleapis.com/log). Measured on 2026-11-27: recognition itself never touches
the network, but closing a recognizer opens a WinINet session through the system
proxy. conducTEGG blocks the same upload in the browser with a CSP.

The DLL imports WinINet statically, so we rewrite *its own* import address table
(inside libmediapipe.dll only; the rest of TEGG Touch - update checks, voice, ... -
is untouched): sessions it opens are forced to direct + offline, and sending a
request fails at once. The patch is applied before the first recognizer is created
and verified by reading the table back.
"""

from __future__ import annotations

import ctypes
import logging
import struct
from ctypes import wintypes

log = logging.getLogger(__name__)

DLL_NAME = 'libmediapipe.dll'
# InternetOpenA 必须成功：MediaPipe 创建识别器时就打开会话，打不开会直接 CHECK 崩溃。
# 所以它照常调用，但强制成「直连 + 离线」；真正发请求的 HttpSendRequestA 直接返回失败。
PATCHED = ('InternetOpenA', 'HttpSendRequestA')
ERROR_INTERNET_DISCONNECTED = 12163
INTERNET_OPEN_TYPE_DIRECT = 1
INTERNET_FLAG_OFFLINE = 0x01000000

_kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = ctypes.c_void_p
_kernel32.VirtualProtect.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD,
                                     ctypes.POINTER(wintypes.DWORD)]
_kernel32.VirtualProtect.restype = wintypes.BOOL
_kernel32.SetLastError.argtypes = [wintypes.DWORD]
PAGE_READWRITE = 0x04

_OpenType = ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_char_p, wintypes.DWORD,
                               ctypes.c_char_p, ctypes.c_char_p, wintypes.DWORD)
_SendType = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, ctypes.c_char_p, wintypes.DWORD,
                               ctypes.c_void_p, wintypes.DWORD)
_real_open = None
counts = {'open': 0, 'send_blocked': 0}


def _open_offline(agent, _access, _proxy, _bypass, flags):
    counts['open'] += 1
    return _real_open(agent, INTERNET_OPEN_TYPE_DIRECT, None, None, flags | INTERNET_FLAG_OFFLINE)


def _send_blocked(*_args):
    counts['send_blocked'] += 1
    _kernel32.SetLastError(ERROR_INTERNET_DISCONNECTED)
    return False


_STUBS = {
    'InternetOpenA': _OpenType(_open_offline),
    'HttpSendRequestA': _SendType(_send_blocked),
}
_patched = False


def _read(addr: int, size: int) -> bytes:
    return ctypes.string_at(addr, size)


def _u16(addr): return struct.unpack('<H', _read(addr, 2))[0]
def _u32(addr): return struct.unpack('<I', _read(addr, 4))[0]
def _u64(addr): return struct.unpack('<Q', _read(addr, 8))[0]


def _cstr(addr: int) -> str:
    return ctypes.string_at(addr).decode('ascii', 'replace')


def _iat_slots(base: int, dll: str, names) -> dict:
    """{function name: address of its IAT slot} for imports of `dll` by the module at `base`."""
    pe = base + _u32(base + 0x3C)
    opt = pe + 24
    if _u16(opt) != 0x20B:                       # PE32+ only (64-bit)
        raise OSError('unexpected PE format')
    import_rva = _u32(opt + 112 + 8 * 1)
    slots = {}
    if not import_rva:
        return slots
    desc = base + import_rva
    while True:
        original, _, _, name_rva, first = struct.unpack('<IIIII', _read(desc, 20))
        if not name_rva:
            break
        desc += 20
        if _cstr(base + name_rva).lower() != dll.lower():
            continue
        names_at = base + (original or first)
        i = 0
        while True:
            entry = _u64(names_at + 8 * i)
            if not entry:
                break
            if not entry >> 63:                  # imported by name, not by ordinal
                func = _cstr(base + (entry & 0x7FFFFFFF) + 2)
                if func in names:
                    slots[func] = base + first + 8 * i
            i += 1
    return slots


def block_usage_upload(dll_path: str | None = None) -> bool:
    """Patch libmediapipe.dll's WinINet imports. Loads the DLL first when a path is given.
    Returns True when every blocked function now points at our stub."""
    global _patched
    if _patched:
        return True
    if dll_path:
        ctypes.WinDLL(dll_path)                  # same path → the same module MediaPipe uses
    base = _kernel32.GetModuleHandleW(DLL_NAME)
    if not base:
        log.warning('MediaPipe 隐私补丁: %s 尚未加载', DLL_NAME)
        return False
    global _real_open
    if _real_open is None:
        wininet = ctypes.WinDLL('wininet')
        _real_open = _OpenType(ctypes.cast(wininet.InternetOpenA, ctypes.c_void_p).value)
    slots = _iat_slots(base, 'WININET.dll', PATCHED)
    if not slots:
        log.warning('MediaPipe 隐私补丁: 没有找到 WinINet 导入')
        return False
    ok = True
    for func, slot in slots.items():
        target = ctypes.cast(_STUBS[func], ctypes.c_void_p).value
        old = wintypes.DWORD()
        if not _kernel32.VirtualProtect(slot, 8, PAGE_READWRITE, ctypes.byref(old)):
            ok = False
            continue
        ctypes.c_uint64.from_address(slot).value = target
        _kernel32.VirtualProtect(slot, 8, old.value, ctypes.byref(old))
        ok = ok and _u64(slot) == target
    _patched = ok and set(slots) == set(PATCHED)
    log.info('MediaPipe 隐私补丁: %s (%s)', '已生效' if _patched else '不完整', ', '.join(sorted(slots)))
    return _patched


def is_blocked() -> bool:
    return _patched
