"""MSVC runtime (msvcp140.dll) for the 语音V2 model pack.

PyQt6 ships msvcp140.dll 14.26 (2020). onnxruntime (in the voice-model add-on) needs >= 14.30 and
crashes with an access violation when the old copy is already in the process. Windows keeps one
msvcp140.dll per process (first loaded wins), and Qt is always loaded first — so before PyQt6 is
imported we load a newer copy: the one shipped in the add-on, else the system's if it is new enough.
The runtime is backward compatible, so Qt runs fine on the newer copy.

If the add-on is installed while the app runs, the old copy is already loaded: runtime_ok() is then
False and 语音V2 asks for a restart instead of crashing.
"""

import ctypes
import os
import sys

MIN_VERSION = (14, 30)
_loaded_from = None


def _file_version(path):
    """(major, minor, build, private) of a DLL, or None."""
    try:
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(path, None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return None
        ptr = ctypes.c_void_p()
        length = ctypes.c_uint()
        if not ver.VerQueryValueW(buf, '\\', ctypes.byref(ptr), ctypes.byref(length)):
            return None
        info = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint32 * 13)).contents
        ms, ls = info[2], info[3]
        return (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)
    except Exception:  # noqa: BLE001
        return None


def _candidates(app_dir):
    out = []
    for base in (os.path.join(app_dir, 'addons', 'voice-model', 'site'),
                 os.path.join(app_dir, '.addons-dev', 'voice-model', 'site')):
        out.append(os.path.join(base, 'msvcp140.dll'))
    out.append(os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'msvcp140.dll'))
    return out


def preload(app_dir):
    """Call before importing PyQt6. Never raises."""
    global _loaded_from
    if sys.platform != 'win32':
        return None
    try:
        for path in _candidates(app_dir):
            if not os.path.isfile(path):
                continue
            v = _file_version(path)
            if v and v[:2] >= MIN_VERSION:
                folder = os.path.dirname(path)
                for name in ('vcruntime140.dll', 'vcruntime140_1.dll', 'msvcp140.dll', 'msvcp140_1.dll'):
                    p = os.path.join(folder, name)
                    if os.path.isfile(p):
                        try:
                            ctypes.WinDLL(p)
                        except OSError:
                            pass
                _loaded_from = path
                return path
    except Exception:  # noqa: BLE001
        pass
    return None


def loaded_version():
    """Version of the msvcp140.dll in this process (None = not loaded / not Windows)."""
    if sys.platform != 'win32':
        return None
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)   # private instance: argtypes stay local
        k32.GetModuleHandleW.restype = ctypes.c_void_p
        k32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        k32.GetModuleFileNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
        h = k32.GetModuleHandleW('msvcp140.dll')
        if not h:
            return None
        buf = ctypes.create_unicode_buffer(1024)
        k32.GetModuleFileNameW(h, buf, 1024)
        return _file_version(buf.value)
    except Exception:  # noqa: BLE001
        return None


def runtime_ok() -> bool:
    """True when onnxruntime can be imported safely (no old msvcp140 in the process)."""
    if sys.platform != 'win32':
        return True
    v = loaded_version()
    return v is None or v[:2] >= MIN_VERSION


def loaded_from():
    return _loaded_from
