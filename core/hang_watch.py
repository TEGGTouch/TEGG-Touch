"""
TEGG Touch - core/hang_watch.py
Records where the program is stuck when the main thread stops responding (2026-12-04: an edit
-mode "not responding" left no trace — Windows only says AppHangB1, the session log just stops).

The main thread re-arms faulthandler.dump_traceback_later every 2 s. If it does not get back to
the event loop for HANG_SECONDS, faulthandler (its own C thread) writes every thread's Python
stack to logs/hang.log, right after a one-line header saying when the watch was last armed.
While the program is healthy that header is rewritten in place, so the file does not grow; a
dump that happened is kept (even if the program recovers afterwards).
"""

from __future__ import annotations

import datetime
import faulthandler
import logging
import os

HANG_SECONDS = 10
HEARTBEAT_MS = 2000

log = logging.getLogger(__name__)
_file = None
_timer = None
_header_at = None        # file offset where the current (idle) header starts
_header_end = None       # file offset right after it


def start(logs_dir: str):
    global _file, _timer
    if _timer is not None:
        return
    try:
        os.makedirs(logs_dir, exist_ok=True)
        _file = open(os.path.join(logs_dir, 'hang.log'), 'a+', encoding='utf-8')
    except OSError:
        log.exception("hang watch: cannot open logs/hang.log")
        return
    from PyQt6.QtCore import QTimer
    _timer = QTimer()
    _timer.setInterval(HEARTBEAT_MS)
    _timer.timeout.connect(beat)
    _timer.start()
    beat()
    log.info("hang watch on (stacks to logs/hang.log after %ds without response)", HANG_SECONDS)


def beat():
    global _header_at, _header_end
    if _file is None:
        return
    try:
        faulthandler.cancel_dump_traceback_later()
        _file.flush()
        size = os.fstat(_file.fileno()).st_size
        if _header_at is not None and size == _header_end:
            _file.truncate(_header_at)          # nothing was dumped: replace the idle header
            size = _header_at
        _file.seek(size)
        _header_at = size
        _file.write(f'\n=== {datetime.datetime.now():%Y-%m-%d %H:%M:%S} armed; if the main thread '
                    f'does not respond for {HANG_SECONDS}s, the stacks below show where it was ===\n')
        _file.flush()
        _header_end = os.fstat(_file.fileno()).st_size
        faulthandler.dump_traceback_later(HANG_SECONDS, repeat=False, file=_file)
    except Exception:
        log.exception("hang watch beat failed")


def stop():
    global _timer
    if _timer is not None:
        _timer.stop()
        _timer = None
    faulthandler.cancel_dump_traceback_later()
    if _file is not None and _header_at is not None:
        try:
            _file.flush()
            if os.fstat(_file.fileno()).st_size == _header_end:
                _file.truncate(_header_at)      # leave no idle header behind
        except Exception:
            pass
