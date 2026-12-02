"""
TEGG Touch - engine/camera_prewarm.py
Get Camera Assist ready before the settings window opens, so it shows complete at once:
- the hand recognizer (MediaPipe model, ~4 s to load) — shared per process
  (video_assist.recognizer.shared), so the window's worker and run mode reuse it;
- the 3D hand icons and preset clips, rendered into the disk cache (views/hand3d.py) — only the
  first time, afterwards they are loaded from disk.
Started when the toolbar's 摄像头辅助 tab is picked (the user is about to open the window), or a little
after start-up when that tab was the last one used. Runs once per process, in a background thread
(the model loads in native code; icons render after it, so the two do not compete).
"""

from __future__ import annotations

import logging
import threading

log = logging.getLogger(__name__)
_started = False
_lock = threading.Lock()


def prewarm():
    global _started
    with _lock:
        if _started:
            return
        _started = True

    def work():
        try:
            from core import addons
            if addons.status('video-assist') != 'ready':
                return
            addons.load('video-assist')
            from video_assist import recognizer as rec
            rec.shared(addons.model_path('video-assist'))
            log.info('摄像头辅助: 识别模型已预先加载')
        except Exception:
            log.info('摄像头辅助: 预加载识别模型失败', exc_info=True)
        try:
            from views import hand3d
            hand3d.prewarm_standard()
        except Exception:
            log.info('摄像头辅助: 预先画手势图标失败', exc_info=True)
    threading.Thread(target=work, name='tegg-camera-prewarm', daemon=True).start()
