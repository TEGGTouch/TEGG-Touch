"""
TEGG Touch - core/feedback.py
In-app feedback (设置 → 问题反馈, design doc §3): the server calls and the "logs and system
information" bundle that replaces exporting a diagnostics zip by hand.

All calls block: run them off the GUI thread. They raise cloud.CloudError (status 0 = offline).
The bundle (format teggtouch.diag/1, gzip JSON) holds the latest 3 session logs with the user
name, computer name and home folder replaced, the system summary, driver / component states and
— only when the user ticks it — the current profile. settings/cloud.json is never included.
"""

from __future__ import annotations

import gzip
import json
import logging
import os
import re
import time

from core import cloud

log = logging.getLogger(__name__)

KINDS = ('bug', 'idea', 'help', 'other')
MAX_IMAGE = 5 << 20
MAX_IMAGES = 6
LOG_TAIL = 400_000          # characters kept from the end of each log


def has_device() -> bool:
    return bool(cloud.get('device') and cloud.get('token'))


def ensure_device():
    if not has_device():
        result = cloud.request('POST', '/feedback/device')
        cloud.update(device=result['device'], token=result['token'])


def unread_count() -> int:
    """Threads with a developer reply not opened yet. 0 without a device (no network call)."""
    if not has_device():
        return 0
    try:
        return int(cloud.request('GET', '/feedback/unread', auth=True).get('threads', 0))
    except cloud.CloudError as e:
        if e.status == 401:
            cloud.update(device=None, token=None)
        raise


def list_threads() -> list[dict]:
    if not has_device():
        return []
    return cloud.request('GET', '/feedback/threads', auth=True).get('threads', [])


def get_thread(thread_id: str) -> dict:
    return cloud.request('GET', f'/feedback/threads/{thread_id}', auth=True)


def delete_thread(thread_id: str):
    cloud.request('DELETE', f'/feedback/threads/{thread_id}', auth=True)


def attachment(attachment_id: str) -> bytes:
    return cloud.request('GET', f'/feedback/attachments/{attachment_id}', auth=True, raw=True, timeout=30)


def _upload(kind: str, name: str, data: bytes) -> str:
    from urllib.parse import quote
    result = cloud.request('POST', f'/feedback/attachments?kind={kind}&name={quote(name)}', data=data,
                           auth=True, timeout=60)
    return result['id']


def _app_info() -> dict:
    info = cloud.system_summary()
    out = {'version': info.get('version'), 'os': info.get('os'), 'lang': info.get('lang')}
    from core import telemetry
    if telemetry.enabled():
        out['install'] = cloud.install_id()   # lets the developer see this computer's usage events
    return out


def _attachments(images, diag: bytes | None) -> list[str]:
    ids = []
    for name, data in list(images)[:MAX_IMAGES]:
        ids.append(_upload('image', name, data))
    if diag:
        ids.append(_upload('diag', 'diagnostics.json.gz', diag))
    return ids


def nickname() -> str:
    """The nickname typed in 新建反馈, kept on this computer (older builds called it contact)."""
    return cloud.get('nickname') or cloud.get('contact') or ''


def set_nickname(value: str):
    """Editing the box is editing the nickname; empty means none."""
    cloud.update(nickname=(value or '').strip() or None, contact=None)


def create_thread(title: str, kind: str, body: str, images=(), diag: bytes | None = None,
                  nickname: str | None = None) -> dict:
    ensure_device()
    payload = {'title': title, 'kind': kind if kind in KINDS else 'other', 'body': body,
               'attachments': _attachments(images, diag), 'app': _app_info()}
    if nickname is not None:
        set_nickname(nickname)
        payload['contact'] = (nickname or '').strip()     # the server keeps it per computer
    return cloud.request('POST', '/feedback/threads', body=payload, auth=True)


def add_message(thread_id: str, body: str, images=(), diag: bytes | None = None):
    payload = {'body': body, 'attachments': _attachments(images, diag)}
    return cloud.request('POST', f'/feedback/threads/{thread_id}/messages', body=payload, auth=True)


# ── Logs and system information ───────────────────────────────────────────────────────────
def _redactor():
    """Replace what identifies the person: user name, computer name, home folder, and hardware
    addresses (Bluetooth / MAC, e.g. a controller id in logs from older builds)."""
    pairs = []
    home = os.path.expanduser('~')
    if home and home != '~':
        pairs.append((home, '%USERPROFILE%'))
        pairs.append((home.replace('\\', '/'), '%USERPROFILE%'))
    for var, label in (('USERNAME', '<user>'), ('COMPUTERNAME', '<pc>'), ('USERDOMAIN', '<domain>')):
        value = os.environ.get(var, '')
        if len(value) >= 3:
            pairs.append((value, label))
    pairs.sort(key=lambda p: -len(p[0]))
    patterns = [(re.compile(re.escape(a), re.IGNORECASE), b) for a, b in pairs]
    users = re.compile(r'([A-Za-z]:[\\/]+Users[\\/]+)([^\\/:*?"<>|\r\n]+)', re.IGNORECASE)
    email = re.compile(r'[\w.+-]+@[\w-]+\.[\w.-]+')
    mac = re.compile(r'(?<![0-9A-Fa-f])[0-9A-Fa-f]{2}([:-])(?:[0-9A-Fa-f]{2}\1){4}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])')

    def redact(text: str) -> str:
        for pattern, label in patterns:
            text = pattern.sub(label, text)
        text = users.sub(r'\1<user>', text)
        text = mac.sub('<mac>', text)
        return email.sub('<email>', text)
    return redact


def _components() -> dict:
    out = {}
    try:
        from core import components
        gp = components.gamepad_info()
        out['gamepad_drivers'] = {d['key']: {'state': d['state'], 'installed': d['installed']} for d in gp['drivers']}
        addon = components.addon_info()
        out['camera_addon'] = {'state': addon['state'], 'installed': addon['installed']}
    except Exception as e:
        out['error'] = type(e).__name__
    return out


def build_diag(include_profile: bool = False, logs: int = 3) -> bytes:
    """The gzip JSON bundle uploaded with a message when 「附带日志和系统信息」 is ticked."""
    redact = _redactor()
    bundle = {'format': 'teggtouch.diag/1', 'created': time.strftime('%Y-%m-%d %H:%M:%S'),
              'system': cloud.system_summary(), 'components': _components(), 'files': {}}
    try:
        from core.log_setup import list_recent_log_paths
        for path in list_recent_log_paths(logs):
            try:
                with open(path, encoding='utf-8', errors='replace') as f:
                    text = f.read()
                if len(text) > LOG_TAIL:
                    text = '…（前面省略）\n' + text[-LOG_TAIL:]
                bundle['files'][os.path.basename(path)] = redact(text)
            except OSError as e:
                bundle['files'][os.path.basename(path)] = f'(读取失败: {e})'
    except Exception as e:
        bundle['files']['error'] = type(e).__name__
    if include_profile:
        try:
            from core.config_manager import get_active_profile_name, _profile_path, _strip_pad_ids
            path = _profile_path(get_active_profile_name())
            with open(path, encoding='utf-8') as f:
                profile = json.load(f)
            _strip_pad_ids(profile)
            bundle['profile'] = profile
        except Exception as e:
            bundle['profile'] = f'(读取失败: {type(e).__name__})'
    return gzip.compress(json.dumps(bundle, ensure_ascii=False).encode('utf-8'))


def describe_diag(data: bytes) -> str:
    """Readable preview of a bundle (「查看内容」)."""
    bundle = json.loads(gzip.decompress(data).decode('utf-8'))
    lines = ['系统信息 / System', json.dumps(bundle.get('system'), ensure_ascii=False, indent=2), '',
             '驱动和组件 / Components', json.dumps(bundle.get('components'), ensure_ascii=False, indent=2), '']
    if 'profile' in bundle:
        lines += ['当前方案 / Current profile: 已附带 (included)', '']
    for name, text in bundle.get('files', {}).items():
        lines += [f'── {name} ({len(text.splitlines())} 行 / lines) ──', text[-6000:], '']
    return '\n'.join(lines)
