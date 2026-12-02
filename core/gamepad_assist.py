"""
TEGG Touch - core/gamepad_assist.py
Driver readiness and one-step installation for Gamepad Assist.

Gamepad Assist needs two free, open-source drivers by nefarius (both MIT):
  - ViGEmBus 1.22.0: the virtual Xbox controller the game receives;
  - HidHide 1.5.230: hides the physical controllers from the game.
Both installers ship in assets/drivers and are verified by SHA256 before use.
They are installed only when the user turns the feature on.

Install order of preference (per driver):
  1. bundled installer, both drivers in ONE elevated step (a single UAC prompt),
     silent with /qn /norestart;
  2. winget (official package) for any driver whose bundled installer failed;
  3. the official release page in the browser.
Never reboots on its own: a "reboot" result tells the user to restart later.

Status checks used by the toolbar are lightweight (registry / service state) and
never create a virtual device. Set TEGG_SIMULATE_GP_ASSIST to
missing | vigem_only | reboot | ready to exercise every screen without drivers.
"""

from __future__ import annotations

import hashlib
import logging
import os
import subprocess
import sys
import tempfile
import webbrowser

log = logging.getLogger(__name__)

DRIVERS = {
    'vigem': {
        'name': 'ViGEmBus',
        'file': 'ViGEmBus_Setup.exe',
        'version': '1.22.0',
        'sha256': '89220A7865076B342892F98865F3499FB7C4CFD673159E89D352C360FD014C6A',
        'winget': 'ViGEm.ViGEmBus',
        'page': 'https://github.com/nefarius/ViGEmBus/releases/tag/v1.22.0',
    },
    'hidhide': {
        'name': 'HidHide',
        'file': 'HidHide_Setup.exe',
        'version': '1.5.230',
        'sha256': 'F4BBBCB82E6258641B887C74BC81C4C5F66E4AA811808DFC304347687B7605F6',
        'winget': 'Nefarius.HidHide',
        'page': 'https://github.com/nefarius/HidHide/releases/tag/v1.5.230.0',
    },
}
SILENT_ARGS = '/qn /norestart'
REBOOT_CODES = (3010, 1641)
CANCEL_CODES = (1223, 1602)
SIMULATE_ENV = 'TEGG_SIMULATE_GP_ASSIST'
_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


# ── status ───────────────────────────────────────────────────────────────

def _simulated() -> dict | None:
    value = os.environ.get(SIMULATE_ENV, '').strip().lower()
    table = {
        'missing': {'vigem': 'missing', 'hidhide': 'missing'},
        'vigem_only': {'vigem': 'ok', 'hidhide': 'missing'},
        'reboot': {'vigem': 'ok', 'hidhide': 'reboot'},
        'ready': {'vigem': 'ok', 'hidhide': 'ok'},
    }
    return dict(table[value]) if value in table else None


def _vigem_status() -> str:
    from core import gamepad_install
    if gamepad_install.palette_ready():
        return 'ok'
    return 'missing' if gamepad_install._installed_version() is None else 'reboot'


def driver_status() -> dict:
    """{'vigem': ok|missing|reboot, 'hidhide': ...}. Lightweight, no device created."""
    simulated = _simulated()
    if simulated is not None:
        return simulated
    from core import hidhide
    return {'vigem': _vigem_status(), 'hidhide': hidhide.status()}


def overall(statuses: dict) -> str:
    """'ready' | 'reboot' | 'missing' for the toolbar tab."""
    values = set(statuses.values())
    if 'missing' in values:
        return 'missing'
    return 'reboot' if 'reboot' in values else 'ready'


def verify() -> dict:
    """End-to-end check used after installing: creates a virtual pad once."""
    simulated = _simulated()
    if simulated is not None:
        return simulated
    from core import gamepad_install, hidhide
    from engine.gamepad_engine import retry_import
    retry_import()
    gamepad_install.invalidate_status_cache()
    state, _ = gamepad_install.detect_status()
    vigem = {gamepad_install.Status.READY_OK: 'ok', gamepad_install.Status.NEEDS_UPDATE: 'ok',
             gamepad_install.Status.NOT_INSTALLED: 'missing'}.get(state, 'reboot')
    return {'vigem': vigem, 'hidhide': hidhide.status()}


# ── bundled installers ───────────────────────────────────────────────────

def bundled_path(key: str) -> str:
    from core.constants import APP_DIR
    return os.path.join(APP_DIR, 'assets', 'drivers', DRIVERS[key]['file'])


def bundled_ok(key: str) -> bool:
    """Bundled installer present and byte-identical to the pinned official release."""
    path = bundled_path(key)
    try:
        digest = hashlib.sha256()
        with open(path, 'rb') as source:
            for chunk in iter(lambda: source.read(1 << 20), b''):
                digest.update(chunk)
    except OSError:
        return False
    ok = digest.hexdigest().upper() == DRIVERS[key]['sha256']
    if not ok:
        log.error("Bundled %s installer failed its SHA256 check", key)
    return ok


def build_install_script(keys: list[str], result_file: str) -> str:
    """Batch script run elevated once; records each installer's exit code."""
    lines = ['@echo off', f'type nul > "{result_file}"']
    for key in keys:
        lines.append(f'"{bundled_path(key)}" {SILENT_ARGS}')
        lines.append(f'echo {key}=%errorlevel%>> "{result_file}"')
    return '\r\n'.join(lines) + '\r\n'


def parse_results(text: str) -> dict:
    codes = {}
    for line in text.splitlines():
        key, _, value = line.strip().partition('=')
        try:
            codes[key.strip()] = int(value.strip())
        except ValueError:
            continue
    return codes


def classify(code: int | None) -> str:
    if code == 0:
        return 'ok'
    if code in REBOOT_CODES:
        return 'reboot'
    if code in CANCEL_CODES:
        return 'cancelled'
    return 'failed'


def _install_bundled(keys: list[str], progress) -> tuple[dict, str]:
    """One UAC prompt for all bundled installers. Returns ({key: outcome}, message)."""
    from core.gamepad_install import _run_elevated_wait
    work = tempfile.mkdtemp(prefix='tegg_gp_')
    result_file = os.path.join(work, 'result.txt')
    script = os.path.join(work, 'install.cmd')
    with open(script, 'w', encoding='mbcs' if sys.platform == 'win32' else 'utf-8') as target:
        target.write(build_install_script(keys, result_file))
    progress('uac', 15)
    rc, error = _run_elevated_wait('cmd.exe', f'/c ""{script}""', timeout_ms=900000, show=0)
    if rc == -1:
        cancelled = '1223' in error or 'cancel' in error.lower() or '取消' in error
        return {k: 'cancelled' if cancelled else 'failed' for k in keys}, error
    try:
        with open(result_file, encoding='utf-8', errors='replace') as source:
            codes = parse_results(source.read())
    except OSError:
        codes = {}
    log.info("Bundled driver install exit codes: %s", codes)
    return {k: classify(codes.get(k)) for k in keys}, ''


def _install_winget(key: str) -> str:
    try:
        proc = subprocess.run(
            ['winget', 'install', '--id', DRIVERS[key]['winget'], '-e', '--silent',
             '--accept-package-agreements', '--accept-source-agreements'],
            capture_output=True, text=True, timeout=900, creationflags=_NO_WINDOW)
        log.info("winget %s returncode=%s", key, proc.returncode)
        return classify(proc.returncode)
    except Exception as e:
        log.warning("winget install %s failed: %s", key, e)
        return 'failed'


def install(keys: list[str] | None = None, progress=None) -> dict:
    """Install the missing drivers. Blocking; call from a worker thread.

    progress(stage, percent) stages: verify, uac, installing, winget, checking.
    Returns {'outcomes': {key: ok|reboot|cancelled|failed}, 'status': {...},
             'result': ready|reboot|cancelled|failed, 'message': str}.
    """
    progress = progress or (lambda stage, percent: None)
    statuses = driver_status()
    keys = keys or [k for k, v in statuses.items() if v == 'missing']
    outcomes = {}
    message = ''
    if keys and _simulated() is None:
        progress('verify', 5)
        bundled = [k for k in keys if bundled_ok(k)]
        if bundled:
            progress('installing', 30)
            outcomes, message = _install_bundled(bundled, progress)
        if any(v == 'cancelled' for v in outcomes.values()):
            return {'outcomes': outcomes, 'status': statuses, 'result': 'cancelled',
                    'message': message}
        for key in keys:
            if outcomes.get(key) in (None, 'failed'):
                progress('winget', 60)
                outcomes[key] = _install_winget(key)
    progress('checking', 90)
    final = verify()
    for key, outcome in outcomes.items():
        if outcome == 'reboot' and final.get(key) != 'ok':
            final[key] = 'reboot'
    result = overall(final)
    if result == 'missing':
        result = 'failed'
    return {'outcomes': outcomes, 'status': final, 'result': result, 'message': message}


def open_official_page(key: str):
    webbrowser.open(DRIVERS[key]['page'])


def _tracked_install(fn):
    """Usage statistics: driver install outcomes (core/telemetry.py; no-op when off)."""
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        from core import telemetry
        try:
            out = fn(*args, **kwargs)
        except Exception as e:
            telemetry.track('component', id='gamepad-drivers', action='install', result='error', code=type(e).__name__)
            raise
        telemetry.track('component', id='gamepad-drivers', action='install',
                        result=str((out or {}).get('result', 'unknown')) if isinstance(out, dict) else 'ok')
        return out
    return wrapper


install = _tracked_install(install)
