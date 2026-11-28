import json
from pathlib import Path
import sys
from unittest.mock import patch
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "EasyRealityCue/src"))
import cuesheet
from ercue.model import ercue_io


def package(path, value):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("cuesheet.json", json.dumps({"format_version": 1,
            "media": [{"clip_id": "c1", "name": "clip.mov", "embedded": value is not None}], "tracks": []}))
        if value is not None:
            archive.writestr("media/clip.mov", value)


@pytest.mark.parametrize("implementation", [cuesheet, ercue_io])
@pytest.mark.parametrize("replacement", [b"NEW", b"a different length"])
def test_reload_updates_same_named_media_and_reuses_current_cache(tmp_path, implementation, replacement):
    path = tmp_path / "show.ercue"
    dest = str(path) + ".media"
    package(path, b"OLD")
    implementation.extract_media(str(path), dest)
    package(path, replacement)
    _, info = implementation.load(str(path))
    extracted = Path(info["present_media"]["c1"])
    assert extracted.read_bytes() == replacement
    before = extracted.stat().st_mtime_ns
    with patch.object(zipfile.ZipFile, "open", wraps=zipfile.ZipFile.open) as opened:
        # Header is still read; an up-to-date media member must never be decompressed again.
        implementation.extract_media(str(path), dest)
        assert opened.call_count == 0
    assert extracted.stat().st_mtime_ns == before
    package(path, None)
    _, info = implementation.load(str(path))
    assert "c1" not in info["present_media"]
    assert "clip.mov" in info["missing_media"]


@pytest.mark.parametrize("implementation", [cuesheet, ercue_io])
def test_failed_refresh_keeps_old_file_and_retries(tmp_path, implementation):
    path = tmp_path / "show.ercue"
    dest = str(path) + ".media"
    package(path, b"OLD")
    old = Path(implementation.extract_media(str(path), dest)["clip.mov"])
    package(path, b"NEW")
    with patch("os.replace", side_effect=OSError("disk full")):
        with pytest.raises(OSError):
            implementation.load(str(path))
    assert old.read_bytes() == b"OLD"
    _, info = implementation.load(str(path))
    assert Path(info["present_media"]["c1"]).read_bytes() == b"NEW"


@pytest.mark.parametrize("implementation", [cuesheet, ercue_io])
@pytest.mark.parametrize("index", [[], {"schema_version": 1, "members": []}, {"format": "other"}])
def test_malformed_cache_index_is_rebuilt(tmp_path, implementation, index):
    path = tmp_path / "show.ercue"
    dest = tmp_path / "cache"
    package(path, b"NEW")
    dest.mkdir()
    (dest / ".ercue-cache.json").write_text(json.dumps(index))
    (dest / "clip.mov").write_bytes(b"OLD")
    result = implementation.extract_media(str(path), str(dest))
    assert Path(result["clip.mov"]).read_bytes() == b"NEW"
