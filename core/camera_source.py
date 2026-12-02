"""
TEGG Touch - core/camera_source.py
Camera capture for 摄像头辅助 (Qt Multimedia, Windows Media Foundation backend).

Frames arrive on the GUI thread, are scaled to at most 640 px wide, rotated /
mirrored as set by the user (an overhead camera can be mounted any way round) and
converted to tightly packed RGB. They go to a consumer (the add-on's HandWorker:
``submit(rgb, width, height, bytes_per_line, t_ms)``); while the consumer is still
busy with the previous frame the new one is skipped before any conversion work.
``frame_ready`` carries the same transformed picture for previews.

Only the Windows backend is used (QT_MEDIA_BACKEND=windows): it ships as one small
plugin, so the installer does not need Qt's FFmpeg libraries (~18 MB).
"""

from __future__ import annotations

import logging
import os
import time

os.environ.setdefault('QT_MEDIA_BACKEND', 'windows')

from PyQt6.QtCore import QObject, Qt, pyqtSignal  # noqa: E402
from PyQt6.QtGui import QImage, QTransform  # noqa: E402

log = logging.getLogger(__name__)

MAX_WIDTH = 640
ROTATIONS = (0, 90, 180, 270)


def _multimedia():
    from PyQt6 import QtMultimedia
    return QtMultimedia


def list_cameras() -> list[tuple[str, str]]:
    """[(device id as hex, description)] of the cameras Windows reports."""
    try:
        mm = _multimedia()
        return [(bytes(d.id()).hex(), d.description()) for d in mm.QMediaDevices.videoInputs()]
    except Exception:
        log.exception('列出摄像头失败')
        return []


def _pick_device(device_id: str):
    mm = _multimedia()
    devices = mm.QMediaDevices.videoInputs()
    for device in devices:
        if device_id and bytes(device.id()).hex() == device_id:
            return device
    default = mm.QMediaDevices.defaultVideoInput()
    if not default.isNull():
        return default
    return devices[0] if devices else None


def _pick_format(device):
    """Closest to 640x480, at least 25 fps when possible."""
    best, best_key = None, None
    for fmt in device.videoFormats():
        size = fmt.resolution()
        fps = fmt.maxFrameRate()
        key = (fps < 25, abs(size.height() - 480), -fps, size.width())
        if best_key is None or key < best_key:
            best, best_key = fmt, key
    return best


def transform_image(image: QImage, rotate: int, mirror: bool) -> QImage:
    if image.width() > MAX_WIDTH:
        image = image.scaledToWidth(MAX_WIDTH, Qt.TransformationMode.FastTransformation)
    if rotate in (90, 180, 270):
        image = image.transformed(QTransform().rotate(rotate))
    if mirror:
        image = image.flipped(Qt.Orientation.Horizontal)
    return image.convertedTo(QImage.Format.Format_RGB888)


def image_bytes(image: QImage) -> bytes:
    ptr = image.constBits()
    ptr.setsize(image.sizeInBytes())
    return bytes(ptr)


class CameraSource(QObject):
    frame_ready = pyqtSignal(QImage)     # transformed RGB picture (previews)
    error = pyqtSignal(str)
    active_changed = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._session = None
        self._camera = None
        self._sink = None
        self._consumer = None
        self.rotate = 0
        self.mirror = False
        self.preview = True
        self.description = ''
        self.frames = 0

    @property
    def active(self) -> bool:
        return self._camera is not None and self._camera.isActive()

    def set_consumer(self, consumer):
        self._consumer = consumer

    def set_transform(self, rotate: int, mirror: bool):
        self.rotate = rotate if rotate in ROTATIONS else 0
        self.mirror = bool(mirror)

    def start(self, device_id: str = '', rotate: int = 0, mirror: bool = False) -> bool:
        self.stop()
        self.set_transform(rotate, mirror)
        try:
            mm = _multimedia()
            device = _pick_device(device_id)
            if device is None:
                self.error.emit('no-camera')
                return False
            camera = mm.QCamera(device)
            fmt = _pick_format(device)
            if fmt is not None:
                camera.setCameraFormat(fmt)
            session = mm.QMediaCaptureSession()
            sink = mm.QVideoSink()
            session.setCamera(camera)
            session.setVideoSink(sink)
            sink.videoFrameChanged.connect(self._on_frame)
            camera.errorOccurred.connect(self._on_error)
            camera.activeChanged.connect(self.active_changed.emit)
            self._camera, self._session, self._sink = camera, session, sink
            self.description = device.description()
            self.frames = 0
            camera.start()
            log.info('摄像头已打开: %s (%s)', self.description,
                     f'{fmt.resolution().width()}x{fmt.resolution().height()}@{fmt.maxFrameRate():.0f}'
                     if fmt is not None else 'default format')
            return True
        except Exception as e:
            log.exception('打开摄像头失败')
            self.stop()
            self.error.emit(str(e) or type(e).__name__)
            return False

    def stop(self):
        camera, self._camera = self._camera, None
        if self._sink is not None:
            try:
                self._sink.videoFrameChanged.disconnect(self._on_frame)
            except (TypeError, RuntimeError):
                pass
        if camera is not None:
            try:
                camera.stop()
            except RuntimeError:
                pass
            camera.deleteLater()
        self._session = None
        self._sink = None

    def _on_error(self, _code, message):
        log.warning('摄像头错误: %s', message)
        self.error.emit(message or 'camera error')

    def _on_frame(self, frame):
        if self._camera is None or not frame.isValid():
            return
        consumer = self._consumer
        wants_preview = self.preview and self.receivers(self.frame_ready) > 0
        if not wants_preview and (consumer is None or getattr(consumer, 'busy', False)):
            return
        t_ms = time.monotonic() * 1000.0
        image = frame.toImage()
        if image.isNull():
            return
        image = transform_image(image, self.rotate, self.mirror)
        self.frames += 1
        if consumer is not None and not getattr(consumer, 'busy', False):
            try:
                consumer.submit(image_bytes(image), image.width(), image.height(),
                                image.bytesPerLine(), t_ms)
            except Exception:
                log.exception('摄像头画面交给识别失败')
        if wants_preview:
            self.frame_ready.emit(image)
