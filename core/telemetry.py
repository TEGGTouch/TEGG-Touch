"""
TEGG Touch - core/telemetry.py
Anonymous usage statistics (design doc §2, §8.4). Default ON, can be turned off in
设置 → 数据与隐私. Never collected: keys pressed, typed text, voice, camera images, profile
contents, file paths, user or computer names.

Events are queued in settings/telemetry_queue.jsonl (max 2000, dropped after 7 days) and sent
in gzip batches: ~1 minute after start, every 30 minutes, and at exit. Offline → kept for later.
Source runs (not the packaged exe) send nothing unless TEGG_TELEMETRY=1, so development and
testing don't count as users.

Events (name: data):
  app_start    os, lang, screens, resolution, scale, first_run, startup_ms
  session_end  total_s, run_s, edit_s
  run_session  seconds, inputs [mouse, voice, keyboard, gamepad, camera]
  feature      key (a dialog / function the user opened)
  update       action, result            component  id, action, result
  error        type, where (file:line inside the app), sig (hash)
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import threading
import time

from core import cloud

log = logging.getLogger(__name__)

FORMAT = 'teggtouch.telemetry/1'
MAX_QUEUE = 2000
MAX_AGE_MS = 7 * 86400_000
FLUSH_EVERY = 30 * 60
BATCH = 500

_lock = threading.RLock()
_wake = threading.Event()
_started = False
_session = {'start': time.time(), 'run_s': 0.0, 'run_since': None, 'errors': set()}


def _queue_path() -> str:
    return os.path.join(os.path.dirname(cloud.state_path()), 'telemetry_queue.jsonl')


def allowed_build() -> bool:
    if not cloud.BASE_URL:      # open-source build
        return False
    return bool(getattr(sys, 'frozen', False)) or os.environ.get('TEGG_TELEMETRY') == '1'


def enabled() -> bool:
    """The user's choice (default on). Source builds never send, see allowed_build()."""
    return bool(cloud.get('telemetry', True))


def set_enabled(value: bool):
    cloud.update(telemetry=bool(value))
    if not value:
        clear_queue()
    log.info('使用统计: %s', '开启' if value else '关闭')


def _active() -> bool:
    return enabled() and allowed_build()


def track(name: str, **data):
    """Queue one event (cheap; never raises)."""
    if not _active():
        return
    try:
        line = json.dumps({'t': int(time.time() * 1000), 'name': name, 'data': data}, ensure_ascii=False)
        with _lock:
            os.makedirs(os.path.dirname(_queue_path()), exist_ok=True)
            with open(_queue_path(), 'a', encoding='utf-8') as f:
                f.write(line + '\n')
    except Exception as e:
        log.debug('telemetry queue write failed: %s', e)


def feature(key: str):
    track('feature', key=key)


def pending() -> list[dict]:
    """What is queued and not sent yet (shown in 数据与隐私 → 查看将要发送的数据)."""
    events = []
    now = time.time() * 1000
    with _lock:
        try:
            with open(_queue_path(), encoding='utf-8') as f:
                for line in f:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(event, dict) and now - event.get('t', 0) < MAX_AGE_MS:
                        events.append(event)
        except FileNotFoundError:
            pass
        except OSError as e:
            log.debug('telemetry queue read failed: %s', e)
    return events[-MAX_QUEUE:]


def clear_queue():
    with _lock:
        try:
            os.remove(_queue_path())
        except FileNotFoundError:
            pass
        except OSError as e:
            log.debug('telemetry queue clear failed: %s', e)


def _rewrite(events: list[dict]):
    with _lock:
        if not events:
            clear_queue()
            return
        tmp = _queue_path() + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            for event in events:
                f.write(json.dumps(event, ensure_ascii=False) + '\n')
        os.replace(tmp, _queue_path())


def flush(timeout: float = cloud.TIMEOUT) -> bool:
    """Send what is queued. True when the queue is empty afterwards."""
    if not _active():
        return False
    events = pending()
    if not events:
        return True
    sent = 0
    try:
        while sent < len(events):
            batch = events[sent:sent + BATCH]
            cloud.request('POST', '/telemetry', body={'format': FORMAT, 'install': cloud.install_id(),
                                                      'app': cloud.system_summary()['version'], 'events': batch},
                          gzip_body=True, timeout=timeout)
            sent += len(batch)
    except cloud.CloudError as e:
        log.debug('telemetry send failed (%s): %s', e.status, e)
        if e.status == 400:      # the server will never accept these; don't retry forever
            sent = len(events)
    with _lock:
        # Keep what was not sent plus anything queued meanwhile.
        newer = pending()[len(events):]
        _rewrite(events[sent:] + newer)
    return sent == len(events)


def _loop():
    time.sleep(60)
    while True:
        try:
            flush()
        except Exception as e:
            log.debug('telemetry flush error: %s', e)
        _wake.wait(FLUSH_EVERY)
        _wake.clear()


def start(startup_ms: int | None = None):
    """Called once after the main window is shown."""
    global _started
    if _started:
        return
    _started = True
    install_logging_hook()
    first = bool(cloud.get('install_created')) if _active() else False
    if _active():
        cloud.install_id()
        if first:
            cloud.update(install_created=None)
    info = cloud.system_summary()
    info.pop('version', None)
    info.pop('frozen', None)
    track('app_start', first_run=first, startup_ms=startup_ms, **info)
    threading.Thread(target=_loop, name='tegg-telemetry', daemon=True).start()


def run_started():
    _session['run_since'] = time.time()


def run_stopped(inputs):
    since = _session.get('run_since')
    if since is None:
        return
    seconds = time.time() - since
    _session['run_since'] = None
    _session['run_s'] += seconds
    if seconds >= 5:
        track('run_session', seconds=int(seconds), inputs=sorted(set(inputs)))


def shutdown():
    """At exit: close the session and try one quick send (the queue survives otherwise)."""
    if _session.get('run_since') is not None:
        run_stopped([])
    total = time.time() - _session['start']
    track('session_end', total_s=int(total), run_s=int(_session['run_s']), edit_s=int(max(0, total - _session['run_s'])))
    # Never hold up quitting: give the send at most ~1.5 s; whatever is left goes next time.
    worker = threading.Thread(target=lambda: _safe_flush(3), name='tegg-telemetry-exit', daemon=True)
    worker.start()
    worker.join(1.5)


def _safe_flush(timeout):
    try:
        flush(timeout=timeout)
    except Exception:
        pass


# ── Errors: exceptions that reach the log, summarized without messages or user paths ─────────
def _summary(exc_type, tb):
    where = '?'
    root = cloud._app_dir().replace('\\', '/').lower()
    frame = tb
    while frame is not None:
        filename = frame.tb_frame.f_code.co_filename.replace('\\', '/')
        lowered = filename.lower()
        if '/site-packages/' in lowered:
            pass                                   # third-party code: keep the innermost app frame
        elif lowered.startswith(root):
            where = f'{filename[len(root):].lstrip("/")}:{frame.tb_lineno}'
        else:
            # packaged build: module paths are relative inside the exe
            parts = filename.split('/')
            for i, part in enumerate(parts):
                if part in ('core', 'engine', 'views', 'addon_src', 'video_assist'):
                    where = f'{"/".join(parts[i:])}:{frame.tb_lineno}'
                    break
        frame = frame.tb_next
    name = getattr(exc_type, '__name__', str(exc_type))
    sig = hashlib.sha1(f'{name}@{where}'.encode()).hexdigest()[:12]
    return name, where, sig


class _ErrorHandler(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.ERROR)

    def emit(self, record):
        if not record.exc_info or not record.exc_info[0]:
            return
        try:
            name, where, sig = _summary(record.exc_info[0], record.exc_info[2])
            if sig in _session['errors'] or len(_session['errors']) >= 20:
                return
            _session['errors'].add(sig)
            track('error', type=name, where=where, sig=sig)
        except Exception:
            pass


_handler = None


def install_logging_hook():
    global _handler
    if _handler is None:
        _handler = _ErrorHandler()
        logging.getLogger().addHandler(_handler)


def delete_my_data() -> int:
    """Ask the server to delete everything recorded for this installation, then start fresh."""
    install = cloud.get('install')
    deleted = 0
    if install:
        result = cloud.request('DELETE', f'/telemetry/{install}')
        deleted = int((result or {}).get('deleted', 0))
    clear_queue()
    cloud.reset_install_id()
    return deleted
