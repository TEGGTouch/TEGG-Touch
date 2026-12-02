"""
TEGG Touch - core/camera_profile.py
Global (not per-profile) data of Camera Assist: what belongs to the camera and to the
user's own hands, so it is set up once and used by every profile.

settings/camera_calibration.json  (camera settings + the user's own grip / open hand)::

    {"version": 1,
     "camera": {"device": "", "rotate": 0, "mirror": false},
     "split": "position" | "label",               # how the two hands are told apart
     "label_map": {"Left": "left", "Right": "right"},   # MediaPipe label -> our hand (label mode)
     "open_threshold": 75,                        # fallback "open hand" (0-100) before calibration
     "poses": {"left":  {"grip": [sample...], "open": [sample...], "use": "own" | "default"},
               "right": {...}},                   # the user's own grip / open hand (optional)
     "calibrated": "2026-11-28"}

settings/camera_gestures.json  (custom gestures, recorded per hand)::

    {"format": "tegg.camera-gestures", "version": 1,
     "hands": {"left":  {"gestures": [{"id", "name", "samples", "created", "updated"}],
                         "negatives": [sample...]},           # "random movement"
               "right": {...}}}

A sample is one frame's 21 landmarks normalised by the add-on (63 numbers, palm units),
the same representation conducTEGG uses. Profiles only store, per hand, which key a
gesture triggers (custom gestures as "custom:<id>") and which built-ins are disabled.
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid

log = logging.getLogger(__name__)

SLOTS = ('left', 'right')
LIBRARY_FORMAT = 'tegg.camera-gestures'
SAMPLE_LEN = 63
MAX_SAMPLES = 600


def _settings_dir() -> str:
    from core.constants import APP_DIR
    return os.path.join(APP_DIR, 'settings')


def calibration_path() -> str:
    return os.path.join(_settings_dir(), 'camera_calibration.json')


def library_path() -> str:
    return os.path.join(_settings_dir(), 'camera_gestures.json')


def _valid_sample(s) -> bool:
    return isinstance(s, (list, tuple)) and len(s) == SAMPLE_LEN and all(isinstance(v, (int, float)) for v in s)


def _samples(raw) -> list:
    if not isinstance(raw, list):
        return []
    return [list(map(float, s)) for s in raw if _valid_sample(s)][-MAX_SAMPLES:]


def _read(path):
    try:
        with open(path, encoding='utf-8') as source:
            return json.load(source)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        log.warning('摄像头辅助: 读取失败 %s', path, exc_info=True)
        return None


def _write(path, data):
    from core.config_manager import _atomic_write_json
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _atomic_write_json(path, data)


# ── calibration ──────────────────────────────────────────────────────────

def default_calibration() -> dict:
    return {'version': 1, 'camera': {'device': '', 'rotate': 0, 'mirror': False},
            'split': 'position', 'label_map': {}, 'open_threshold': 75,
            'poses': {s: {'grip': [], 'open': [], 'use': 'default'} for s in SLOTS}, 'calibrated': '',
            'fingers': {s: {'use': 'preset', 'model': None, 'report': {}, 'recorded': ''} for s in SLOTS},
            # move mode's own 「预设 | 自己录制」 (engine/move_learn.py): separate from the air mouse's poses
            'move': {s: {'use': 'default', 'model': None, 'report': {}, 'recorded': ''} for s in SLOTS}}


def normalize_calibration(raw) -> dict:
    cal = default_calibration()
    if not isinstance(raw, dict):
        return cal
    camera = raw.get('camera')
    if isinstance(camera, dict):
        device = camera.get('device')
        cal['camera']['device'] = device if isinstance(device, str) and len(device) <= 1024 else ''
        cal['camera']['rotate'] = camera.get('rotate') if camera.get('rotate') in (0, 90, 180, 270) else 0
        cal['camera']['mirror'] = bool(camera.get('mirror', False))
    if raw.get('split') in ('position', 'label'):
        cal['split'] = raw['split']
    label_map = raw.get('label_map')
    if isinstance(label_map, dict):
        cal['label_map'] = {k: v for k, v in label_map.items() if k in ('Left', 'Right') and v in SLOTS}
    try:
        cal['open_threshold'] = max(40, min(95, int(raw.get('open_threshold', 75))))
    except (TypeError, ValueError):
        pass
    poses = raw.get('poses')
    if isinstance(poses, dict):
        for slot in SLOTS:
            hand = poses.get(slot)
            if isinstance(hand, dict):
                cal['poses'][slot] = {'grip': _samples(hand.get('grip')), 'open': _samples(hand.get('open')),
                                      'use': 'own' if hand.get('use') == 'own' else 'default'}
    if isinstance(raw.get('calibrated'), str):
        cal['calibrated'] = raw['calibrated'][:32]
    fingers = raw.get('fingers')
    if isinstance(fingers, dict):
        from engine.finger_learn import model_ok
        for slot in SLOTS:
            hand = fingers.get(slot)
            if isinstance(hand, dict):
                model = hand.get('model') if model_ok(hand.get('model')) else None
                cal['fingers'][slot] = {'use': 'preset', 'model': model,       # 'use' follows poses[slot]['use']
                                        'report': hand.get('report') if isinstance(hand.get('report'), dict) else {},
                                        'recorded': str(hand.get('recorded') or '')[:32]}
    move = raw.get('move')
    if isinstance(move, dict):
        from engine.move_learn import model_ok as move_ok
        for slot in SLOTS:
            hand = move.get(slot)
            if isinstance(hand, dict):
                cal['move'][slot] = {'use': 'own' if hand.get('use') == 'own' else 'default',
                                     'model': hand.get('model') if move_ok(hand.get('model')) else None,
                                     'report': hand.get('report') if isinstance(hand.get('report'), dict) else {},
                                     'recorded': str(hand.get('recorded') or '')[:32]}
    return cal


def move_models(cal: dict) -> dict:
    """slot -> the user's own move poses model when 自己录制 is chosen and recorded, else None (the
    preset rules; also while the recording is not complete yet)."""
    out = {}
    for slot in SLOTS:
        hand = (cal.get('move') or {}).get(slot) or {}
        out[slot] = hand.get('model') if hand.get('use') == 'own' and hand.get('model') else None
    return out


def finger_models(cal: dict) -> dict:
    """slot -> finger actions source, following the air mouse page's 「预设 | 自己录制」 (poses use):
    the user's model (自己录制, recorded), False (自己录制, not recorded yet: off) or None (预设)."""
    out = {}
    for slot in SLOTS:
        model = ((cal.get('fingers') or {}).get(slot) or {}).get('model')
        own = ((cal.get('poses') or {}).get(slot) or {}).get('use') == 'own'
        out[slot] = (model or False) if own else None
    return out


def load_calibration() -> dict:
    return normalize_calibration(_read(calibration_path()))


def save_calibration(cal: dict):
    _write(calibration_path(), normalize_calibration(cal))


def is_calibrated(cal: dict) -> bool:
    return bool(cal.get('calibrated'))


def hand_ready(cal: dict, slot: str) -> bool:
    """The user's own grip and open hand are recorded for this hand."""
    pose = cal['poses'][slot]
    return bool(pose['grip']) and bool(pose['open'])


def uses_own_pose(cal: dict, slot: str) -> bool:
    """Own recordings are active (recorded and chosen); otherwise the default rule."""
    return hand_ready(cal, slot) and cal['poses'][slot]['use'] == 'own'


def enabled_slots(settings) -> tuple:
    hands = (settings or {}).get('hands') or {}
    return tuple(s for s in SLOTS if (hands.get(s) or {}).get('enabled', True))


# ── gesture library ─────────────────────────────────────────────────────

def default_library() -> dict:
    return {'format': LIBRARY_FORMAT, 'version': 1,
            'hands': {s: {'gestures': [], 'negatives': []} for s in SLOTS}}


def normalize_library(raw) -> dict:
    lib = default_library()
    if not isinstance(raw, dict) or raw.get('format') != LIBRARY_FORMAT:
        return lib
    hands = raw.get('hands')
    if not isinstance(hands, dict):
        return lib
    for slot in SLOTS:
        hand = hands.get(slot)
        if not isinstance(hand, dict):
            continue
        gestures = []
        seen = set()
        for g in hand.get('gestures') or []:
            if not isinstance(g, dict):
                continue
            gid, name = g.get('id'), g.get('name')
            if not isinstance(gid, str) or not gid or gid in seen or not isinstance(name, str) or not name.strip():
                continue
            seen.add(gid)
            gestures.append({'id': gid[:64], 'name': name.strip()[:40], 'samples': _samples(g.get('samples')),
                             'created': str(g.get('created') or '')[:32], 'updated': str(g.get('updated') or '')[:32]})
        lib['hands'][slot] = {'gestures': gestures, 'negatives': _samples(hand.get('negatives'))}
    return lib


def load_library() -> dict:
    return normalize_library(_read(library_path()))


def save_library(lib: dict):
    _write(library_path(), normalize_library(lib))


def new_gesture(name: str) -> dict:
    now = time.strftime('%Y-%m-%d %H:%M')
    return {'id': uuid.uuid4().hex[:12], 'name': name.strip()[:40] or '?', 'samples': [],
            'created': now, 'updated': now}


def find_gesture(lib: dict, slot: str, gid: str):
    for g in lib['hands'][slot]['gestures']:
        if g['id'] == gid:
            return g
    return None


def worker_split(cal: dict, settings=None) -> str:
    """How the worker assigns hands: one enabled hand -> every hand seen is that hand."""
    used = enabled_slots(settings)
    return 'single:' + used[0] if len(used) == 1 else cal['split']


def worker_options(lib: dict, cal: dict, slot: str, disabled=()) -> dict:
    """Options for the add-on worker's set_hand_options(). `disabled` holds built-in names
    and 'custom:<id>' entries of the current profile."""
    hand = lib['hands'][slot]
    pose = cal['poses'][slot]
    off = set(disabled)
    return {'disabled': [d for d in off if not d.startswith('custom:')],
            'gestures': [(g['id'], g['samples']) for g in hand['gestures']
                         if g['samples'] and 'custom:' + g['id'] not in off],
            'negatives': hand['negatives'],
            'grip': pose['grip'] if uses_own_pose(cal, slot) else [],
            'open_': pose['open'] if uses_own_pose(cal, slot) else []}
