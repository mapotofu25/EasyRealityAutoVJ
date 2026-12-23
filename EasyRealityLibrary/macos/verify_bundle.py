"""Static verification of the offline macOS .app zip against this checkout.

Checks Mach-O architectures, symlinks, executable wrapper, exact source/assets
bytes, all 17 models, and (optionally) equality with the Windows build manifest.
Run on any host; it never executes the Mac binaries.
"""
import argparse
import hashlib
import json
import posixpath
import stat
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "EasyRealityLibrary.app/Contents/"
EXPECTED_ARCH = {"x86_64": 0x1000007, "arm64": 0x100000C}
MODEL_GLOBS = (
    "src/models/*.npz",
    "src/erlib/dj809/*.npz",
    "src/erlib/dj2106/*.npz",
    "assets/models/**/*.npz",
    "assets/models/**/*.onnx",
)
EXPECTED_LINKS = {
    "python/bin/2to3": "2to3-3.12",
    "python/bin/idle3": "idle3.12",
    "python/bin/pydoc3": "pydoc3.12",
    "python/bin/python": "python3.12",
    "python/bin/python3": "python3.12",
    "python/bin/python3-config": "python3.12-config",
    "python/lib/pkgconfig/python3-embed.pc": "python-3.12-embed.pc",
    "python/lib/pkgconfig/python3.pc": "python-3.12.pc",
    "python/share/man/man1/python.1": "python3.12.1",
    "python/share/man/man1/python3.1": "python3.12.1",
}


def verify(archive, manifest=None):
    arch = archive.stem.split("-")[-1]
    expected = EXPECTED_ARCH[arch]
    with zipfile.ZipFile(archive) as z:
        infos = z.infolist()
        names = [i.filename for i in infos]
        assert len(names) == len(set(names)), "duplicate zip entries"
        assert z.testzip() is None, "corrupt zip"
        for n in names:
            assert n.startswith("EasyRealityLibrary.app/"), n
            assert not n.startswith("/") and ".." not in n.split("/"), n
        by_name = {i.filename: i for i in infos}

        exe = by_name[PREFIX + "MacOS/EasyRealityLibrary"]
        assert exe.external_attr >> 16 & 0o111, "launcher not executable"
        launcher = z.read(exe)
        assert launcher.startswith(b"#!/bin/sh\n") and b"\r" not in launcher

        links = {}
        for i in infos:
            if (i.external_attr >> 16) & 0o170000 == stat.S_IFLNK:
                rel = i.filename[len(PREFIX + "Resources/"):]
                target = z.read(i).decode("utf-8")
                assert not target.startswith("/")
                links[rel] = target
        assert links == EXPECTED_LINKS, links
        assert (by_name[PREFIX + "Resources/python/bin/python3.12"].external_attr >> 16) & stat.S_IFMT == stat.S_IFREG
        for rel, target in links.items():
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(rel), target))
            assert resolved.startswith("python/") and not resolved.startswith(".."), rel
            assert PREFIX + "Resources/" + resolved in by_name, (rel, resolved)

        native = 0
        for i in infos:
            if i.filename in {PREFIX + "Resources/" + k for k in links} or i.is_dir():
                continue
            if i.file_size < 8:
                continue
            with z.open(i) as h:
                data = h.read(4096)
            if data[:4] == bytes.fromhex("cffaedfe"):
                assert int.from_bytes(data[4:8], "little") == expected, i.filename
                native += 1
            elif data[:4] == bytes.fromhex("cafebabe"):
                count = int.from_bytes(data[4:8], "big")
                if count < 10:
                    arches = [int.from_bytes(data[j:j + 4], "big")
                              for j in range(8, 8 + 20 * count, 20)]
                    assert expected in arches, i.filename
                    native += 1
        assert native > 250, native

        copied = 0
        for folder in ("src", "assets", "macos"):
            for f in (ROOT / folder).rglob("*"):
                if not f.is_file() or f.suffix == ".pyc" or "__pycache__" in f.parts:
                    continue
                rel = f.relative_to(ROOT).as_posix()
                entry = PREFIX + "Resources/" + rel
                assert entry in by_name, "missing " + rel
                assert z.read(entry) == f.read_bytes(), "source mismatch " + rel
                copied += 1
        models = sorted({p.relative_to(ROOT).as_posix()
                         for pattern in MODEL_GLOBS for p in ROOT.glob(pattern) if p.is_file()})
        assert len(models) == 17, models
        for rel in models:
            assert PREFIX + "Resources/" + rel in by_name, rel
            assert len(z.read(PREFIX + "Resources/" + rel)) == (ROOT / rel).stat().st_size

        if manifest:
            data = json.loads(Path(manifest).read_text(encoding="utf-8"))
            checked = 0
            for key, digest in data.items():
                rel = key.replace("\\", "/")
                if not (rel.startswith("src/") or rel.startswith("assets/")):
                    continue
                entry = PREFIX + "Resources/" + rel
                assert entry in by_name, "manifest file missing " + rel
                got = hashlib.sha256(z.read(entry)).hexdigest()
                assert got == digest, "manifest hash mismatch " + rel
                checked += 1
            print(f"Windows manifest matched: {checked} src/assets files")

        with archive.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        print(archive.name, "arch", arch, "bytes", archive.stat().st_size,
              "native", native, "sources", copied, "models", len(models),
              "sha256", digest)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("zips", nargs="+", type=Path)
    ap.add_argument("--windows-manifest", type=Path)
    args = ap.parse_args()
    for p in args.zips:
        verify(p, args.windows_manifest)


if __name__ == "__main__":
    main()
