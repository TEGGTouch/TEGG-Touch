# -*- mode: python ; coding: utf-8 -*-
"""
TEGG Touch (PyQt6) - PyInstaller spec file
Usage: pyinstaller teggtouch.spec --clean
"""

from PyInstaller.utils.hooks import collect_all, collect_data_files

# ── collect_all: 收集包的 全部内容 (Python代码+DLL+数据文件+隐藏import) ──
vosk_datas, vosk_binaries, vosk_hidden = collect_all('vosk')
sd_datas, sd_binaries, sd_hidden = collect_all('sounddevice')
# vgamepad 内置 ViGEmClient.dll (vgamepad/win/vigem/client/x64/ViGEmClient.dll)
# 不 collect_all 的话 PyInstaller 只追踪 .py, DLL 落地不到打包目录, 启动直接 FileNotFoundError
vg_datas, vg_binaries, vg_hidden = collect_all('vgamepad')

sd_data_datas = []
sd_data_binaries = []
sd_data_hidden = []
try:
    sd_data_datas, sd_data_binaries, sd_data_hidden = collect_all('_sounddevice_data')
except Exception:
    pass

all_datas = vosk_datas + sd_datas + sd_data_datas + vg_datas
all_binaries = vosk_binaries + sd_binaries + sd_data_binaries + vg_binaries
all_hidden = vosk_hidden + sd_hidden + sd_data_hidden + vg_hidden

a_excludes = [
        'torch', 'torchvision', 'torchaudio',
        'tensorflow', 'tensorboard',
        'transformers', 'tokenizers',
        'pandas', 'scipy', 'sklearn', 'scikit-learn',
        'PIL', 'Pillow',
        'matplotlib', 'plotly', 'seaborn',
        'lxml', 'bs4', 'beautifulsoup4',
        'jinja2', 'flask', 'django', 'fastapi',
        'sympy', 'psutil',
        'cryptography', 'pydantic',
        'fsspec', 'lz4', 'regex',
        'anyio', 'httpx', 'httpcore',
        'setuptools', 'pkg_resources', 'pip',
        'pytest', 'unittest',
        'sherpa_onnx', 'sentencepiece', 'pypinyin', 'numpy',
]

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=all_binaries,
    datas=all_datas,
    hiddenimports=all_hidden + [
        # vosk 顶层无条件 import，但延迟导入导致 PyInstaller 追踪不到
        'srt', 'requests', 'tqdm', 'urllib3', 'idna',
        'charset_normalizer', 'certifi',
        # 摄像头辅助: 摄像头采集 (Qt Multimedia, 只用 Windows 后端)
        'PyQt6.QtMultimedia',
        # 摄像头辅助补充包 (MediaPipe + numpy) 运行时从 addons/ 加载, 它们要用到的标准库里
        # 只有这两个是主程序本身没带的 (2026-11-27 对比 0.5.4 实测)
        'struct', 'wave',
        # AI 接入 (MCP): 运行中的蛋挞和 --mcp 进程之间的本机通道
        'PyQt6.QtNetwork',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=a_excludes,
    noarchive=False,
)

# Qt Multimedia 的 FFmpeg 后端 (~18 MB) 不打包: core/camera_source.py 固定用 Windows 后端
_FFMPEG = ('avcodec-', 'avformat-', 'avutil-', 'swresample-', 'swscale-', 'ffmpegmediaplugin')
a.binaries = [b for b in a.binaries
              if not any(part in b[0].replace('\\', '/').rsplit('/', 1)[-1].lower() for part in _FFMPEG)]

# VC++ 运行库: PyQt6 自带 2020 年的 MSVCP140 14.26, 冻结版里它会在 main.py 的 msvc_runtime.preload() 之前
# 就被加载 → 语音V2 (onnxruntime 要 >= 14.30) 永远提示"请重启"。打包时换成本机 System32 的新版
# (向下兼容, 可随程序分发), 进程里就只有新版运行库。
_VC_RUNTIME = ('msvcp140.dll', 'msvcp140_1.dll', 'msvcp140_2.dll', 'vcruntime140.dll', 'vcruntime140_1.dll')


def _newer_vc_runtime(binaries):
    import os as _os
    import sys as _sys
    if SPECPATH not in _sys.path:
        _sys.path.insert(0, SPECPATH)
    from core.msvc_runtime import MIN_VERSION, _file_version
    sysdir = _os.path.join(_os.environ.get('SystemRoot', r'C:\Windows'), 'System32')
    out = []
    for dest, src, kind in binaries:
        name = dest.replace('\\', '/').rsplit('/', 1)[-1].lower()
        new = _os.path.join(sysdir, name)
        if name in _VC_RUNTIME and _os.path.isfile(new):
            v_new, v_old = _file_version(new), _file_version(src)
            if v_new and v_new[:2] >= MIN_VERSION and (v_old is None or v_new > v_old):
                print(f'VC runtime: {dest} {v_old} -> {v_new} (System32)')
                src = new
        out.append((dest, src, kind))
    return out


a.binaries = _newer_vc_runtime(a.binaries)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='TEGGTouch',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=True,
    icon='assets/icon.ico',
)

# ── TEGGTouch-mcp.exe: AI 接入的 MCP 服务 (mcp_main.py) ──
# 主程序要管理员权限 (uac_admin), AI 软件用普通权限启动不了它; 这个小程序不要管理员权限,
# 是控制台程序 (stdio 最稳), 和主程序放同一个文件夹、共用依赖。
mcp_a = Analysis(
    ['mcp_main.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=['PyQt6.QtCore', 'PyQt6.QtGui', 'PyQt6.QtNetwork'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=a_excludes,
    noarchive=False,
)
mcp_a.binaries = _newer_vc_runtime(mcp_a.binaries)
mcp_pyz = PYZ(mcp_a.pure)
mcp_exe = EXE(
    mcp_pyz,
    mcp_a.scripts,
    [],
    exclude_binaries=True,
    name='TEGGTouch-mcp',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    uac_admin=False,
    icon='assets/icon.ico',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    mcp_exe,
    mcp_a.binaries,
    mcp_a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='TEGGTouch',
)
