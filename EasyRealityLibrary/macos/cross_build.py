"""Offline macOS app assembly from the 1.6 standalone Python and target wheels.

This mirrors bundle.py (the path that produced the validated 1.6 Mac packages)
but can run on a non-macOS host for static packaging: it writes the zip itself
and preserves symlinks and executable bits. It does not run the Mac self-test.
"""
import argparse
import hashlib
import os
import plistlib
import shutil
import stat
import sys
import tarfile
import zipfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
NAME = "EasyRealityLibrary"
SKIP_DISTS = {"pefile", "pyreadline3", "pywin32_ctypes", "macholib", "altgraph",
              "pyinstaller", "pyinstaller_hooks_contrib", "setuptools"}
MODEL_GLOBS = (
    "src/models/*.npz",
    "src/erlib/dj809/*.npz",
    "src/erlib/dj2106/*.npz",
    "assets/models/**/*.npz",
    "assets/models/**/*.onnx",
)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def norm_mode(mode):
    return 0o755 if mode & 0o111 else 0o644


def extract_standalone(archive, res, modes, links):
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            if member.isdir():
                modes[f"Contents/Resources/{member.name.rstrip('/')}"] = 0o755
            elif member.issym() or member.islnk():
                modes[f"Contents/Resources/{member.name}"] = 0o777
                links[f"Contents/Resources/{member.name}"] = member.linkname
            elif member.isfile():
                modes[f"Contents/Resources/{member.name}"] = norm_mode(member.mode)
        tar.extractall(res, filter="data")


def install_wheels(wheels, site, modes, site_prefix):
    """Unpack --no-deps --no-compile target wheels directly (pip is unavailable here)."""
    entries = {}
    for wheel in wheels:
        with zipfile.ZipFile(wheel) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                mode = (info.external_attr >> 16) & 0o777
                mode = norm_mode(mode) if mode else 0o644
                target = site / info.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                entries[info.filename] = mode
                modes[site_prefix + info.filename] = mode
    return entries


def build(arch, cache, out, py312=None, windows_manifest=None):
    assert arch in ("x86_64", "arm64"), arch
    arm = arch == "arm64"
    dest = out / arch
    if dest.exists():
        raise FileExistsError(dest)
    app = dest / f"{NAME}.app"
    contents = app / "Contents"
    mac = contents / "MacOS"
    res = contents / "Resources"
    mac.mkdir(parents=True)
    res.mkdir(parents=True)

    modes = {}
    links = {}
    print("standalone", arch, flush=True)
    extract_standalone(cache / ("arm.tar.gz" if arm else "python.tar.gz"),
                       res, modes, links)
    python = res / "python/bin/python3.12"
    with python.open("rb") as f:
        header = f.read(8)
    assert header[:4] == bytes.fromhex("cffaedfe"), header.hex()
    assert int.from_bytes(header[4:8], "little") == (0x100000C if arm else 0x1000007)
    modes["Contents/Resources/python/bin/python3.12"] = 0o755

    site = res / "python/lib/python3.12/site-packages"
    wheels_dir = cache / ("arm" if arm else "wheels")
    wheels = [w for w in sorted(wheels_dir.glob("*.whl"))
              if w.name.split("-")[0].lower() not in SKIP_DISTS]
    print("wheels", len(wheels), flush=True)
    install_wheels(wheels, site, modes,
                   "Contents/Resources/python/lib/python3.12/site-packages/")

    for folder in ("src", "assets", "macos"):
        shutil.copytree(ROOT / folder, res / folder,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))

    models = sorted({p.relative_to(ROOT).as_posix()
                     for pattern in MODEL_GLOBS for p in ROOT.glob(pattern) if p.is_file()})
    assert len(models) == 17, models
    for rel in models:
        assert (res / rel).is_file() and (res / rel).stat().st_size > 0, rel

    with Image.open(ROOT / "assets/erlib.ico") as im:
        im.convert("RGBA").resize((1024, 1024), Image.Resampling.LANCZOS).save(res / "erlib.icns")
    assert (res / "erlib.icns").stat().st_size > 0

    with (contents / "Info.plist").open("wb") as f:
        plistlib.dump(dict(CFBundleExecutable=NAME, CFBundleName=NAME,
                           CFBundleDisplayName=NAME,
                           CFBundleIdentifier="com.easyreality.erlib",
                           CFBundlePackageType="APPL",
                           CFBundleShortVersionString="1.6",
                           CFBundleVersion="1.6.0",
                           CFBundleIconFile="erlib.icns",
                           NSHighResolutionCapable=True,
                           LSMinimumSystemVersion="14.0",
                           NSPrincipalClass="NSApplication"), f)

    exe = mac / NAME
    script = """#!/bin/sh
set -eu
root="$(cd "$(dirname "$0")/../Resources" && pwd)"
export PYTHONNOUSERSITE=1
unset PYTHONHOME PYTHONPATH
exec "$root/python/bin/python3.12" -E -s -B "$root/macos/launch.py" "$@"
"""
    exe.write_bytes(script.encode("utf-8"))
    modes["Contents/MacOS/" + NAME] = 0o755

    archive = dest / f"{NAME}-1.6-macOS-{arch}.zip"
    write_zip(app, archive, modes, links)
    print("Built", arch, archive, archive.stat().st_size,
          sha256_file(archive), flush=True)
    return archive


def write_zip(app, archive, modes, links):
    prefix = app.name + "/"
    entries = []

    def walk(folder):
        for entry in sorted(os.scandir(folder), key=lambda e: e.name):
            if entry.name == "__pycache__" or entry.name.endswith(".pyc"):
                continue
            full = Path(entry.path)
            rel = full.relative_to(app).as_posix()
            if entry.is_symlink():
                entries.append(("link", rel, os.readlink(full)))
            elif entry.is_dir(follow_symlinks=False):
                entries.append(("dir", rel, None))
                walk(full)
            elif entry.is_file(follow_symlinks=False):
                entries.append(("file", rel, full))

    entries.append(("dir", "", None))
    walk(app)
    seen = set()
    with zipfile.ZipFile(archive, "w", allowZip64=True) as z:
        for kind, rel, payload in entries:
            name = prefix + (rel + "/" if kind == "dir" and rel else rel)
            if name in seen:
                raise AssertionError("duplicate zip entry " + name)
            seen.add(name)
            zi = zipfile.ZipInfo(name)
            zi.create_system = 3
            if kind == "dir":
                zi.external_attr = (stat.S_IFDIR | 0o755) << 16 | 0x10
                zi.compress_type = zipfile.ZIP_STORED
                z.writestr(zi, b"")
            elif kind == "link":
                mode = modes.get(rel, 0o777)
                zi.external_attr = (stat.S_IFLNK | mode) << 16
                zi.compress_type = zipfile.ZIP_STORED
                z.writestr(zi, payload.encode("utf-8"))
            else:
                st = payload.stat()
                zi.date_time = _date_time(st.st_mtime)
                mode = modes.get(rel, 0o644)
                zi.external_attr = (stat.S_IFREG | mode) << 16
                zi.compress_type = zipfile.ZIP_DEFLATED
                with payload.open("rb") as src, z.open(zi, "w", force_zip64=False) as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)


def _date_time(ts):
    import time
    t = time.localtime(ts)
    return (max(t.tm_year, 1980), t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("arch", choices=("x86_64", "arm64"))
    ap.add_argument("cache", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--python312", type=Path)
    ap.add_argument("--windows-manifest", type=Path)
    args = ap.parse_args()
    build(args.arch, args.cache.resolve(), args.out.resolve(),
          args.python312, args.windows_manifest)


if __name__ == "__main__":
    main()
