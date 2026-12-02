"""Build the Camera Assist add-on package (补充包) for the OSS server.

    python scripts/build_addon.py [--index https://pypi.tuna.tsinghua.edu.cn/simple]
                                  [--site DIR] [--model PATH] [--out dist/addons]

Run it with the same Python as the app build (the package carries compiled numpy
for exactly one Python version; the tag goes into addon.json, the file name and the
manifest name). Steps:

  1. install the pinned wheels into a clean folder (pip --target, no dependencies
     pulled in: MediaPipe's own dependency list would add OpenCV / matplotlib,
     ~200 MB the recognizer never uses), or take an existing folder (--site);
  2. stage addon.json, site/ (+ our addon_src/video_assist), models/, licenses/;
  3. write a deterministic zip, check it with the same validation the client uses;
  4. write the manifest latest-<tag>.json next to it.

Nothing is uploaded; see scripts/publish_addon.py.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'addon_src'))

from core import addons  # noqa: E402

ADDON_ID = 'video-assist'
PINNED = ['mediapipe==1.2.3', 'numpy==2.5.5', 'absl-py==2.5.1', 'flatbuffers==25.12.19',
          'certifi==2026.11.20']
PACKAGES = ['mediapipe', 'numpy', 'numpy.libs', 'absl', 'flatbuffers', 'certifi']
DROP_DIRS = {'__pycache__', 'tests', 'test', 'benchmark'}
MODEL_URL = ('https://storage.googleapis.com/mediapipe-models/gesture_recognizer/'
             'gesture_recognizer/float16/latest/gesture_recognizer.task')
FIXED_TIME = (2026, 1, 1, 0, 0, 0)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as source:
        for chunk in iter(lambda: source.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def install_wheels(target: Path, index: str | None):
    if target.exists():
        shutil.rmtree(target)
    command = [sys.executable, '-m', 'pip', 'install', '--no-deps', '--only-binary', ':all:',
               '--target', str(target), *PINNED]
    if index:
        command += ['-i', index]
    subprocess.run(command, check=True)


def copy_tree(src: Path, dst: Path):
    def ignore(directory, names):
        return [n for n in names if n in DROP_DIRS or n.endswith('.pyc')]
    shutil.copytree(src, dst, ignore=ignore)


def collect_licenses(site: Path, dest: Path) -> list[str]:
    found = []
    for info in sorted(site.glob('*.dist-info')):
        name = info.name.split('-')[0]
        files = [p for p in info.rglob('*') if p.is_file() and
                 (p.parent.name == 'licenses' or p.name.upper().startswith(('LICENSE', 'COPYING', 'NOTICE')))]
        for path in files:
            target = dest / name / path.relative_to(info)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        if files:
            found.append(name)
    (dest / 'README.txt').write_text(
        'TEGG Touch Camera Assist component\n\n'
        'Contains Google MediaPipe (Apache License 2.0) including the gesture_recognizer.task model\n'
        '(Apache License 2.0, https://ai.google.dev/edge/mediapipe), NumPy (BSD-3-Clause, bundles\n'
        'OpenBLAS: BSD-3-Clause), absl-py (Apache 2.0), flatbuffers (Apache 2.0), certifi (MPL-2.0).\n'
        'The video_assist package is part of TEGG Touch.\n', encoding='utf-8')
    return found


def stage(site: Path, model: Path, stage_dir: Path, version: str) -> Path:
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    out_site = stage_dir / 'site'
    out_site.mkdir(parents=True)
    for name in PACKAGES:
        src = site / name
        if not src.exists():
            raise SystemExit(f'missing package in site: {name}')
        copy_tree(src, out_site / name)
    copy_tree(ROOT / 'addon_src' / 'video_assist', out_site / 'video_assist')
    (stage_dir / 'models').mkdir()
    shutil.copy2(model, stage_dir / 'models' / 'gesture_recognizer.task')
    licenses = collect_licenses(site, stage_dir / 'licenses')
    info = {'id': ADDON_ID, 'version': version, 'addonApi': addons.REGISTRY[ADDON_ID]['api'],
            'python': addons.PYTHON_TAG, 'module': 'video_assist', 'site': 'site',
            'model': 'models/gesture_recognizer.task', 'built': date.today().isoformat(),
            'packages': PINNED, 'licenses': licenses}
    (stage_dir / 'addon.json').write_text(json.dumps(info, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return stage_dir


def write_zip(stage_dir: Path, zip_path: Path):
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in stage_dir.rglob('*') if p.is_file())
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            arcname = path.relative_to(stage_dir).as_posix()
            entry = zipfile.ZipInfo(arcname, FIXED_TIME)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            with open(path, 'rb') as source:
                archive.writestr(entry, source.read(), compresslevel=9)


def make_manifest(zip_path: Path, version: str, min_app: str, notes: str, addon_id: str = ADDON_ID) -> dict:
    data = {'product': 'TEGGTouch-addon', 'schema': 1, 'id': addon_id, 'version': version,
            'addonApi': addons.REGISTRY[addon_id]['api'], 'python': addons.tag(addon_id),
            'minAppVersion': min_app, 'released': date.today().isoformat(), 'notes': notes,
            'package': {'name': zip_path.name, 'url': addons.package_url(addon_id, version),
                        'size': zip_path.stat().st_size, 'sha256': sha256(zip_path)}}
    addons.parse_manifest(addon_id, data)
    return data


def main():
    import video_assist
    from core.constants import APP_VERSION
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--site', type=Path, help='use an existing package folder instead of installing wheels')
    parser.add_argument('--index', help='pip index URL (e.g. a mirror)')
    parser.add_argument('--model', type=Path, default=ROOT / '.addons-dev' / ADDON_ID / 'models' / 'gesture_recognizer.task')
    parser.add_argument('--out', type=Path, default=ROOT / 'dist' / 'addons')
    parser.add_argument('--min-app', default=APP_VERSION)
    parser.add_argument('--notes', default='')
    args = parser.parse_args()
    version = video_assist.VERSION
    build = ROOT / 'build' / 'addon'
    site = args.site
    if site is None:
        site = build / 'site-src'
        install_wheels(site, args.index)
    if not args.model.is_file():
        raise SystemExit(f'model not found: {args.model}\n  download: {MODEL_URL}')
    stage_dir = stage(site, args.model, build / ADDON_ID, version)
    zip_path = args.out / f'{ADDON_ID}-{version}-{addons.PYTHON_TAG}.zip'
    write_zip(stage_dir, zip_path)
    addons.validate_archive(str(zip_path), ADDON_ID)
    manifest = make_manifest(zip_path, version, args.min_app, args.notes)
    manifest_path = args.out / f'latest-{addons.PYTHON_TAG}.json'
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    unpacked = sum(p.stat().st_size for p in stage_dir.rglob('*') if p.is_file())
    print(f'{zip_path}\n  zip {zip_path.stat().st_size / 1048576:.1f} MB, unpacked {unpacked / 1048576:.1f} MB\n'
          f'  sha256 {manifest["package"]["sha256"]}\n{manifest_path}')


if __name__ == '__main__':
    main()
