"""
TEGG Touch - core/key_zones.py
Zone key mapping: a group of physical keys that all act as one target.

For players who cannot hit single keys precisely: e.g. the upper half of the
keyboard is W, the left half A … so pressing roughly the right area is enough.

Profile keys:
  key_remap_mode: 'single' (per-key remaps, the existing key_remaps) | 'zone'
  key_zones: [{'id': 3, 'color': '#38BDF8', 'keys': ['q', 'w', ...], 'dst': 'w', 'mode': 'hold'}]
Only the set selected by key_remap_mode is used while running; key_remap_enabled
(F2 / the checkbox) switches either set on or off.

Rules:
  - F1-F12 and TEGG Touch's own hotkeys can never join a zone (they include the way
    out of run mode);
  - a key belongs to at most one zone; adding it to a new zone moves it, and a
    zone left empty is removed;
  - zones always use "hold"; the keyboard hook reference-counts each target so
    the target stays down until the last key of the zone is released;
  - every zone gets its own colour: by creation order, skipping colours in use.
"""

from __future__ import annotations

F_ROW = frozenset(f'f{i}' for i in range(1, 13))
ZONE_COLORS = ('#38BDF8', '#4ADE80', '#F472B6', '#A78BFA', '#FB923C', '#FACC15',
               '#2DD4BF', '#F87171', '#818CF8', '#A3E635', '#E879F9', '#94A3B8')


def allowed(key: str, reserved=frozenset()) -> bool:
    key = (key or '').strip().lower()
    return bool(key) and key not in F_ROW and key not in reserved


def normalize_zones(raw) -> list:
    zones, taken, used_ids = [], set(), set()
    if not isinstance(raw, list):
        return zones
    for item in raw:
        if not isinstance(item, dict):
            continue
        dst = str(item.get('dst', '') or '').strip()
        keys = []
        for key in item.get('keys') or []:
            key = str(key).strip().lower()
            if allowed(key) and key not in taken and key not in keys:
                keys.append(key)
        if not dst or not keys:
            continue
        try:
            zone_id = int(item.get('id'))
        except (TypeError, ValueError):
            zone_id = 0
        if zone_id <= 0 or zone_id in used_ids:
            zone_id = max(used_ids, default=0) + 1
        used_ids.add(zone_id)
        color = str(item.get('color', '') or '')
        taken.update(keys)
        zones.append({'id': zone_id, 'color': color, 'keys': keys, 'dst': dst, 'mode': 'hold'})
    # repair missing / duplicate colours in creation order
    seen = set()
    for zone in zones:
        if zone['color'] not in ZONE_COLORS or zone['color'] in seen:
            zone['color'] = next_color(zones, exclude=seen)
        seen.add(zone['color'])
    return zones


def next_color(zones, exclude=frozenset()) -> str:
    used = {z.get('color') for z in zones} | set(exclude)
    for color in ZONE_COLORS:
        if color not in used:
            return color
    return ZONE_COLORS[len(zones) % len(ZONE_COLORS)]


def zone_of(zones, key: str):
    for zone in zones:
        if key in zone['keys']:
            return zone
    return None


def remove_keys(zones, keys) -> list:
    keys = set(keys)
    result = []
    for zone in zones:
        left = [k for k in zone['keys'] if k not in keys]
        if left:
            result.append({**zone, 'keys': left})
    return result


def assign(zones, keys, dst, reserved=frozenset()) -> tuple[list, list]:
    """Make `keys` one zone with target `dst`. Returns (zones, skipped_keys).

    Selecting exactly an existing zone edits its target and keeps its colour.
    """
    dst = (dst or '').strip()
    wanted, skipped = [], []
    for key in keys:
        key = str(key).strip().lower()
        if not allowed(key, reserved):
            skipped.append(key)
        elif key not in wanted:
            wanted.append(key)
    if not wanted or not dst:
        return [dict(z) for z in zones], skipped
    for zone in zones:
        if set(zone['keys']) == set(wanted):
            return [{**z, 'dst': dst} if z is zone else dict(z) for z in zones], skipped
    rest = remove_keys(zones, wanted)
    zone_id = max((z['id'] for z in zones), default=0) + 1
    rest.append({'id': zone_id, 'color': next_color(rest), 'keys': wanted, 'dst': dst, 'mode': 'hold'})
    return rest, skipped


# Default "big board" (frame layout, agreed 2026-11-26): the left few keys of rows 1-4
# are A, the right few are D, the middle of rows 1-2 is W, rows 3-4 is S. The bottom
# row (Ctrl / Win / Alt / Space ...), the navigation cluster and the numpad keep their
# original function.
DEFAULT_LAYOUT = (
    ('a', ['`', '1', '2', 'tab', 'q', 'w', 'caps lock', 'a', 's', 'shift', 'z']),
    ('w', ['3', '4', '5', '6', '7', '8', '9', 'e', 'r', 't', 'y', 'u', 'i', 'o']),
    ('s', ['d', 'f', 'g', 'h', 'j', 'k', 'l', 'x', 'c', 'v', 'b', 'n', 'm', ',']),
    ('d', ['0', '-', '=', 'backspace', 'p', '[', ']', '\\', ';', "'", 'enter',
           '.', '/', 'right shift']),
)


def default_zones() -> list:
    zones = []
    for dst, keys in DEFAULT_LAYOUT:
        zones, _ = assign(zones, keys, dst)
    return zones


def zones_to_remaps(zones, reserved=frozenset()) -> list:
    """Zones as plain hold remaps for core.keyboard_hook (one entry per key)."""
    remaps = []
    for zone in normalize_zones(zones):
        for key in zone['keys']:
            if allowed(key, reserved):
                remaps.append({'src': key, 'dst': zone['dst'], 'mode': 'hold', 'enabled': True})
    return remaps
