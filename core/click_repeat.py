"""
TEGG Touch - core/click_repeat.py
「连点」: while a mouse button is held on a button, click its field's action again and again
(2026-12-04; idea from FKB 1.7). Per field: interval between clicks and how long each click
holds. Stored on the button / wheel part as click_repeat {field: {'interval': ms, 'press': ms}};
a field without an entry keeps the normal behaviour (press on down, release on up).

Hover already has its own repeat (hover_repeat_interval); the wheel is one notch at a time.
"""

from __future__ import annotations

FIELDS = ('lclick', 'rclick', 'mclick', 'xbutton1', 'xbutton2')
DEFAULT_INTERVAL = 80
DEFAULT_PRESS = 30
MIN_INTERVAL = 10
MAX_INTERVAL = 5000


def clamp_press(interval: int, press: int) -> int:
    """Each click must end well before the next one, or it turns into a long press."""
    if interval > 14:
        return max(6, min(press, interval - 8))
    return max(6, min(press, 8))


def _int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize(raw) -> dict:
    out = {}
    if not isinstance(raw, dict):
        return out
    for field in FIELDS:
        entry = raw.get(field)
        if not isinstance(entry, dict):
            continue
        interval = max(MIN_INTERVAL, min(MAX_INTERVAL, _int(entry.get('interval'), DEFAULT_INTERVAL)))
        press = clamp_press(interval, _int(entry.get('press'), DEFAULT_PRESS))
        out[field] = {'interval': interval, 'press': press}
    return out


def timing(raw, field):
    """(interval, press) when the field repeats, else None."""
    entry = normalize(raw).get(field)
    return (entry['interval'], entry['press']) if entry else None
