"""码表资产读写，供后台任务和往返测试共用。"""
import hashlib
import os
import tempfile
import zipfile
from pathlib import Path

from . import ercue_io, fp_core, fp_pack


def extract_cached(path, progress=None):
    if not path or not zipfile.is_zipfile(path):
        return None
    with zipfile.ZipFile(path) as archive:
        entries = [e for e in archive.infolist() if e.filename.startswith("media/") and not e.is_dir()]
        if not entries:
            return None
        identity = [(e.filename, e.CRC, e.file_size) for e in entries]
        key = hashlib.sha256(repr(identity).encode()).hexdigest()[:16]
        folder = Path(str(path) + ".media") / key
        folder.mkdir(parents=True, exist_ok=True)
        for i, entry in enumerate(entries):
            target = folder / os.path.basename(entry.filename)
            if progress:
                progress(i, len(entries), target.name)
            if target.is_file() and target.stat().st_size == entry.file_size:
                continue
            tmp = None
            try:
                with archive.open(entry) as src, tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
                    tmp = Path(out.name)
                    for block in iter(lambda: src.read(1024 * 1024), b""):
                        out.write(block)
                        if progress:
                            progress(i, len(entries), target.name)
                os.replace(tmp, target)
            finally:
                if tmp:
                    tmp.unlink(missing_ok=True)
        return str(folder)


def read_fingerprints(path, ids, progress=None):
    """只复用完整、可解码且签名相符的指纹。"""
    result = {}
    if not path or not os.path.isfile(path) or not zipfile.is_zipfile(path):
        return result
    with zipfile.ZipFile(path) as archive:
        members = set(archive.namelist())
        for i, fid in enumerate(ids):
            name = fp_pack.member_name(fid)
            if name not in members:
                continue
            if progress:
                progress(i, len(ids), name)
            try:
                blob = archive.read(name)
                hashes = fp_pack.unpack_hashes(blob)
                if hashes and (not fid.startswith("fp2-") or fp_core.signature_from_hashes(hashes) == fid):
                    result[fid] = blob
            except (OSError, ValueError, zipfile.BadZipFile):
                continue
    return result
