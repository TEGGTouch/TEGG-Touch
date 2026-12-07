"""
TEGG Touch (PyQt6) - voice_engine.py
语音识别引擎 — 使用 Vosk + grammar 约束 + partial 提前触发实现离线语音指令检测
(单字等很短的指令不提前触发, grammar 里带一组语气垃圾词, 见 match_command / build_grammar)。

架构:
  VoiceEngine(QObject)  — 主线程 API，管理线程生命周期
  _VoiceThread(QThread)  — 子类化 QThread，直接在 run() 中执行阻塞的音频采集 + 识别

为什么用 QThread 子类而不是 moveToThread + started 信号:
  - 避免 started → blocking_run → exec() 的竞态问题
  - run() 返回即线程结束，不需要 quit() 调用 exec() 退出
  - 更简单的生命周期管理
"""

import ctypes
import json
import os
import sys
import logging
import queue
import threading
import time as _time

from PyQt6.QtCore import QObject, QThread, pyqtSignal

from core.constants import VOICE_MODELS_DIR, VOICE_SAMPLE_RATE, VOICE_CHUNK_SIZE, VOICE_MODEL_MAP

logger = logging.getLogger(__name__)

# ── 防误触 (2026-12-03, 用户反馈「轻叹一声也会触发」, 指令是单字「图」) ──
# grammar 模式只能在指令词里挑最像的: 语气声 / 叹气会被硬套成最短的指令。
# 1) 垃圾词: 把常见语气词也放进 grammar, 识别成它们就丢掉 (叹气落到「唉」而不是指令上);
#    小模型词表里没有的词 (啊啊 / 嘶 / uh-huh) 不放, 否则 Vosk 只是告警跳过。
# 2) 单字 / 很短的指令不提前触发: partial 里一出现「图」就触发, 实测「兔子」「图片」「土」都会误触;
#    改为等说完的完整结果, 整句必须正好是这条指令 (「图片」→「图 [unk]」不算), 再看置信度。
FILLER_WORDS = {
    'zh-CN': ['啊', '嗯', '唉', '哦', '呃', '哎', '哈', '嘿', '喂', '哼', '呀', '诶', '哇', '嘛',
              '呢', '吧', '嗯嗯', '哈哈', '呵呵', '咦', '噢'],
    'en': ['uh', 'um', 'ah', 'oh', 'hmm', 'huh', 'er', 'eh', 'mm', 'ha', 'ugh', 'hm'],
}
SHORT_PHRASE_MIN_CONF = 0.6


def is_short_phrase(phrase: str) -> bool:
    """单个汉字, 或不超过 3 个字母的单个英文词: 太短, 容易被别的声音冒充。"""
    text = (phrase or '').strip()
    if not text or ' ' in text:
        return False
    if any('一' <= ch <= '鿿' for ch in text):
        return len(text) == 1
    return len(text) <= 3


def build_grammar(phrases: list, language: str) -> list:
    """指令词 + 垃圾词 (与指令重名的不加) + [unk]。"""
    own = {p.strip().lower() for p in phrases}
    fillers = [w for w in FILLER_WORDS.get(language, []) if w.lower() not in own]
    return list(phrases) + fillers + ["[unk]"]


def match_command(text: str, cmd_map: dict, final: bool, word_confs=None):
    """识别文本 → 命中的指令 label, 否则 None。短指令只认完整结果且置信度够。"""
    text = (text or '').strip()
    if not text:
        return None
    label = text.lower().replace(' ', '_')
    if label not in cmd_map:
        return None
    if is_short_phrase(cmd_map[label][0]):
        if not final:
            return None
        if word_confs and min(word_confs) < SHORT_PHRASE_MIN_CONF:
            return None
    return label

# 同进程内已为某父目录建立的虚拟盘符映射: parent_dir -> drive (如 "D:\\自己...": "Z:")
# 复用它 → 每次启动语音不再吃掉一个新盘符。盘符池仅 Z→Q 共 10 个,
# 若不复用, 反复"停止→改指令→运行"十来次就会耗尽 → 模型加载失败 → 语音整体失灵。
_dos_device_cache: dict = {}


def _safe_model_path(path: str) -> str:
    """确保模型路径对 vosk C 库可用 — 解决中文/非 ASCII 路径问题。

    vosk (Kaldi C++) 用 fopen() 读模型，Windows fopen() 按 ANSI(GBK) 解读 char*，
    而 vosk 传的是 UTF-8。路径含中文 → 乱码 → "Failed to create a model"。

    策略:
      1. 纯 ASCII 路径 → 直接用
      2. GetShortPathNameW 转 8.3 短路径 → 结果全 ASCII 就用
      3. DefineDosDeviceW 创建虚拟盘符 (= subst) → 纯 ASCII
    """
    if sys.platform != 'win32':
        return path
    try:
        path.encode('ascii')
        return path
    except UnicodeEncodeError:
        pass

    # 策略 2: 8.3 短路径
    try:
        buf = ctypes.create_unicode_buffer(512)
        n = ctypes.windll.kernel32.GetShortPathNameW(path, buf, 512)
        if n > 0 and buf.value:
            buf.value.encode('ascii')  # 检查是否全 ASCII
            logger.info(f"Using 8.3 short path for model: {buf.value}")
            return buf.value
    except (UnicodeEncodeError, Exception):
        pass

    # 策略 3: 虚拟盘符 (subst)
    parent = os.path.dirname(path)
    basename = os.path.basename(path)

    # 复用同进程内已为该目录建立的映射, 防止盘符泄漏 (语音失灵主因)
    cached = _dos_device_cache.get(parent)
    if cached and os.path.exists(f"{cached}\\"):
        return f"{cached}\\{basename}"

    for letter in 'ZYXWVUTSRQ':
        drive = f"{letter}:"
        if os.path.exists(f"{drive}\\"):
            continue
        try:
            ret = ctypes.windll.kernel32.DefineDosDeviceW(0, drive, parent)
            if ret:
                _dos_device_cache[parent] = drive
                result = f"{drive}\\{basename}"
                logger.info(f"Virtual drive {drive} -> {parent}")
                # 注册清理（进程退出时移除映射）
                import atexit
                atexit.register(
                    ctypes.windll.kernel32.DefineDosDeviceW,
                    0x00000002, drive, parent)
                return result
        except Exception:
            continue

    logger.warning(f"Cannot make safe path for: {path}")
    return path

# 延迟导入
_vosk = None
_sd = None


def _ensure_imports():
    """延迟导入 vosk 和 sounddevice，缺失时返回错误列表。

    使用 except Exception 而非 ImportError，因为打包环境下
    vosk DLL 缺失会抛 OSError 而非 ImportError。
    """
    global _vosk, _sd
    errors = []
    if _vosk is None:
        try:
            import vosk
            _vosk = vosk
            _vosk.SetLogLevel(-1)
        except Exception as e:
            logger.warning(f"Failed to import vosk: {e}")
            errors.append("vosk")
    if _sd is None:
        try:
            import sounddevice
            _sd = sounddevice
        except Exception as e:
            logger.warning(f"Failed to import sounddevice: {e}")
            errors.append("sounddevice")
    return errors


def resolve_mic_device(mic_name: str):
    """将麦克风设备名称解析为 sounddevice 设备索引。

    Args:
        mic_name: 设备显示名（从 config 加载）

    Returns:
        int | None: 匹配到的设备索引，未找到返回 None
    """
    if not mic_name:
        return None
    try:
        errs = _ensure_imports()
        if errs:
            return None
        devs = _sd.query_devices()
        # 精确匹配（strip 后）
        for i, d in enumerate(devs):
            if d.get('max_input_channels', 0) > 0:
                if d.get('name', '').strip() == mic_name:
                    return i
        # 子串匹配（回退）
        for i, d in enumerate(devs):
            if d.get('max_input_channels', 0) > 0:
                if mic_name in d.get('name', ''):
                    return i
    except Exception as e:
        logger.warning(f"resolve_mic_device failed: {e}")
    return None


class _VoiceThread(QThread):
    """音频采集 + Vosk 识别线程 — 直接子类化 QThread"""

    command_recognized = pyqtSignal(str, str, str, int)  # phrase, keys, action, latency_ms
    status_changed = pyqtSignal(str)
    error_occurred = pyqtSignal(str)
    audio_data_ready = pyqtSignal(bytes)  # PCM 数据（声波可视化）

    def __init__(self, commands: list, language: str, mic_device_index=None, chunk_size=None, parent=None):
        super().__init__(parent)
        self._commands = commands
        self._language = language
        self._mic_device_index = mic_device_index  # int or None
        # None / 非法值 → 回退引擎默认; 仅接受合理范围内的值
        self._chunk_size = chunk_size if isinstance(chunk_size, int) and chunk_size > 0 else VOICE_CHUNK_SIZE
        self._running = False
        self._audio_queue = queue.Queue()
        self._emit_audio = True  # 控制音频信号发射，stop 时置 False

    def request_stop(self):
        """请求停止（线程安全）"""
        self._emit_audio = False
        self._running = False

    def run(self):
        """Vosk 语音识别: grammar 约束 + partial 提前触发"""
        missing = _ensure_imports()
        if missing:
            self.error_occurred.emit(
                f"voice.error_dep_missing:{','.join(missing)}")
            return

        # 构建指令查找表
        cmd_map = {}
        raw_phrases = []
        for cmd in self._commands:
            phrase = cmd.get('phrase', '').strip()
            if phrase:
                label = phrase.lower().replace(' ', '_')
                cmd_map[label] = (
                    phrase,
                    cmd.get('keys', ''),
                    cmd.get('action', 'click'),
                )
                raw_phrases.append(phrase)

        if not cmd_map:
            self.error_occurred.emit("voice.error_no_commands")
            return

        # 加载 Vosk 模型
        model_name = VOICE_MODEL_MAP.get(self._language)
        if not model_name:
            self.error_occurred.emit(f"voice.error_unknown_language:{self._language}")
            return

        model_path = os.path.join(VOICE_MODELS_DIR, model_name)
        if not os.path.isdir(model_path):
            self.error_occurred.emit(f"voice.error_model_missing:{model_name}")
            return

        # 检查是否已在加载前被要求停止
        if not self._emit_audio:
            return

        try:
            self.status_changed.emit("voice.status_loading")
            # 中文路径处理: vosk C 库无法打开含非 ASCII 字符的路径
            model_path = _safe_model_path(model_path)
            model = _vosk.Model(model_path)
        except Exception as e:
            self.error_occurred.emit(f"voice.error_model_load:{e}")
            return

        # 再次检查（模型加载可能耗时数秒）
        if not self._emit_audio:
            return

        # grammar 约束: 只识别配置的指令词 (+ 语气垃圾词, 识别成它们就丢掉)
        grammar_list = build_grammar(raw_phrases, self._language)
        grammar_json = json.dumps(grammar_list, ensure_ascii=False)
        rec = _vosk.KaldiRecognizer(model, VOICE_SAMPLE_RATE, grammar_json)
        rec.SetWords(True)

        # 打开麦克风流
        stream = None
        try:
            sd_kwargs = dict(
                samplerate=VOICE_SAMPLE_RATE,
                blocksize=self._chunk_size,
                dtype='int16',
                channels=1,
                callback=self._audio_callback,
            )
            if self._mic_device_index is not None:
                sd_kwargs['device'] = self._mic_device_index
            stream = _sd.RawInputStream(**sd_kwargs)
            stream.start()
        except Exception as e:
            self.error_occurred.emit(f"voice.error_no_mic:{e}")
            return

        self._running = True
        self.status_changed.emit("voice.status_listening")

        try:
            while self._running:
                try:
                    chunk_ts, data = self._audio_queue.get(timeout=0.2)
                except queue.Empty:
                    continue

                if not self._running:
                    break

                if rec.AcceptWaveform(data):
                    # Final result
                    result = json.loads(rec.Result())
                    text = result.get('text', '').strip()
                    confs = [w.get('conf', 1.0) for w in result.get('result', [])]
                    label = match_command(text, cmd_map, final=True, word_confs=confs)
                    if label is None and text:
                        logger.debug("语音: 完整结果 %r 未触发 (conf=%s)", text, confs)
                    if label is not None:
                        phrase, keys, action = cmd_map[label]
                        latency_ms = int((_time.perf_counter() - chunk_ts) * 1000)
                        if self._running:
                            self.command_recognized.emit(phrase, keys, action, latency_ms)
                else:
                    # Partial result — 提前触发 (低延迟)
                    partial = json.loads(rec.PartialResult())
                    text = partial.get('partial', '').strip()
                    label = match_command(text, cmd_map, final=False)
                    if label is not None:
                        phrase, keys, action = cmd_map[label]
                        latency_ms = int((_time.perf_counter() - chunk_ts) * 1000)
                        if self._running:
                            self.command_recognized.emit(phrase, keys, action, latency_ms)
                        # 重置识别器以防重复触发
                        rec = _vosk.KaldiRecognizer(model, VOICE_SAMPLE_RATE, grammar_json)
                        rec.SetWords(True)
        finally:
            # 先停掉音频信号发射，再关闭流
            self._emit_audio = False
            self._running = False
            if stream:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
            # 清空队列，防止残留引用
            while not self._audio_queue.empty():
                try:
                    self._audio_queue.get_nowait()
                except queue.Empty:
                    break
            self.status_changed.emit("voice.status_stopped")

    def _audio_callback(self, indata, frames, time_info, status):
        """sounddevice 回调 — 在 PortAudio 线程中执行。

        注意: 必须检查 _emit_audio 标志，因为在 stop 过程中
        PortAudio 可能仍在调用此回调，而 Qt 对象可能已被销毁。
        """
        if not self._emit_audio:
            return
        raw = bytes(indata)
        self._audio_queue.put((_time.perf_counter(), raw))
        # 仅在安全时发射信号（避免向已销毁的 widget 发送数据）
        if self._emit_audio:
            try:
                self.audio_data_ready.emit(raw)
            except RuntimeError:
                # Qt 对象已被删除
                self._emit_audio = False


class VoiceEngine(QObject):
    """语音引擎主控制器

    Signals:
        command_recognized(phrase, keys, action, latency_ms)
        status_changed(status_key)
        error_occurred(error_key)
        audio_data_ready(bytes)
    """

    command_recognized = pyqtSignal(str, str, str, int)
    status_changed = pyqtSignal(str)
    error_occurred = pyqtSignal(str)
    audio_data_ready = pyqtSignal(bytes)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.isRunning()

    def start(self, commands: list, language: str = 'zh-CN', mic_device=None, chunk_size=None):
        """启动语音识别

        Args:
            commands: [{'phrase': ..., 'keys': ..., 'action': ...}, ...]
            language: 'zh-CN' | 'en'
            mic_device: 麦克风设备名(str)、设备索引(int)或 None(系统默认)
            chunk_size: 音频块采样数 (识别延迟); None → 引擎默认 VOICE_CHUNK_SIZE
        """
        if self.is_running:
            self.stop()

        missing = _ensure_imports()
        if missing:
            self.error_occurred.emit(
                f"voice.error_dep_missing:{','.join(missing)}")
            return

        # 解析麦克风设备: 字符串名称 → 设备索引
        mic_index = None
        if isinstance(mic_device, int):
            mic_index = mic_device
        elif isinstance(mic_device, str) and mic_device:
            mic_index = resolve_mic_device(mic_device)
            if mic_index is None:
                logger.warning(f"Mic device '{mic_device}' not found, using default")
        # None → 系统默认

        self._thread = _VoiceThread(commands, language, mic_index, chunk_size, parent=self)

        # 连接信号（注意: _VoiceThread 的信号在子线程 emit，
        # 连接到主线程的 VoiceEngine 是自动 QueuedConnection）
        self._thread.command_recognized.connect(self.command_recognized)
        self._thread.status_changed.connect(self.status_changed)
        self._thread.error_occurred.connect(self._on_error)
        self._thread.audio_data_ready.connect(self.audio_data_ready)

        self._thread.start()
        logger.info(f"VoiceEngine started: lang={language}, cmds={len(commands)}, "
                     f"mic={mic_device}→idx={mic_index}, chunk={self._thread._chunk_size}")

    def stop(self):
        """停止语音识别 — 安全地清理线程和信号"""
        if not self._thread:
            return

        # 1. 请求停止 + 阻止信号发射
        self._thread.request_stop()

        # 2. 断开所有信号连接，防止延迟信号到达已销毁的接收端
        try:
            self._thread.command_recognized.disconnect()
            self._thread.status_changed.disconnect()
            self._thread.error_occurred.disconnect()
            self._thread.audio_data_ready.disconnect()
        except (TypeError, RuntimeError):
            pass  # 信号可能未连接

        # 3. 等待线程结束（run() 返回即结束，不需要 quit()）
        if self._thread.isRunning():
            if not self._thread.wait(5000):
                logger.warning("VoiceEngine: thread timeout, terminating")
                self._thread.terminate()
                self._thread.wait(2000)

        self._thread = None
        logger.info("VoiceEngine stopped")

    def _on_error(self, error_key: str):
        logger.error(f"VoiceEngine error: {error_key}")
        self.error_occurred.emit(error_key)
