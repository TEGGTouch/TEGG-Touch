"""
TEGG Touch - core/pad_bindings.py
Which physical controller sits on which card (手柄 1..6), remembered on this PC only.

Profiles store gamepad settings by card position ("1".."6") so they can be shared and
never carry hardware ids. A controller that reports a serial number (PlayStation,
Switch Pro, ...; for Bluetooth pads the serial is the Bluetooth address) gets a device
key with a salted hash instead of the raw serial:

    device_key(0x054c, 0x0ce6, '10-18-49-26-01-bd')  ->  '054c:0ce6:3f9a0c1e7b2d'

The salt is random per install, so the hash cannot be matched across PCs. When the
user saves settings on a card, that controller is bound to the card here
(settings/pad_bindings.json), and core.pads.SlotBoard puts it back on the same card
next time. The file is never exported with a profile or a settings pack.

Profiles from before (0.6.0 development builds) used raw device keys such as
'054c:0ce6:<bluetooth address>'; to_positions() turns them into positions.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import threading

log = logging.getLogger(__name__)

POSITIONS = ('1', '2', '3', '4', '5', '6')

_LEGACY = re.compile(r'([0-9a-f]{4}:[0-9a-f]{4}):(.+?)(?:#\d+)?', re.IGNORECASE)

_lock = threading.Lock()
_path = None            # None = settings/pad_bindings.json next to hotkeys.json
_data = None            # cached {'salt': str, 'bindings': {device key: position}}


def use_file(path):
    """Tests: read / write bindings at `path` (None = the normal settings file)."""
    global _path, _data
    with _lock:
        _path, _data = path, None


def _file() -> str:
    if _path:
        return _path
    from core.constants import HOTKEYS_FILE
    return os.path.join(os.path.dirname(HOTKEYS_FILE), 'pad_bindings.json')


def _load() -> dict:
    global _data
    if _data is None:
        data = {}
        try:
            with open(_file(), encoding='utf-8') as f:
                data = json.load(f)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            log.warning("Cannot read controller bindings: %s", e)
        salt = data.get('salt') if isinstance(data, dict) else None
        bindings = data.get('bindings') if isinstance(data, dict) else None
        _data = {'salt': salt if isinstance(salt, str) and len(salt) >= 16 else None,
                 'bindings': {str(k): int(v) for k, v in (bindings or {}).items()
                              if str(v) in POSITIONS} if isinstance(bindings, dict) else {}}
        if _data['salt'] is None:
            _data['salt'] = secrets.token_hex(16)
            _save()
    return _data


def _save():
    path = _file()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(_data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError as e:
        log.warning("Cannot save controller bindings: %s", e)


def device_key(vid: int, pid: int, serial: str) -> str:
    """Stable, non-identifying key for a controller that reports a serial number."""
    with _lock:
        salt = _load()['salt']
    digest = hashlib.sha256((salt + serial.strip().lower()).encode('utf-8')).hexdigest()
    return f'{vid:04x}:{pid:04x}:{digest[:12]}'


def legacy_key(key: str) -> str | None:
    """Old profile key with a raw serial ('054c:0ce6:<serial>') -> today's device key."""
    m = _LEGACY.fullmatch(str(key))
    if not m:
        return None
    vid, pid = (int(part, 16) for part in m.group(1).split(':'))
    return device_key(vid, pid, m.group(2))


def stable(key) -> bool:
    """True when the key names one physical controller (has a serial), so it can be bound.
    Keys by connection order ('045e:0b13#1', 'xinput-2') and duplicates ('...#7') cannot."""
    key = str(key or '')
    return key.count(':') == 2 and '#' not in key


def position(key) -> int | None:
    with _lock:
        return _load()['bindings'].get(str(key))


def reserved() -> dict:
    """{position: device key} for every bound controller."""
    with _lock:
        return {pos: key for key, pos in _load()['bindings'].items()}


def bind(key, pos) -> bool:
    """Remember that `key` belongs on card `pos` (one controller per card). False when the
    key cannot be bound (no serial) or nothing changed."""
    if not stable(key) or str(pos) not in POSITIONS:
        return False
    pos = int(pos)
    with _lock:
        bindings = _load()['bindings']
        if bindings.get(key) == pos and list(bindings.values()).count(pos) == 1:
            return False
        for other in [k for k, p in bindings.items() if p == pos]:
            del bindings[other]
        bindings[key] = pos
        _save()
    return True


def to_positions(controllers, remember: bool = False) -> dict:
    """Profile `controllers` with every device key moved onto a card position.

    Position keys stay where they are. A device key takes the card its controller is bound
    to (remember=True only: also looks up bindings, and binds an unbound controller), else 'xinput-N' prefers N,
    else the lowest free card; keys that no longer fit are dropped. Values are untouched."""
    if not isinstance(controllers, dict):
        return {}
    out = {str(k): v for k, v in controllers.items() if str(k) in POSITIONS}
    for key, value in controllers.items():
        key = str(key)
        if key in POSITIONS:
            continue
        device = legacy_key(key) if remember else None
        want = position(device) if device else None
        if want is None and key.startswith('xinput-') and key[7:] in POSITIONS:
            want = int(key[7:])
        if want is None or str(want) in out:
            want = next((int(p) for p in POSITIONS if p not in out), None)
        if want is None:
            log.warning("Gamepad settings for a controller dropped: all %d cards are used", len(POSITIONS))
            continue
        out[str(want)] = value
        if device and position(device) is None:     # first profile that names it decides its card
            bind(device, want)
    return dict(sorted(out.items()))
