"""
TEGG Touch - core/button_config.py
A button's "configuration" for the config brush and for clearing the wheel (clear_all).

Normal buttons (ButtonData), wheel sectors (WheelSectorData) and rings (WheelRingData)
share the same action and timing fields, so their configuration can be copied between
them; gamepad buttons are ButtonData too (same fields, only another colour). Position, size,
colour and type are never part of it, so a gamepad button stays a gamepad button. Sticks,
the steering wheel, centre bands and profile switches have other fields and are not
brushable.
"""

from __future__ import annotations

ACTION_FIELDS = ('hover', 'hover_toggle', 'lclick', 'rclick', 'mclick',
                 'wheelup', 'wheeldown', 'xbutton1', 'xbutton2')
TIMING_FIELDS = ('hover_delay', 'hover_release_delay', 'hover_repeat_interval', 'hover_mode',
                 'hover_toggle_delay', 'hover_toggle_release_delay', 'hover_toggle_repeat_interval',
                 'click_repeat')
CONFIG_FIELDS = ('name',) + ACTION_FIELDS + TIMING_FIELDS

_BRUSHABLE_BUTTON_TYPES = ('normal', 'moba', 'gp_button')   # 手柄键同一套字段, 只是配色不同


def is_brushable(data) -> bool:
    """Normal / MOBA buttons and wheel parts (wheel data has no btn_type)."""
    if data is None or not all(hasattr(data, f) for f in ('name', 'hover', 'lclick')):
        return False
    btn_type = getattr(data, 'btn_type', None)
    return btn_type is None or btn_type in _BRUSHABLE_BUTTON_TYPES


def extract(data) -> dict:
    from copy import deepcopy
    return {f: deepcopy(getattr(data, f)) for f in CONFIG_FIELDS if hasattr(data, f)}


def apply(data, config: dict):
    """Write a configuration onto a button / wheel part (fields it lacks are skipped)."""
    from copy import deepcopy
    for f in CONFIG_FIELDS:
        if f in config and hasattr(data, f):
            setattr(data, f, deepcopy(config[f]))


def clear_actions(data):
    """Empty every action; names and timing stay."""
    for f in ACTION_FIELDS:
        if hasattr(data, f):
            setattr(data, f, '')


def clear_all(data):
    """Back to a blank part: no name, no actions, default timing (position / angle stay)."""
    blank = type(data)()
    for f in CONFIG_FIELDS:
        if hasattr(data, f):
            setattr(data, f, getattr(blank, f))
    if hasattr(data, 'name'):
        data.name = ''


def has_actions(config: dict) -> bool:
    return any(config.get(f) for f in ACTION_FIELDS)
