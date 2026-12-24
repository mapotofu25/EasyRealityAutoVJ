"""Clips the graphics card decodes stay as they are; the rest are offered as DXV."""
from types import SimpleNamespace

import pytest

import media_manager as mm
from proxy_plan import _classify, build_plan


HARDWARE_CODECS = ("h264", "hevc", "vp9", "av1")


@pytest.fixture(autouse=True)
def gpu(monkeypatch):
    """Answer for the driver. Default: GPU decoding is on but cannot take the clip."""
    def answer(value):
        monkeypatch.setattr(mm, "nvdec_supports", lambda *_: value)
    answer(False)
    return answer


def clip(tmp_path, codec="h264", size=(3840, 2160), pf="yuv420p", name="clip.mp4"):
    w, h = size
    return SimpleNamespace(kind="video", path=str(tmp_path / name),
                           _proxy_meta=dict(codec=codec, pf=pf, w=w, h=h, dur=12., fps=30.))


@pytest.mark.parametrize("codec", HARDWARE_CODECS + ("dxv", "mjpeg", "qtrle", "prores", "ffv1"))
@pytest.mark.parametrize("size", [(3840, 2160), (4096, 2160), (7680, 4320), (2160, 3840)])
def test_standard_4k_is_recommended_regardless_of_codec(tmp_path, size, codec):
    item = clip(tmp_path, codec, size, pf="rgba" if codec == "dxv" else "yuv420p")
    item._has_alpha = False
    job, skip = _classify(item)
    assert not skip and job["item"] is item
    assert job["target"] == "dxv" and not job["alpha"]
    assert (job["w"], job["h"]) == size
    tw, th = job["tw"], job["th"]
    assert 0 < tw <= 1920 and 0 < th <= 1080
    assert tw % 4 == th % 4 == 0
    scale = min(1920 / size[0], 1080 / size[1])
    assert abs(tw - size[0] * scale) < 4
    assert abs(th - size[1] * scale) < 4


@pytest.mark.parametrize("codec,pf", [("dxv", "yuva444p"), ("prores", "yuva444p10le"),
                                       ("qtrle", "argb"), ("vp9", "yuva420p")])
def test_4k_alpha_preserved(tmp_path, codec, pf):
    job, skip = _classify(clip(tmp_path, codec, pf=pf))
    assert not skip and job["alpha"] and job["target"] == "prores"
    assert (job["tw"], job["th"]) == (1920, 1080)


@pytest.mark.parametrize("codec", HARDWARE_CODECS)
@pytest.mark.parametrize("size", [(1280, 720), (1920, 1080), (3840, 2160), (7680, 4320)])
def test_clip_the_gpu_decodes_is_left_alone(tmp_path, gpu, codec, size):
    gpu(True)
    job, why = _classify(clip(tmp_path, codec, size))
    assert job is None and why


@pytest.mark.parametrize("codec", HARDWARE_CODECS)
def test_with_gpu_decoding_off_only_4k_is_offered(tmp_path, gpu, codec):
    gpu(None)
    assert _classify(clip(tmp_path, codec, (1920, 1080)))[0] is None
    assert _classify(clip(tmp_path, codec))[0]["target"] == "dxv"


@pytest.mark.parametrize("codec,pf", [
    ("h264", "yuv420p10le"), ("hevc", "yuv422p10le"), ("prores", "yuv422p10le"), ("dnxhd", "yuv422p"),
    ("cfhd", "yuv422p10le"), ("hap", "rgb0"), ("png", "rgb24"), ("ffv1", "yuv420p"), ("qtrle", "rgb24"),
    ("mjpeg", "yuvj422p"), ("wmv2", "yuv420p")])
@pytest.mark.parametrize("size", [(1280, 720), (1920, 1080)])
def test_clip_the_gpu_cannot_decode_is_offered_as_dxv(tmp_path, codec, pf, size):
    job, why = _classify(clip(tmp_path, codec, size, pf))
    assert not why and job["target"] == "dxv" and (job["tw"], job["th"]) == size


@pytest.mark.parametrize("codec,pf", [("prores", "yuva444p12le"), ("qtrle", "argb"), ("cfhd", "gbrap12le")])
def test_transparent_clip_is_not_offered_below_4k(tmp_path, codec, pf):
    item = clip(tmp_path, codec, (1920, 1080), pf)
    item._has_alpha = True
    assert _classify(item)[0] is None


@pytest.mark.parametrize("gpu_answer", [True, False, None])
def test_separate_alpha_layer_is_never_converted(tmp_path, gpu, gpu_answer):
    gpu(gpu_answer)
    item = clip(tmp_path, "vp9")
    item._proxy_meta["hidden_alpha"] = True
    assert _classify(item)[0] is None


def test_old_dxv_is_offered_and_current_dxv_is_not(tmp_path):
    item = clip(tmp_path, "dxv", (1920, 1080), "rgba")
    item._has_alpha = False
    item._proxy_meta["tag"] = "DXD3"
    assert _classify(item)[0] is None
    item._proxy_meta["tag"] = "DXDI"
    assert _classify(item)[0]["target"] == "dxv"


def test_ultrawide_the_gpu_cannot_decode_keeps_its_resolution(tmp_path):
    job, _ = _classify(clip(tmp_path, size=(5278, 1080)))
    assert job["target"] == "dxv" and (job["tw"], job["th"]) == (5280, 1080)


@pytest.mark.parametrize("size", [(4752, 2160), (7680, 2160)])
def test_ultrawide_keeps_original_and_warns(tmp_path, gpu, size):
    gpu(True)
    item = clip(tmp_path, size=size)
    plan = build_plan([item], "selected")
    assert plan["jobs"] == [] and plan["ultrawide"] == 1
    warning, = plan["ultrawide_items"]
    assert warning["path"] == item.path
    assert (warning["w"], warning["h"]) == size


def test_existing_proxy_skipped_but_missing_proxy_recommended(tmp_path):
    item = clip(tmp_path)
    proxy = tmp_path / "proxy.mov"
    proxy.write_bytes(b"existing")
    item.proxy_path = str(proxy)
    assert _classify(item)[0] is None
    assert proxy.read_bytes() == b"existing"
    item.proxy_path = str(tmp_path / "missing.mov")
    assert _classify(item)[0]["target"] == "dxv"


@pytest.mark.parametrize("count", [1, 59])
def test_h264_batch_recommends_every_file_without_transcoding(tmp_path, count):
    items = [clip(tmp_path, name=f"source-{i}.mp4") for i in range(count)]
    plan = build_plan(items, "selected")
    assert plan["items"] == count == len(plan["jobs"])
    assert not plan["skipped"] and not plan["ultrawide_items"]
    group, = plan["groups"]
    assert group["target"] == "dxv" and group["n"] == count
    assert group["dur"] == 12. * count
    # Python 3.12 sum() compensates rounding, whereas groups accumulate incrementally.
    assert plan["trans_secs"] > 0
    assert group["eta"] == pytest.approx(plan["trans_secs"], abs=1e-10, rel=0)
    assert group["out_mb"] == plan["out_mb"] > 0
    paths = [item.path for item in items]
    assert [row["path"] for row in group["items"]] == paths
    assert [row["path"] for row in plan["jobs"]] == paths
    assert all((row["tw"], row["th"]) == (1920, 1080) for row in group["items"])
    assert not list(tmp_path.iterdir())
