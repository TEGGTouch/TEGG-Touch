"""
TEGG Touch - core/cloud.py
The connection to the TEGG Touch online service (feedback and usage statistics). The open-source build has none:
local state and plain HTTPS calls, shared by core/telemetry.py and core/feedback.py.

settings/cloud.json (never put into diagnostics bundles):
  install       anonymous installation id (random, not tied to the hardware or an account; resettable)
  telemetry     usage statistics on/off (default on)
  notice_shown  the one-time "we send anonymous statistics" notice was shown
  device/token  issued by the server on the first feedback; only this computer can read its threads
  contact       optional contact the user typed in the feedback page
TEGG_CLOUD_URL overrides the server (local testing).
"""

from __future__ import annotations

import gzip
import json
import logging
import os
import secrets
import sys
import threading
import urllib.error
import urllib.request

log = logging.getLogger(__name__)

BASE_URL = os.environ.get('TEGG_CLOUD_URL', '').rstrip('/')   # open-source build: no online service
PRIVACY_URL = 'https://danta.ningshen.net/privacy.html'
TIMEOUT = 15

_lock = threading.RLock()
_state: dict | None = None


def _app_dir() -> str:
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def state_path() -> str:
    return os.path.join(_app_dir(), 'settings', 'cloud.json')


def _load() -> dict:
    global _state
    if _state is None:
        data = {}
        try:
            with open(state_path(), encoding='utf-8') as f:
                data = json.load(f)
        except FileNotFoundError:
            pass
        except Exception as e:
            log.info('cloud.json 读取失败, 重新生成: %s', e)
        if not isinstance(data, dict):
            data = {}
        _state = data
    return _state


def _save():
    path = state_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(_state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError as e:
        log.info('cloud.json 保存失败: %s', e)


def get(key: str, default=None):
    with _lock:
        return _load().get(key, default)


def update(**values):
    with _lock:
        state = _load()
        for key, value in values.items():
            if value is None:
                state.pop(key, None)
            else:
                state[key] = value
        _save()


def install_id() -> str:
    """The anonymous installation id; created on first use. new_install() is True right after."""
    with _lock:
        value = _load().get('install')
        if not (isinstance(value, str) and len(value) == 32):
            value = secrets.token_hex(16)
            _load()['install'] = value
            _load()['install_created'] = True
            _save()
        return value


def reset_install_id() -> str:
    with _lock:
        value = secrets.token_hex(16)
        update(install=value)
        return value


class CloudError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def request(method: str, path: str, *, body=None, data: bytes | None = None, auth: bool = False,
            gzip_body: bool = False, content_type: str | None = None, timeout: float = TIMEOUT,
            raw: bool = False):
    """One HTTPS call. body → JSON; data → raw bytes. Returns parsed JSON (or bytes when raw).
    Raises CloudError(status, message): status 0 = no connection."""
    headers = {'User-Agent': f'TEGGTouch/{_version()}', 'Accept': 'application/json'}
    payload = None
    if body is not None:
        payload = json.dumps(body, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json'
        if gzip_body:
            payload = gzip.compress(payload)
            headers['Content-Encoding'] = 'gzip'
    elif data is not None:
        payload = data
        headers['Content-Type'] = content_type or 'application/octet-stream'
    if auth:
        device, token = get('device'), get('token')
        if not (device and token):
            raise CloudError(401, 'no device')
        headers['Authorization'] = f'Bearer {device}.{token}'
    if not BASE_URL:
        raise CloudError(503, 'open-source build')
    req = urllib.request.Request(BASE_URL + path, data=payload, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            content = response.read()
    except urllib.error.HTTPError as e:
        try:
            message = json.loads(e.read().decode('utf-8')).get('error', '')
        except Exception:
            message = ''
        raise CloudError(e.code, message or f'HTTP {e.code}') from None
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise CloudError(0, str(getattr(e, 'reason', e))) from None
    if raw:
        return content
    if not content:
        return None
    return json.loads(content.decode('utf-8'))


def _version() -> str:
    try:
        from core.constants import APP_VERSION
        return APP_VERSION
    except Exception:
        return '0'


def system_summary() -> dict:
    """Coarse, non-identifying facts about this computer (also sent with app_start)."""
    info = {'version': _version(), 'frozen': bool(getattr(sys, 'frozen', False))}
    try:
        ver = sys.getwindowsversion()
        name = 'Windows 11' if ver.build >= 22000 else f'Windows {ver.major}' if ver.major != 10 else 'Windows 10'
        info['os'] = f'{name} {ver.build}'
    except Exception:
        info['os'] = sys.platform
    try:
        from core.i18n import get_lang
        info["lang"] = get_lang()
    except Exception:
        pass
    try:
        from PyQt6.QtWidgets import QApplication
        if QApplication.instance():
            screens = QApplication.screens()
            info['screens'] = len(screens)
            primary = QApplication.primaryScreen()
            if primary:
                size = primary.size()
                ratio = primary.devicePixelRatio()
                info['resolution'] = f'{round(size.width() * ratio)}x{round(size.height() * ratio)}'
                info['scale'] = round(primary.logicalDotsPerInch() / 96 * ratio, 2)
    except Exception:
        pass
    return info
