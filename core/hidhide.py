"""
TEGG Touch - core/hidhide.py
HidHide (nefarius, MIT) detection and a crash-safe hiding session via HidHideCLI.

Why a "session": HidHide v1.5.230 (latest official release) only has a persistent
configuration. Its README asks integrations not to assume ownership of that
configuration, so we write down exactly what we change *before* changing it
(settings/hidhide_session.json) and undo only those changes:
  - our executable added to the whitelist,
  - devices we added to the blacklist,
  - the cloak switched on (only if it was off before).
If TEGG Touch dies while hiding, a watchdog process (core/hidhide_watchdog.py,
started with the first session) undoes it within a second; recover_if_needed() on
the next start is the second line of defence.

Newer HidHide sources add a per-process "session blacklist" that the driver clears
on process exit; switch to it once an official release ships it.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time

log = logging.getLogger(__name__)

_REG_APP = (r"SOFTWARE\Nefarius Software Solutions e.U."
            r"\Nefarius Software Solutions e.U. HidHide")
_REG_DEP = r"Installer\Dependencies\NSS.Drivers.HidHide.x64"
_DEFAULT_DIR = r"C:\Program Files\Nefarius Software Solutions\HidHide"
_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _session_file() -> str:
    from core.constants import APP_DIR
    return os.path.join(APP_DIR, 'settings', 'hidhide_session.json')


# ── detection ────────────────────────────────────────────────────────────

def _reg_value(hive_name: str, key: str, value: str):
    if sys.platform != 'win32':
        return None
    try:
        import winreg
        hive = getattr(winreg, hive_name)
        for view in (winreg.KEY_WOW64_64KEY, 0):
            try:
                with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as k:
                    return winreg.QueryValueEx(k, value)[0]
            except OSError:
                continue
    except Exception:
        pass
    return None


def installed_version() -> str | None:
    """Version string when HidHide is installed, else None."""
    version = _reg_value('HKEY_CLASSES_ROOT', _REG_DEP, 'Version')
    if version:
        return str(version)
    return '' if cli_path() else None


def install_dir() -> str | None:
    # README documents the key under HKCR; installers usually write HKLM. Try both.
    path = (_reg_value('HKEY_LOCAL_MACHINE', _REG_APP, 'Path')
            or _reg_value('HKEY_CLASSES_ROOT', _REG_APP, 'Path'))
    if path and os.path.isdir(str(path)):
        return str(path)
    return _DEFAULT_DIR if os.path.isdir(_DEFAULT_DIR) else None


def cli_path() -> str | None:
    base = install_dir()
    if not base:
        return None
    for rel in (os.path.join('x64', 'HidHideCLI.exe'), 'HidHideCLI.exe'):
        candidate = os.path.join(base, rel)
        if os.path.isfile(candidate):
            return candidate
    return None


def service_running() -> bool:
    if sys.platform != 'win32':
        return False
    try:
        out = subprocess.run(['sc', 'query', 'HidHide'], capture_output=True, text=True,
                             timeout=5, creationflags=_NO_WINDOW)
        return 'RUNNING' in out.stdout
    except Exception as e:
        log.debug("sc query HidHide failed: %s", e)
        return False


def status() -> str:
    """'ok' | 'reboot' (installed, driver not loaded yet) | 'missing'. Lightweight."""
    if installed_version() is None:
        return 'missing'
    return 'ok' if service_running() and cli_path() else 'reboot'


# ── CLI ──────────────────────────────────────────────────────────────────

def _decode(raw: bytes) -> str:
    if raw.startswith(b'\xff\xfe') or (len(raw) > 1 and raw[1:2] == b'\x00'):
        return raw.decode('utf-16-le', errors='replace').lstrip('\ufeff')
    for encoding in ('utf-8', 'mbcs'):
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode('latin-1')


def run_cli(*args: str, timeout: float = 8.0) -> tuple[int, str]:
    """Run HidHideCLI with the given arguments; (-1, reason) when unavailable."""
    exe = cli_path()
    if not exe:
        return -1, 'HidHideCLI not found'
    try:
        proc = subprocess.run([exe, *args], capture_output=True, timeout=timeout,
                              creationflags=_NO_WINDOW)
        return proc.returncode, _decode(proc.stdout or b'') + _decode(proc.stderr or b'')
    except Exception as e:
        log.warning("HidHideCLI %s failed: %s", args, e)
        return -1, str(e)


def _quoted_values(output: str, flag: str) -> list[str]:
    """Parse lines like `--dev-hide "HID\\VID_..."` printed by the list commands."""
    values = []
    for line in output.splitlines():
        line = line.strip()
        if line.startswith(flag):
            value = line[len(flag):].strip().strip('"')
            if value:
                values.append(value)
    return values


def cloak_state() -> bool | None:
    rc, out = run_cli('--cloak-state')
    if rc != 0:
        return None
    if '--cloak-on' in out:
        return True
    if '--cloak-off' in out:
        return False
    return None


def app_list() -> list[str]:
    return _quoted_values(run_cli('--app-list')[1], '--app-reg')


def hidden_devices() -> list[str]:
    return _quoted_values(run_cli('--dev-list')[1], '--dev-hide')


def _walk_devices(node, out):
    if isinstance(node, dict):
        if node.get('deviceInstancePath'):
            out.append(node)
        for value in node.values():
            _walk_devices(value, out)
    elif isinstance(node, list):
        for value in node:
            _walk_devices(value, out)


def _parent_of(instance_path: str) -> tuple[str, str]:
    """(parent instance id, parent's driver service) from the Windows device tree; ('', '')
    when unknown. Used to recognise pads that sit on a virtual bus."""
    if sys.platform != 'win32' or not instance_path:
        return '', ''
    try:
        import ctypes
        from ctypes import wintypes
        cm = ctypes.windll.cfgmgr32
        cm.CM_Locate_DevNodeW.argtypes = [ctypes.POINTER(wintypes.DWORD), ctypes.c_wchar_p, wintypes.ULONG]
        cm.CM_Get_Parent.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, wintypes.ULONG]
        cm.CM_Get_Device_IDW.argtypes = [wintypes.DWORD, ctypes.c_wchar_p, wintypes.ULONG, wintypes.ULONG]
        cm.CM_Get_DevNode_Registry_PropertyW.argtypes = [
            wintypes.DWORD, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG), ctypes.c_void_p,
            ctypes.POINTER(wintypes.ULONG), wintypes.ULONG]
        node, parent = wintypes.DWORD(), wintypes.DWORD()
        if cm.CM_Locate_DevNodeW(ctypes.byref(node), instance_path, 0) != 0:
            return '', ''
        if cm.CM_Get_Parent(ctypes.byref(parent), node, 0) != 0:
            return '', ''
        parent_id = ctypes.create_unicode_buffer(512)
        if cm.CM_Get_Device_IDW(parent, parent_id, 512, 0) != 0:
            return '', ''
        service = ctypes.create_unicode_buffer(256)
        size = wintypes.ULONG(ctypes.sizeof(service))
        _CM_DRP_SERVICE = 5
        if cm.CM_Get_DevNode_Registry_PropertyW(parent, _CM_DRP_SERVICE, None, service,
                                                ctypes.byref(size), 0) != 0:
            service.value = ''
        return parent_id.value, service.value
    except Exception as e:
        log.debug("Device parent lookup failed for %s: %s", instance_path, e)
        return '', ''


def _on_virtual_bus(instance_path: str) -> bool:
    parent, service = _parent_of(instance_path)
    return service.upper() == 'VIGEMBUS' or parent.upper().startswith('ROOT\\')


def is_virtual(device: dict) -> bool:
    """Our own ViGEm pad (and other root-enumerated virtual devices) must never be hidden.

    A ViGEm pad's base container looks like a real one (`USB\\VID_045E&PID_028E\\01`)
    and carries no "ViGEm" text, so the device tree decides: its parent is the
    ViGEmBus node (`ROOT\\SYSTEM\\0001`), while a real pad hangs off a USB hub or a
    Bluetooth enumerator."""
    text = ' '.join(str(device.get(k, '')) for k in
                    ('deviceInstancePath', 'baseContainerDeviceInstancePath',
                     'description', 'product')).upper()
    base = str(device.get('baseContainerDeviceInstancePath', ''))
    if 'VIGEM' in text or base.upper().startswith('ROOT\\'):
        return True
    path = str(device.get('deviceInstancePath', ''))
    return any(_on_virtual_bus(p) for p in dict.fromkeys(x for x in (base, path) if x))


def gaming_devices(output: str | None = None, include_absent: bool = False) -> list[dict]:
    """Physical gaming devices from `--dev-gaming` (JSON), virtual pads excluded.
    include_absent: also controllers Windows remembers but that are off / unplugged right now
    (hiding them up front means they are hidden from the moment they come back)."""
    if output is None:
        rc, output = run_cli('--dev-gaming')
        if rc != 0:
            return []
    start = min([i for i in (output.find('['), output.find('{')) if i >= 0], default=-1)
    if start < 0:
        return []
    try:
        data = json.loads(output[start:])
    except ValueError:
        log.warning("Cannot parse HidHide device list")
        return []
    found = []
    _walk_devices(data, found)
    devices, seen = [], set()
    for device in found:
        path = device['deviceInstancePath']
        absent = str(device.get('present', 'true')).lower() == 'false'
        if path in seen or is_virtual(device) or (absent and not include_absent):
            continue
        seen.add(path)
        devices.append(device)
    return devices


# ── crash-safe hiding session ────────────────────────────────────────────

def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path)) if path else ''


def _read_session() -> dict | None:
    try:
        with open(_session_file(), encoding='utf-8') as source:
            data = json.load(source)
        return data if isinstance(data, dict) else None
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        log.exception("Unreadable HidHide session record")
        return {'apps': [], 'devices': [], 'cloak_on': False}


def _write_session(data: dict):
    from core.config_manager import _atomic_write_json
    os.makedirs(os.path.dirname(_session_file()), exist_ok=True)
    _atomic_write_json(_session_file(), data)


def session_active() -> bool:
    return _read_session() is not None


def begin_session(app_paths: list[str], device_paths: list[str]) -> tuple[bool, str]:
    """Whitelist our process, hide the devices and switch the cloak on, recording
    each change first. Returns (ok, message)."""
    if session_active():
        end_session()
    if status() != 'ok':
        return False, 'HidHide is not ready'
    previous_cloak = cloak_state()
    if previous_cloak is None:
        return False, 'HidHide did not report its state'
    registered = {_norm(p) for p in app_list()}
    hidden = {d.upper() for d in hidden_devices()}
    plan = {
        'apps': [p for p in dict.fromkeys(app_paths) if _norm(p) not in registered],
        'devices': [d for d in dict.fromkeys(device_paths) if d.upper() not in hidden],
        'cloak_on': not previous_cloak,
        'pid': os.getpid(),
        'time': time.time(),
    }
    _write_session(plan)      # intent first: a crash after this point is recoverable
    _ensure_watchdog()
    for app in plan['apps']:
        run_cli('--app-reg', app)
    for device in plan['devices']:
        run_cli('--dev-hide', device)
    if plan['cloak_on']:
        run_cli('--cloak-on')
    if cloak_state() is not True:
        end_session()
        return False, 'HidHide did not enable hiding'
    log.info("HidHide session: %d app(s), %d device(s), cloak switched=%s",
             len(plan['apps']), len(plan['devices']), plan['cloak_on'])
    return True, ''


_watchdog = None


def _ensure_watchdog():
    """Start the crash watchdog once per process (it outlives us only to clean up)."""
    global _watchdog
    if _watchdog is not None and _watchdog.poll() is None:
        return
    pid = str(os.getpid())
    if getattr(sys, 'frozen', False):
        cmd = [sys.executable, '--hidhide-watchdog', pid]
    else:
        main_py = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'main.py')
        cmd = [sys.executable, main_py, '--hidhide-watchdog', pid]
    try:
        _watchdog = subprocess.Popen(
            cmd, cwd=os.path.dirname(cmd[1] if len(cmd) == 4 else sys.executable),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=_NO_WINDOW | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0),
            close_fds=True)
        log.info("HidHide watchdog started (pid %s)", _watchdog.pid)
    except Exception:
        log.exception("HidHide watchdog could not start (restore falls back to the next start)")


def hide_more(device_paths: list[str]) -> int:
    """Add devices to the running session (a controller connected after hiding began).
    Recorded before hiding, like begin_session. Returns how many were added."""
    plan = _read_session()
    if plan is None:
        return 0
    hidden = {d.upper() for d in hidden_devices()}
    new = [d for d in dict.fromkeys(device_paths) if d.upper() not in hidden]
    if not new:
        return 0
    plan['devices'] = list(plan.get('devices', [])) + new
    _write_session(plan)
    for device in new:
        run_cli('--dev-hide', device)
    log.info("HidHide session: hid %d more device(s)", len(new))
    return len(new)


def end_session() -> bool:
    """Undo exactly what begin_session recorded. Safe to call when nothing is active."""
    plan = _read_session()
    if plan is None:
        return False
    if cli_path():
        if plan.get('cloak_on'):
            run_cli('--cloak-off')
        for device in plan.get('devices', []):
            run_cli('--dev-unhide', device)
        for app in plan.get('apps', []):
            run_cli('--app-unreg', app)
    try:
        os.remove(_session_file())
    except FileNotFoundError:
        pass
    log.info("HidHide session restored")
    return True


def recover_if_needed() -> bool:
    """At start-up: a leftover record means we exited while hiding. Restore it."""
    if not session_active():
        return False
    log.warning("Restoring controllers left hidden by a previous run")
    return end_session()
