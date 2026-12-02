"""Build the AI skill component (teggtouch-skill) for the OSS server.

    python scripts/build_skill_addon.py [--out dist/addons] [--min-app 0.6.0] [--notes "..."]

The skill (skills/teggtouch-setup/SKILL.md) is text only, so the package is not tied to a Python
version: addon.json, the file name and the manifest use the tag 'any'. The version is the one in
SKILL.md (metadata.version); bump it there first. --min-app: the oldest TEGG Touch whose MCP tools
this skill may mention (older apps do not offer the update). Steps:

  1. stage addon.json + teggtouch-setup/ (the skill folder as-is);
  2. write a deterministic zip, check it with the same validation the client uses;
  3. write the manifest latest-any.json next to it.

Nothing is uploaded; publish with: python scripts/publish_addon.py --id teggtouch-skill [--publish]
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import addons, mcp_skills  # noqa: E402
from core.mcp_tools import MCP_API  # noqa: E402
from scripts.build_addon import make_manifest, write_zip  # noqa: E402

ADDON_ID = mcp_skills.ADDON


def stage(stage_dir: Path, version: str) -> Path:
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True)
    shutil.copytree(mcp_skills.builtin_dir(), stage_dir / mcp_skills.SKILL,
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    info = {'id': ADDON_ID, 'version': version, 'addonApi': addons.REGISTRY[ADDON_ID]['api'],
            'python': addons.tag(ADDON_ID), 'skill': mcp_skills.SKILL, 'mcpApi': MCP_API,
            'built': date.today().isoformat()}
    (stage_dir / 'addon.json').write_text(json.dumps(info, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return stage_dir


def main():
    from core.constants import APP_VERSION
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, default=ROOT / 'dist' / 'addons')
    parser.add_argument('--min-app', default=APP_VERSION)
    parser.add_argument('--notes', default='')
    args = parser.parse_args()
    version = mcp_skills.version_of(mcp_skills.builtin_dir())
    if not version:
        raise SystemExit('SKILL.md has no metadata.version')
    stage_dir = stage(ROOT / 'build' / 'addon' / ADDON_ID, version)
    zip_path = args.out / f'{ADDON_ID}-{version}-{addons.tag(ADDON_ID)}.zip'
    write_zip(stage_dir, zip_path)
    addons.validate_archive(str(zip_path), ADDON_ID)
    manifest = make_manifest(zip_path, version, args.min_app, args.notes, addon_id=ADDON_ID)
    manifest_path = args.out / f'latest-{addons.tag(ADDON_ID)}.json'
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'{zip_path}\n  {zip_path.stat().st_size} bytes, sha256 {manifest["package"]["sha256"]}\n{manifest_path}')


if __name__ == '__main__':
    main()
