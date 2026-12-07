"""Shared profile-switch buttons and per-input destination selection.

A switch button is one shared definition (settings/profile_switches.json: name, triggers,
destination profiles) shown only in the profiles it belongs to: its destinations plus the
profile it was placed in (home_profile). Position and size are saved per profile in that
profile's own config as switch_layouts {switch_id: {x, y, w, h}} (2026-12-03). The x/y/w/h
kept in the shared file are the last ones used anywhere: a profile showing the button for
the first time starts from them (old shared buttons therefore keep their place everywhere).
Saving merges by switch_id, so buttons not shown in the current profile are never dropped;
deleting a button removes it from every profile.
"""

import json
import logging
import os

from core.constants import APP_DIR

TRIGGER_FIELDS = ('hover', 'lclick', 'rclick', 'mclick', 'wheelup', 'wheeldown',
                  'xbutton1', 'xbutton2')
SWITCHES_FILE = os.path.join(APP_DIR, 'settings', 'profile_switches.json')
logger = logging.getLogger(__name__)


def normalize_actions(actions):
    result = {}
    if not isinstance(actions, dict):
        return result
    for key in TRIGGER_FIELDS:
        action = actions.get(key)
        if not isinstance(action, dict) or action.get('mode') not in ('fixed', 'cycle'):
            continue
        raw = action.get('profiles', [])
        if not isinstance(raw, list):
            continue
        names = list(dict.fromkeys(n for n in raw if isinstance(n, str) and n.strip()))
        if names:
            result[key] = {'mode': action['mode'],
                           'profiles': names[:1] if action['mode'] == 'fixed' else names}
    return result


def select_destination(action, current, available):
    """Cycle after the current profile; start at the first entry when outside the list."""
    if not action:
        return None
    if action['mode'] == 'fixed':
        target = action['profiles'][0] if action['profiles'] else None
        return target if target in available else None
    names = [n for n in action['profiles'] if n in available]
    if not names:
        return None
    return names[(names.index(current) + 1) % len(names)] if current in names else names[0]


def load_switch_buttons():
    try:
        with open(SWITCHES_FILE, encoding='utf-8') as source:
            buttons = json.load(source)
        return [b for b in buttons if isinstance(b, dict) and b.get('type') == 'profile_switch'] if isinstance(buttons, list) else []
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        logger.exception('Cannot load shared profile-switch buttons')
        return []


def save_switch_buttons(buttons):
    from core.config_manager import _atomic_write_json
    os.makedirs(os.path.dirname(SWITCHES_FILE), exist_ok=True)
    _atomic_write_json(SWITCHES_FILE, buttons)


GEOMETRY = ('x', 'y', 'w', 'h')


def destinations(button: dict) -> set:
    actions = button.get('profile_actions') or {}
    return {n for a in actions.values() if isinstance(a, dict) for n in a.get('profiles', []) or []}


def visible_in(button: dict, profile) -> bool:
    """Shown in its destination profiles and in the profile it was placed in.
    profile None (no profile context) or a button without home and destinations: shown."""
    if profile is None:
        return True
    home = button.get('home_profile') or ''
    dests = destinations(button)
    if not home and not dests:
        return True
    return profile == home or profile in dests


def merge_save(on_scene: list):
    """Write the buttons shown now; keep every other shared button as it is."""
    current = {b.get('switch_id'): b for b in on_scene if b.get('switch_id')}
    kept = []
    for b in load_switch_buttons():
        sid = b.get('switch_id')
        kept.append(current.pop(sid) if sid in current else b)
    kept.extend(current.values())          # new buttons
    save_switch_buttons(kept)


def delete_switch(switch_id: str) -> bool:
    """Remove a switch button from every profile."""
    buttons = load_switch_buttons()
    left = [b for b in buttons if b.get('switch_id') != switch_id]
    if len(left) == len(buttons):
        return False
    save_switch_buttons(left)
    return True


def rename_profile_refs(old: str, new: str) -> bool:
    """A profile was renamed: follow it in destinations and home_profile."""
    buttons = load_switch_buttons()
    changed = False
    for b in buttons:
        if b.get('home_profile') == old:
            b['home_profile'] = new
            changed = True
        for action in (b.get('profile_actions') or {}).values():
            names = action.get('profiles') if isinstance(action, dict) else None
            if names and old in names:
                action['profiles'] = [new if n == old else n for n in names]
                changed = True
    if changed:
        save_switch_buttons(buttons)
    return changed
