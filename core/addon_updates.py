"""
TEGG Touch - core/addon_updates.py
Add-on updates on the same terms as app updates (0.6.2).

App updates never touch addons/ (core/update_installer.py skips the folder), and before 0.6.2 an add-on
update was only offered in 设置 → 驱动和组件. Now:
  - check(): every installed add-on whose server version is newer (and fits this app), plus the ones
    below this app's minimum (REGISTRY['min_version']) — those are 'required';
  - startup: checked like the app (once a day, should_check()), right after the app check when the app
    has no update (app first: a new add-on may need the new app); every start while one is required;
  - after an app update, and after 「一键更新」 in 驱动和组件 (app first, then add-ons): checked at the
    next start without the daily wait and installed straight away (request_after_restart());
  - update_one(): addons.install (download, SHA256, swap; an add-on in use is staged for the next start).
One add-on is never downloaded twice at once: claim() / release() are shared with 驱动和组件.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass

from core import addons
from core.constants import APP_DIR
from core.update_manifest import is_newer

log = logging.getLogger(__name__)

SKILL = 'teggtouch-skill'
# order of the list and of updating: what the player uses most first; the English pack needs the module
ORDER = ('voice-model', 'voice-model-en', 'video-assist', SKILL)
COOLDOWN_S = 24 * 60 * 60
_CHECK_FILE = os.path.join(APP_DIR, 'settings', 'last_addon_check.json')
_AFTER_RESTART_FILE = os.path.join(APP_DIR, 'settings', 'addon_update_after_restart.json')


@dataclass
class Pending:
    addon_id: str
    installed: str
    release: addons.AddonRelease
    required: bool = False              # installed copy is below this app's minimum

    @property
    def name(self) -> tuple:
        return addons.REGISTRY[self.addon_id]['name']


# ── what is installed ────────────────────────────────────────────────────

def installed_version(addon_id: str) -> str | None:
    """Version in use, None when not installed / a development copy (never offered for update)."""
    if addon_id == SKILL:
        from core import mcp_skills
        return mcp_skills.version()              # a copy ships with the app: always installed
    if addons.status(addon_id) != 'ready' or addons.is_dev(addon_id):
        return None
    return addons.installed_version(addon_id)


def required_ids() -> list[str]:
    """Installed add-ons below this app's minimum: offered at every start until updated."""
    return [a for a in ORDER if a != SKILL and addons.below_minimum(a) and not addons.staged_version(a)]


def check(fetch=None) -> list[Pending]:
    """Network (call from a worker thread): installed add-ons with a newer server version this app can use.
    Already downloaded updates (waiting for a restart) and server errors are left out."""
    fetch = fetch or addons.fetch_release
    out = []
    for addon_id in ORDER:
        installed = installed_version(addon_id)
        if not installed or addons.staged_version(addon_id):
            continue
        try:
            release = fetch(addon_id)
        except Exception as e:  # noqa: BLE001 - one add-on missing on the server must not hide the others
            log.info('组件更新检查: %s: %s', addon_id, e)
            continue
        if addons.app_too_old(release) or not is_newer(release.version, installed):
            continue
        out.append(Pending(addon_id, installed, release, addons.below_minimum(addon_id)))
    return out


def update_one(addon_id: str, progress=None, cancelled=None) -> dict:
    """Blocking (worker thread): download, verify and install the newest version. Stops with
    AddonError('cancelled') when cancelled() or request_cancel(addon_id) says so (the download is dropped).
    Returns addons.install's dict (+ 'synced': AI apps refreshed, for the skill)."""
    stop = lambda: cancel_requested(addon_id) or bool(cancelled and cancelled())   # noqa: E731
    result = addons.install(addon_id, progress=progress, cancelled=stop)
    if addon_id == SKILL:
        from core import mcp_skills
        result['synced'] = mcp_skills.refresh_installed()
    return result


# ── one download per add-on at a time (update window and 驱动和组件 share it) ──

_claimed = set()
_progress = {}                          # addon id -> (done bytes, total bytes) while downloading
_cancel = set()                         # claimed add-ons whose download should stop
_claim_lock = threading.Lock()


def claim(addon_id: str) -> bool:
    with _claim_lock:
        if addon_id in _claimed:
            return False
        _claimed.add(addon_id)
        return True


def release(addon_id: str):
    with _claim_lock:
        _claimed.discard(addon_id)
        _progress.pop(addon_id, None)
        _cancel.discard(addon_id)


def request_cancel(addon_id: str):
    """Stop the running download of this add-on (update window or 驱动和组件); it can be started again."""
    with _claim_lock:
        if addon_id in _claimed:
            _cancel.add(addon_id)


def cancel_requested(addon_id: str) -> bool:
    with _claim_lock:
        return addon_id in _cancel


def set_progress(addon_id: str, done: int, total: int):
    """The download progress of a claimed add-on, so 驱动和组件 can show an update running in the 组件更新 window."""
    with _claim_lock:
        if addon_id in _claimed:
            _progress[addon_id] = (int(done or 0), int(total or 0))


def progress(addon_id: str):
    """(done, total) of a running download, (0, 0) while preparing / installing, None when not updating."""
    with _claim_lock:
        if addon_id not in _claimed:
            return None
        return _progress.get(addon_id, (0, 0))


def busy(addon_id: str) -> bool:
    with _claim_lock:
        return addon_id in _claimed


# ── when to check ────────────────────────────────────────────────────────

def should_check(now: float = None) -> bool:
    """Once a day, like the app check (core/update_checker.py)."""
    try:
        with open(_CHECK_FILE, encoding='utf-8') as f:
            last = float(json.load(f).get('last_check', 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return True
    age = (now or time.time()) - last
    return not 0 <= age < COOLDOWN_S


def save_check(now: float = None):
    try:
        os.makedirs(os.path.dirname(_CHECK_FILE), exist_ok=True)
        with open(_CHECK_FILE, 'w', encoding='utf-8') as f:
            json.dump({'last_check': now or time.time()}, f)
    except OSError as e:
        log.debug('组件更新检查时间保存失败: %s', e)


def request_after_restart():
    """「一键更新」 is installing the app first: update every add-on at the next start without asking."""
    try:
        os.makedirs(os.path.dirname(_AFTER_RESTART_FILE), exist_ok=True)
        with open(_AFTER_RESTART_FILE, 'w', encoding='utf-8') as f:
            json.dump({'requested': time.time()}, f)
    except OSError as e:
        log.warning('组件更新标记保存失败: %s', e)


def cancel_after_restart():
    try:
        os.remove(_AFTER_RESTART_FILE)
    except OSError:
        pass


def take_after_restart() -> bool:
    """At startup: True (once) when 「一键更新」 asked to continue with the add-ons."""
    if not os.path.isfile(_AFTER_RESTART_FILE):
        return False
    cancel_after_restart()
    return True
