"""Record hand landmarks for the air mouse finger actions (食指 / 中指点击, 两指滚动).

    python scripts/record_finger_motion.py [--hand right] [--seconds 8] [--takes scroll_lift,open_close]
    python scripts/record_finger_motion.py --takes gestures      # the 7 built-in gestures, 3 s each
    python scripts/record_finger_motion.py --takes move          # 移动模式: lifting off the mouse, ready posture

Opens the camera exactly like 摄像头设置 (same device, rotation, mirror, own grip / open hand),
then walks through a list of takes with a countdown and a beep once a second to keep a rhythm.
Every recognised frame of the chosen hand is saved — landmarks, normalised sample, palm, openness,
speed, fps — plus the beep times, to settings/camera_motion/<time>.json (settings/ is not in git).
No picture is saved. The data is used to tune the 预设 for finger actions and to replay tests.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

TAKES = [
    ('rest', '握姿放在桌上，手不动', 'Grip resting on the desk, hand still'),
    ('move', '握着在桌上正常移动手（不点击）', 'Move the gripping hand around normally (no clicks)'),
    ('index_tap', '食指点桌面：跟着提示音，每响一下点一下', 'Tap the desk with the index finger, once per beep'),
    ('middle_tap', '中指点桌面：跟着提示音，每响一下点一下', 'Tap the desk with the middle finger, once per beep'),
    ('index_tap_moving', '一边慢慢移动手，一边用食指点（跟着提示音）', 'Move slowly while tapping the index finger'),
    ('index_hold_drag', '食指按住不抬，同时移动手；响三下后抬起，再按住', 'Hold the index finger down while moving; lift every 3 beeps'),
    ('scroll', '食指中指并拢伸出，往前滑再往后滑，来回几次', 'Index and middle finger together, slide forward and back'),
    ('open_close', '张开手、再握上，来回几次', 'Open the hand and grip again, a few times'),
    ('scroll_lift', '食指和中指一起抬起悬空，往前移动手、再往后移动，来回几次；中间放下两指歇一下',
     'Lift index and middle together, move the hand forward and back a few times; put them down in between'),
    ('scroll_lift_slow', '同上，但慢一点、移动距离小一点（像滚一两格）', 'Same, slower and shorter (a notch or two)'),
    # 移动模式 (--takes move): the hand coming off the mouse into a ready-to-grab posture
    ('m_on_mouse', '手放在鼠标上握着，不动鼠标', 'Hand on the mouse, not moving it'),
    ('m_lift_ready', '把手从鼠标上抬起来，保持你平时「随时去拿鼠标」的姿势，停一下', 'Lift the hand off the mouse into your ready posture, hold'),
    ('m_lift_dirs', '保持这个姿势，往前、后、左、右慢慢移动手，每个方向停一下', 'Keep it, move forward / back / left / right slowly, pause in each'),
    ('m_tilt', '保持姿势，手往左、往右倾斜几下', 'Keep it, tilt the hand left and right a few times'),
    ('m_reset', '明显张开手（重置），再回到准备姿势，来回几次', 'Open the hand clearly (reset), back to the ready posture, a few times'),
    # built-in gestures, for the 3D illustrations (scripts/make_hand_presets.py): --takes gestures
    ('g_Closed_Fist', '握拳，保持不动', 'Fist, hold still'),
    ('g_Open_Palm', '张开手掌，保持不动', 'Open palm, hold still'),
    ('g_Pointing_Up', '竖起食指（其余握拳），保持不动', 'Index finger up, hold still'),
    ('g_Thumb_Up', '竖大拇指，保持不动', 'Thumb up, hold still'),
    ('g_Thumb_Down', '大拇指朝下，保持不动', 'Thumb down, hold still'),
    ('g_Victory', '比 V（剪刀手），保持不动', 'Victory (V sign), hold still'),
    ('g_ILoveYou', '我爱你手势（拇指、食指、小指伸出），保持不动', 'I love you sign, hold still'),
]

BEEP_TAKES = {'index_tap', 'middle_tap', 'index_tap_moving', 'index_hold_drag'}   # keep a rhythm with a beep


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--hand', default='right', choices=('left', 'right'))
    parser.add_argument('--seconds', type=float, default=8.0)
    parser.add_argument('--takes', default='', help='comma-separated take keys (default: all)')
    args = parser.parse_args()
    global TAKES
    if args.takes == 'move':
        TAKES = [t for t in TAKES if t[0].startswith('m_')]
    elif args.takes == 'gestures':
        TAKES = [t for t in TAKES if t[0].startswith('g_')]
        args.seconds = min(args.seconds, 3.0)
    elif args.takes:
        wanted = [k.strip() for k in args.takes.split(',') if k.strip()]
        TAKES = [t for t in TAKES if t[0] in wanted]

    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
    from PyQt6.QtCore import Qt, QTimer
    from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget

    app = QApplication(sys.argv)
    from core import addons, camera_profile, camera_source
    from core import config_manager as cfg
    from engine.camera_mapper import normalize_config
    from views.camera_assist_dialog import ADDON_ID, _CameraPreview

    cal = camera_profile.load_calibration()
    lib = camera_profile.load_library()
    profile_cfg = normalize_config(cfg.load_profile(cfg.get_active_profile_name()).get('camera_assist'))
    addon = addons.load(ADDON_ID)
    worker = addon.create_worker(addons.model_path(ADDON_ID))
    threshold = cal['open_threshold'] / 100.0
    worker.configure(split=camera_profile.worker_split(cal, profile_cfg), label_map=cal['label_map'] or None,
                     open_on=threshold, open_off=max(0.2, threshold - 0.15))
    for slot in ('left', 'right'):
        worker.set_hand_options(slot, **camera_profile.worker_options(lib, cal, slot, profile_cfg['hands'][slot]['disabled']))

    win = QWidget()
    win.setWindowTitle('蛋挞 · 录制手指动作')
    win.setStyleSheet('background: #202020; color: white;')
    lay = QVBoxLayout(win)
    preview = _CameraPreview()
    preview.setFixedWidth(640)
    lay.addWidget(preview)
    prompt = QLabel('')
    prompt.setWordWrap(True)
    prompt.setStyleSheet('font-size: 20px; padding: 8px;')
    lay.addWidget(prompt)
    info = QLabel('')
    info.setStyleSheet('font-size: 13px; color: #AAA; padding: 0 8px;')
    lay.addWidget(info)
    start = QPushButton('开始录制（共 %d 项，每项 %.0f 秒）' % (len(TAKES), args.seconds))
    start.setStyleSheet('background: #F59E0B; color: black; font-size: 16px; padding: 10px; border-radius: 6px;')
    lay.addWidget(start)

    camera = camera_source.CameraSource(win)
    camera.set_consumer(worker)
    camera.frame_ready.connect(preview.set_frame)
    cam = cal['camera']
    camera.start(cam['device'], cam['rotate'], cam['mirror'])

    state = {'take': -1, 'phase': 'idle', 'until': 0.0, 'frames': [], 'beeps': [], 'last_seq': None,
             'takes': [], 'next_beep': 0.0}

    def beep():
        try:
            import winsound
            threading.Thread(target=winsound.Beep, args=(880, 80), daemon=True).start()
        except Exception:
            pass

    def next_take():
        if state['take'] >= 0:
            key, zh, _en = TAKES[state['take']]
            state['takes'].append({'key': key, 'prompt': zh, 'frames': state['frames'], 'beeps': state['beeps'],
                                   'misses': state.pop('misses', [])})
        state['take'] += 1
        state['frames'], state['beeps'] = [], []
        if state['take'] >= len(TAKES):
            finish()
            return
        state['phase'], state['until'] = 'countdown', time.monotonic() + 3.0

    def finish():
        state['phase'] = 'done'
        folder = os.path.join(ROOT, 'settings', 'camera_motion')
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, time.strftime('%Y%m%d-%H%M%S') + f'-{args.hand}.json')
        meta = {'hand': args.hand, 'seconds': args.seconds, 'camera': cam, 'own_pose': cal['poses'][args.hand]['use'],
                'recorded': time.strftime('%Y-%m-%d %H:%M:%S')}
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'meta': meta, 'takes': state['takes']}, f, ensure_ascii=False)
        prompt.setText('录完了，谢谢！文件：' + path)
        start.setText('关闭')
        start.setEnabled(True)
        start.clicked.disconnect()
        start.clicked.connect(win.close)

    def tick():
        snapshot = worker.latest()
        hand = snapshot.hands.get(args.hand) if snapshot and snapshot.hands else None
        preview.set_state(snapshot, {}, {args.hand: 'air_mouse'}, {})
        live = bool(snapshot and snapshot.fps > 0)
        if live:
            info.setText(f'{snapshot.fps:.0f} fps · ' + ('看到手了' if hand and hand.present else '没看到手')
                         + (f' · 张开 {hand.openness:.2f}' if hand and hand.present else ''))
        else:
            info.setText('摄像头没有画面：可能正被蛋挞（运行中的摄像头辅助）或别的程序占用，先关掉它')
        if state['phase'] == 'idle':
            start.setEnabled(live)                       # never record without frames
        now = time.monotonic()
        if state['phase'] == 'countdown':
            key, zh, _en = TAKES[state['take']]
            left = state['until'] - now
            prompt.setText(f'第 {state["take"] + 1}/{len(TAKES)} 项：{zh}\n{left:.0f} 秒后开始…')
            if left <= 0:
                state['phase'], state['until'], state['next_beep'] = 'recording', now + args.seconds, now + 0.5
        elif state['phase'] == 'recording':
            key, zh, _en = TAKES[state['take']]
            left = state['until'] - now
            prompt.setText(f'第 {state["take"] + 1}/{len(TAKES)} 项：{zh}\n● 正在录 {left:.0f} 秒')
            if key in BEEP_TAKES and now >= state['next_beep']:
                beep()
                state['beeps'].append(time.time() * 1000)
                state['next_beep'] += 1.0
            other = snapshot.hands.get('left' if args.hand == 'right' else 'right') if snapshot and snapshot.hands else None
            if snapshot and snapshot.seq != state['last_seq'] and not (hand and hand.present):
                state['last_seq'] = snapshot.seq            # this hand not seen: keep a note (lost / swapped hands)
                state.setdefault('misses', []).append({'t': snapshot.t_ms, 'other_present': bool(other and other.present)})
            if snapshot and snapshot.seq != state['last_seq'] and hand and hand.present:
                state['last_seq'] = snapshot.seq
                state['frames'].append({
                    't': hand.t_ms, 'wall': time.time() * 1000, 'fps': round(snapshot.fps, 1),
                    'w': snapshot.width, 'h': snapshot.height,
                    'lm': [[round(p[0], 4), round(p[1], 4)] for p in hand.landmarks],
                    'sample': list(hand.sample), 'palm': list(hand.palm), 'size': round(hand.palm_size, 4),
                    'open': hand.open, 'openness': round(hand.openness, 3), 'speed': round(hand.speed, 3),
                    'still': hand.still, 'label': hand.label, 'label_score': round(hand.label_score, 2),
                    'own_pose': hand.own_pose, 'other_present': bool(other and other.present),
                    'shape': hand.shape})
            if snapshot and snapshot.fps <= 0 and now - state['until'] + args.seconds > 2.0:
                state['phase'] = 'idle'                   # the camera stopped: don't save an empty take
                state['take'] = -1
                state['takes'] = []
                prompt.setText('摄像头没有画面了，录制已停止。关掉占用摄像头的程序后重新点开始。')
                return
            if left <= 0:
                next_take()

    def begin():
        start.setEnabled(False)
        next_take()

    start.clicked.connect(begin)
    start.setEnabled(False)
    timer = QTimer(win)
    timer.timeout.connect(tick)
    timer.start(15)
    prompt.setText('把手放到摄像头下面，像握鼠标一样。看到「看到手了」再点开始。\n每项开始前有 3 秒倒数；点击类的会每秒响一声，跟着节奏点。')
    win.show()
    code = app.exec()
    camera.stop()
    worker.close()
    return code


if __name__ == '__main__':
    sys.exit(main())
