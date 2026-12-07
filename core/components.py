"""
TEGG Touch - core/components.py
What needs installing or updating besides the built-in parts (design doc §13): the
app itself, the gamepad drivers and downloadable add-ons. Shown in 设置 → 驱动和组件.

Each entry answers, without touching the network unless asked (latest_*):
  name / purpose, installed version, the version we would install, state:
    'installed' | 'missing' | 'update' | 'reboot'
First-time installs keep their own explanation dialogs (toolbar); this page is for
managing them afterwards — updating, reinstalling, removing.
Built-in parts (the 语音 Vosk models, SDL3, ...) are deliberately not listed; the 语音V2 model pack is an add-on.
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)

APP = 'app'
GAMEPAD = 'gamepad-drivers'
VIDEO_ASSIST = 'video-assist'
VOICE_MODEL = 'voice-model'
VOICE_EN = 'voice-model-en'
SKILL = 'teggtouch-skill'
ORDER = (APP, GAMEPAD, VIDEO_ASSIST, VOICE_MODEL, VOICE_EN, SKILL)


def _cmp(a: str | None, b: str | None) -> int:
    """Compare dotted versions; None is the lowest."""
    if a == b:
        return 0
    if a is None:
        return -1
    if b is None:
        return 1

    def parts(v):
        out = []
        for p in str(v).lstrip('vV').split('.'):
            digits = ''.join(ch for ch in p if ch.isdigit())
            out.append(int(digits) if digits else 0)
        return out
    pa, pb = parts(a), parts(b)
    length = max(len(pa), len(pb))
    pa += [0] * (length - len(pa))
    pb += [0] * (length - len(pb))
    return (pa > pb) - (pa < pb)


def uninstall_version(name: str) -> str | None:
    """DisplayVersion of an installed program from the Windows uninstall list."""
    try:
        import winreg
    except ImportError:
        return None
    roots = ((winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
             (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'))
    for hive, path in roots:
        try:
            with winreg.OpenKey(hive, path) as base:
                for i in range(winreg.QueryInfoKey(base)[0]):
                    try:
                        with winreg.OpenKey(base, winreg.EnumKey(base, i)) as key:
                            display = str(winreg.QueryValueEx(key, 'DisplayName')[0])
                            if name.lower() in display.lower():
                                return str(winreg.QueryValueEx(key, 'DisplayVersion')[0])
                    except OSError:
                        continue
        except OSError:
            continue
    return None


def app_info() -> dict:
    from core.constants import APP_VERSION
    return {'id': APP, 'installed': APP_VERSION, 'state': 'installed'}


def gamepad_info() -> dict:
    """Both drivers in one entry: they are always installed together."""
    from core import gamepad_assist
    statuses = gamepad_assist.driver_status()
    versions = {}
    try:
        from core import gamepad_install, hidhide
        versions = {'vigem': gamepad_install._installed_version() or uninstall_version('ViGEm Bus'),
                    'hidhide': hidhide.installed_version() or uninstall_version('HidHide')}
    except Exception:
        log.debug('驱动版本读取失败', exc_info=True)
    drivers = []
    for key in ('vigem', 'hidhide'):
        spec = gamepad_assist.DRIVERS[key]
        state = statuses.get(key, 'missing')
        installed = versions.get(key)
        if state == 'ok' and installed and _cmp(installed, spec['version']) < 0:
            state = 'update'
        drivers.append({'key': key, 'name': spec['name'], 'present': state != 'missing',
                        'installed': installed if state != 'missing' else None,
                        'target': spec['version'], 'state': state})
    order = ('missing', 'reboot', 'update', 'ok')
    worst = min((d['state'] for d in drivers), key=order.index)
    state = {'ok': 'installed'}.get(worst, worst)
    return {'id': GAMEPAD, 'drivers': drivers, 'state': state,
            'needs': [d['key'] for d in drivers if d['state'] in ('missing', 'update')]}


def addon_info(latest: str | None = None, addon_id: str = VIDEO_ASSIST) -> dict:
    from core import addons
    status = addons.status(addon_id)
    installed = addons.installed_version(addon_id) if status == 'ready' else None
    if status == 'missing':
        state = 'missing'
    elif status == 'incompatible':
        state = 'update'
    elif latest and _cmp(installed, latest) < 0:
        state = 'update'
    else:
        state = 'installed'
    return {'id': addon_id, 'installed': installed, 'latest': latest, 'state': state,
            'dev': addons.is_dev(addon_id), 'loaded': addons.is_loaded(addon_id),
            'approx_mb': addons.REGISTRY[addon_id]['approx_mb']}


def skill_info(latest: str | None = None) -> dict:
    """The AI skill: always present (a copy ships with the app); 'update' when the server has a newer one."""
    from core import mcp_skills
    installed = mcp_skills.version()
    state = 'update' if latest and _cmp(installed, latest) < 0 else 'installed'
    return {'id': SKILL, 'installed': installed, 'latest': latest, 'state': state, 'origin': mcp_skills.origin()}


def latest_skill_version() -> str:
    """Network: the newest AI skill on our OSS (404 until one is published)."""
    from core import addons
    release = addons.fetch_release(SKILL)
    if addons.app_too_old(release):
        return ''                       # written for tools this app does not have yet
    return release.version


def latest_app_version() -> str:
    """Network: the newest stable app version on our OSS."""
    from core.update_checker import fetch_latest
    return fetch_latest().version


def latest_addon_version(addon_id: str = VIDEO_ASSIST) -> str:
    """Network: the newest add-on version for this Python."""
    from core import addons
    return addons.fetch_release(addon_id).version
