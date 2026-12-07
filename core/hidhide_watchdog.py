"""
TEGG Touch - core/hidhide_watchdog.py
Brings hidden controllers back if TEGG dies while hiding them.

HidHide keeps its device list in the driver / registry: re-plugging the controller, or
even rebooting, does not unhide it. TEGG restores it on a normal exit and at its next
start (hidhide.recover_if_needed), but between a crash and the next start the player
would have no controller. Gamepad Assist hides for as long as the profile enables it
(not only in run mode), so that window can be long.

hidhide.begin_session starts this once per TEGG process:
    TEGGTouch.exe --hidhide-watchdog <pid>        (packaged)
    python main.py --hidhide-watchdog <pid>       (development)
It waits for that process to end. If the session record is still there and belongs to
that process, TEGG did not clean up: restore it. A normal exit removes the record first,
so the watchdog just leaves. It runs with TEGG's rights (HidHideCLI needs them) and
ViGEmBus unplugs the virtual pad by itself when TEGG's process goes away.
"""

from __future__ import annotations

import ctypes
import datetime
import os
import time
from ctypes import wintypes

SYNCHRONIZE = 0x00100000
INFINITE = 0xFFFFFFFF


def _log(text: str):
    try:
        from core.hidhide import _session_file
        folder = os.path.join(os.path.dirname(os.path.dirname(_session_file())), 'logs')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'hidhide_watchdog.log'), 'a', encoding='utf-8') as out:
            out.write(f'{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {text}\n')
    except Exception:
        pass


def wait_for_exit(pid: int):
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if not handle:
        return                       # already gone (or never existed): check the record now
    try:
        kernel32.WaitForSingleObject(wintypes.HANDLE(handle), INFINITE)
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(handle))


def run(pid: int) -> int:
    wait_for_exit(pid)
    time.sleep(0.5)                  # let a normal exit finish removing its record
    from core import hidhide
    plan = hidhide._read_session()
    if plan is None:
        return 0                     # TEGG cleaned up (normal exit)
    if plan.get('pid') not in (None, pid):
        return 0                     # a newer TEGG owns the record now
    _log(f'TEGG (pid {pid}) ended while hiding controllers: restoring them')
    hidhide.end_session()
    _log('restored')
    return 0


def main(argv: list[str]) -> int:
    try:
        index = argv.index('--hidhide-watchdog')
        pid = int(argv[index + 1])
    except (ValueError, IndexError):
        return 2
    try:
        return run(pid)
    except Exception as e:
        _log(f'watchdog failed: {e!r}')
        return 1
