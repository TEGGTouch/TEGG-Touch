"""Cut the preset hand illustrations out of recordings (settings/camera_motion/, landmarks only).

    python scripts/make_hand_presets.py <first recording.json> <scroll recording.json> [<gestures recording.json>]

Writes assets/hand3d/preset_hands.json: two still poses (grip, open) and four short clips at 15 fps
(left = index tap, right = middle tap, scroll = two-finger shape moved forward / back with the
hand's travel, open = opening and gripping again). Samples are rounded to 3 decimals.
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def frames(path):
    return {t['key']: t['frames'] for t in json.load(open(path, encoding='utf-8'))['takes']}


def at(fr, ms):
    t0 = fr[0]['t']
    return min(fr, key=lambda f: abs(f['t'] - t0 - ms))


def clip(fr, start, end, move=False, step=2):
    t0 = fr[0]['t']
    seq = [f for f in fr if start <= f['t'] - t0 <= end][::step]
    out = []
    if move:
        px = sum(f['palm'][0] for f in seq) / len(seq)
        py = sum(f['palm'][1] for f in seq) / len(seq)
    for f in seq:
        item = {'s': [round(v, 3) for v in f['sample']]}
        if move:
            item['dx'] = round((f['palm'][0] - px) * (f['w'] / f['h']) / f['size'], 3)
            item['dy'] = round((f['palm'][1] - py) / f['size'], 3)
        out.append(item)
    return out


def main():
    a, b = frames(sys.argv[1]), frames(sys.argv[2])
    data = {'source': 'developer recordings 2026-11-29 (overhead camera, right hand)',
            'poses': {'grip': [round(v, 3) for v in a['rest'][100]['sample']],
                      'open': [round(v, 3) for v in at(a['open_close'], 4300)['sample']]},
            'clips': {'left': clip(a['index_tap'], 900, 2200), 'right': clip(a['middle_tap'], 800, 2200),
                      'scroll': clip(b['scroll_lift'], 400, 4300, move=True), 'open': clip(a['open_close'], 3000, 5900)}}
    if len(sys.argv) > 3:                      # built-in gestures: the most typical frame of each held pose
        sys.path.insert(0, ROOT)
        from views.hand3d import medoid
        g = frames(sys.argv[3])
        data['gestures'] = {k[2:]: [round(v, 3) for v in medoid([f['sample'] for f in fr[15:]] or [f['sample'] for f in fr])]
                            for k, fr in g.items() if k.startswith('g_') and fr}
    path = os.path.join(ROOT, 'assets', 'hand3d', 'preset_hands.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, separators=(',', ':'))
    print(path, os.path.getsize(path), 'bytes', {k: len(v) for k, v in data['clips'].items()})


if __name__ == '__main__':
    main()
