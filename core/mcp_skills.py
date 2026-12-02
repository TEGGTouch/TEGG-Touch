"""
TEGG Touch - core/mcp_skills.py
The 「蛋挞配置助手」 skill (skills/teggtouch-setup/SKILL.md): how an AI should use TEGG Touch's
MCP tools well — ask about the player first, new profile per game, reachable sizes and places,
check with a screenshot, explain and offer undo. The MCP tools do the work; the skill is know-how.

SKILL.md (Anthropic skill format) is read as-is by Claude Code (~/.claude/skills) and by agents that
scan the shared folder ~/.agents/skills (DeepSeek Harness and others). Other apps (WorkBuddy, 豆包 …)
import it from the exported zip.

Versions: SKILL.md carries metadata.version. The installer ships one copy (skills/); a newer one can be
downloaded as the component 'teggtouch-skill' (设置 → 驱动和组件, core/addons.py) without a new app
version. source_dir() is whichever is newer; after an update refresh_installed() re-copies it into the
AI apps' folders where the user installed it before (never into new places).
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import zipfile

SKILL = 'teggtouch-setup'
ADDON = 'teggtouch-skill'
_VERSION_LINE = re.compile(r'^\s+version:\s*["\']?(\d+\.\d+\.\d+)', re.MULTILINE)

TARGETS = {
    'claude_code': ('Claude Code', lambda: os.path.join(os.path.expanduser('~'), '.claude', 'skills')),
    'agents': ('通用技能目录（DeepSeek Harness 等）', lambda: os.path.join(os.path.expanduser('~'), '.agents', 'skills')),
}


def builtin_dir() -> str:
    if getattr(sys, 'frozen', False):
        root = os.path.dirname(sys.executable)
    else:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, 'skills', SKILL)


def downloaded_dir() -> str | None:
    """The skill folder inside the installed component, or None."""
    from core import addons
    try:
        if addons.status(ADDON) != 'ready':
            return None
        root = addons.active_dir(ADDON)
        folder = os.path.join(root, addons.read_info(root)['skill'])
    except (OSError, ValueError, KeyError, addons.AddonError):
        return None
    return folder if os.path.isfile(os.path.join(folder, 'SKILL.md')) else None


def version_of(folder: str | None) -> str | None:
    text = _read(os.path.join(folder, 'SKILL.md')) if folder else None
    match = _VERSION_LINE.search(text.decode('utf-8', 'replace').split('\n---', 1)[0]) if text else None
    return match.group(1) if match else None


def _key(version):
    return tuple(int(p) for p in version.split('.')) if version else (-1,)


def source_dir() -> str:
    """The newest copy: the downloaded component when it is newer than the built-in one."""
    builtin, downloaded = builtin_dir(), downloaded_dir()
    if downloaded and _key(version_of(downloaded)) > _key(version_of(builtin)):
        return downloaded
    return builtin


def version() -> str | None:
    return version_of(source_dir())


def origin() -> str:
    """'downloaded' | 'builtin'"""
    return 'downloaded' if source_dir() != builtin_dir() else 'builtin'


def refresh_installed() -> list[str]:
    """After an update: re-copy into the AI apps that have an older copy. Returns their names."""
    done = []
    for target, (label, _path) in TARGETS.items():
        if status(target) == 'outdated':
            install(target)
            done.append(label)
    return done


def _read(path):
    try:
        with open(path, 'rb') as f:
            return f.read()
    except OSError:
        return None


def status(target: str) -> str:
    """'installed' (same as ours) | 'outdated' | 'missing'"""
    installed = _read(os.path.join(TARGETS[target][1](), SKILL, 'SKILL.md'))
    if installed is None:
        return 'missing'
    return 'installed' if installed == _read(os.path.join(source_dir(), 'SKILL.md')) else 'outdated'


def install(target: str) -> str:
    destination = os.path.join(TARGETS[target][1](), SKILL)
    if os.path.isdir(destination):
        shutil.rmtree(destination)
    shutil.copytree(source_dir(), destination)
    return status(target)


def uninstall(target: str) -> str:
    destination = os.path.join(TARGETS[target][1](), SKILL)
    if os.path.isdir(destination):
        shutil.rmtree(destination)
    return status(target)


def export_zip(path: str) -> str:
    """teggtouch-setup.zip with teggtouch-setup/SKILL.md inside (the usual skill upload format)."""
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for folder, _dirs, files in os.walk(source_dir()):
            for name in files:
                full = os.path.join(folder, name)
                zf.write(full, '/'.join([SKILL, *os.path.relpath(full, source_dir()).split(os.sep)]))
    return path
