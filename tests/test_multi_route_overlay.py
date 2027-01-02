"""Multi-route overlay: C (cue sheet only) drawn on A's output; B split of A stays raw."""
from types import MethodType, SimpleNamespace

from PySide6.QtGui import QColor, QImage, QPainter

import engine
import mapping_render
import output_model as om
from engine import AutoVJEngine


def img(color, w=32, h=16):
    im = QImage(w, h, QImage.Format_RGB32)
    im.fill(QColor(color))
    return im


def alpha_img(color, w=32, h=16):
    im = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    im.fill(QColor(color))
    return im


def make_plan():
    cfg = {
        "id": "cfg", "name": "Test", "mode": "multi", "combined_size": [32, 16],
        "screens": [
            {"id": "a", "name": "A", "type": "main", "width": 32, "height": 16,
             "spout": True, "ndi": False, "include": True, "layers": ["l1"]},
            {"id": "b", "name": "B", "type": "split", "source_id": "a",
             "uv": [0.0, 0.0, 1.0, 1.0], "spout": True, "ndi": False, "include": True},
            {"id": "c", "name": "C", "type": "independent", "width": 32, "height": 16,
             "spout": False, "ndi": False, "include": True, "layers": ["cue"],
             "overlay": {"to": "a", "x": 0, "y": 0, "w": 0, "h": 0, "opacity": 100}},
        ],
    }
    return cfg


def host_for(cfg, **attrs):
    frames = {"a": img(QColor(255, 0, 0)), "c": alpha_img(QColor(0, 0, 255))}
    host = SimpleNamespace(_out_cfg=cfg, _render_active=False, canvas=frames["a"],
                           _screen_canvases={"c": frames["c"]}, _overlay_cache={},
                           _overlay_pools={}, _render_route_frames=frames,
                           frames=frames, _screen_alpha={}, _alpha_out=False,
                           _canvas_format=lambda alpha=False: (
                               QImage.Format_ARGB32_Premultiplied if alpha
                               else QImage.Format_RGB32), **attrs)
    for name in ("_overlay_source_frame", "_overlay_output_frame", "_route_frame",
                 "_split_frame", "_route_specs", "_route_source_frame",
                 "_split_route_frame", "_make_output_snapshot", "_preview_thumb_side",
                 "_render_engine_frame_sids"):
        setattr(host, name, MethodType(getattr(AutoVJEngine, name), host))
    host._clear_canvas = lambda cv: AutoVJEngine._clear_canvas(host, cv)
    host._route_heartbeat = lambda now: None
    return host, frames


def test_overlay_targets_and_sources():
    cfg = make_plan()
    assert om.overlay_target_id(cfg["screens"][2]) == "a"
    assert om.overlaid_ids(cfg) == {"c"}
    assert [s["id"] for s in om.overlay_screens(cfg, "a")] == ["c"]
    assert om.overlay_screens(cfg, "b") == []
    assert set(om.overlay_targets(cfg)) == {"a"}
    # target needed => overlay source is rendered
    needed = om.consumed_sources(cfg, shown=(), preview="", thumbnails=False)
    assert {"a", "c"} <= needed
    # split B still needs raw A
    needed_b = om.consumed_sources(cfg, shown=("b",), preview="", thumbnails=False)
    assert "a" in needed_b


def test_overlay_validation_and_cleanup():
    cfg = make_plan()
    cfg["screens"][2]["overlay"]["to"] = "b"           # split can host overlays
    om.prune_overlays(cfg)
    assert cfg["screens"][2]["overlay"]["to"] == "b"

    cfg = make_plan()
    cfg["screens"][2]["overlay"]["to"] = "c"           # self target
    om.prune_overlays(cfg)
    assert "overlay" not in cfg["screens"][2]

    # target deleted -> overlay screen falls back to a normal independent output
    cfg = make_plan()
    cfg["screens"][2]["overlay"]["to"] = "missing"
    om.prune_overlays(cfg)
    assert "overlay" not in cfg["screens"][2]
    assert om.overlaid_ids(cfg) == set()


def test_overlay_composition_and_split_stays_raw():
    cfg = make_plan()
    host, frames = host_for(cfg)
    out = AutoVJEngine._overlay_output_frame(host, cfg, "a", frames["a"])
    assert out is not frames["a"]
    assert QColor(out.pixelColor(16, 8)) == QColor(0, 0, 255)
    # raw main frame is untouched
    assert QColor(frames["a"].pixelColor(16, 8)) == QColor(255, 0, 0)
    # B split crops raw A => still red
    split = AutoVJEngine._route_frame(host, cfg, "b", "split")
    assert QColor(split.pixelColor(16, 8)) == QColor(255, 0, 0)


def test_overlay_geometry_opacity_and_partial_alpha():
    cfg = make_plan()
    cfg["screens"][2]["overlay"].update(x=8, y=4, w=8, h=8)
    host, frames = host_for(cfg)
    frames["c"] = alpha_img(QColor(0, 0, 255, 128))
    host._screen_canvases["c"] = frames["c"]
    out = AutoVJEngine._overlay_output_frame(host, cfg, "a", frames["a"])
    assert QColor(out.pixelColor(1, 1)) == QColor(255, 0, 0)
    c = out.pixelColor(10, 6)
    assert c.blue() > 100 and c.red() < 200
    # opacity 0 -> nothing drawn
    cfg["screens"][2]["overlay"]["opacity"] = 0
    host._overlay_cache = {}
    assert AutoVJEngine._overlay_output_frame(host, cfg, "a", frames["a"]) is frames["a"]


def quad_img():
    im = QImage(32, 16, QImage.Format_RGB32)
    p = QPainter(im)
    p.fillRect(0, 0, 16, 8, QColor(255, 0, 0))
    p.fillRect(16, 0, 16, 8, QColor(0, 255, 0))
    p.fillRect(0, 8, 16, 8, QColor(0, 0, 255))
    p.fillRect(16, 8, 16, 8, QColor(255, 255, 0))
    p.end()
    return im


def _render_style(style):
    cfg = make_plan()
    cfg["screens"][2]["overlay"] = dict({"to": "a"}, **style)
    host, frames = host_for(cfg)
    frames["c"] = quad_img()
    host._screen_canvases["c"] = frames["c"]
    host._overlay_cache = {}
    out = AutoVJEngine._overlay_output_frame(host, cfg, "a", frames["a"])
    return out


def _corners(out):
    return [QColor(out.pixelColor(x, y)).getRgb()[:3]
            for x, y in ((4, 4), (28, 4), (4, 12), (28, 12))]


def test_overlay_size_wh_and_rotation_crop_mirror_opacity():
    # W/H resize only the overlay rect; zero dimension falls back to source size.
    out = _render_style({"x": 8, "y": 4, "w": 8, "h": 4, "opacity": 100})
    assert QColor(out.pixelColor(10, 6)) == QColor(0, 0, 255)
    assert QColor(out.pixelColor(20, 10)) == QColor(255, 0, 0)
    out = _render_style({"x": 8, "y": 2, "w": 8, "h": 0, "opacity": 100})
    assert QColor(out.pixelColor(10, 12)) == QColor(0, 0, 255)
    assert QColor(out.pixelColor(18, 10)) == QColor(255, 0, 0)
    out = _render_style({"x": 8, "y": 4, "w": 0, "h": 4, "opacity": 100})
    assert QColor(out.pixelColor(30, 5)) == QColor(0, 255, 0)
    assert QColor(out.pixelColor(30, 10)) == QColor(255, 0, 0)
    # Transforms.
    assert _corners(_render_style({"opacity": 100})) == [
        (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
    assert _corners(_render_style({"opacity": 100, "flip_x": True})) == [
        (0, 255, 0), (255, 0, 0), (255, 255, 0), (0, 0, 255)]
    assert _corners(_render_style({"opacity": 100, "flip_y": True})) == [
        (0, 0, 255), (255, 255, 0), (255, 0, 0), (0, 255, 0)]
    assert _corners(_render_style({"opacity": 100, "rotate": 180})) == [
        (255, 255, 0), (0, 0, 255), (0, 255, 0), (255, 0, 0)]
    assert _corners(_render_style({"opacity": 100, "crop": [50, 0, 0, 0]})) == [
        (0, 255, 0), (0, 255, 0), (255, 255, 0), (255, 255, 0)]
    assert _corners(_render_style({"opacity": 100, "crop": [0, 0, 50, 0]})) == [
        (255, 0, 0), (255, 0, 0), (0, 0, 255), (0, 0, 255)]
    assert _corners(_render_style({"opacity": 100, "crop": [0, 50, 0, 0]})) == [
        (0, 0, 255), (255, 255, 0), (0, 0, 255), (255, 255, 0)]
    assert _corners(_render_style({"opacity": 100, "crop": [0, 0, 0, 50]})) == [
        (255, 0, 0), (0, 255, 0), (255, 0, 0), (0, 255, 0)]
    # Opacity blend over red base.
    out = _render_style({"opacity": 50})
    c = QColor(out.pixelColor(28, 4))   # green source over red base -> blended
    assert 100 <= c.red() <= 155 and 100 <= c.green() <= 155 and c.blue() < 30
    # z order: larger z draws later / on top.
    cfg = make_plan()
    d = {"id": "d", "name": "D", "type": "independent", "width": 32, "height": 16,
         "spout": False, "ndi": False, "include": True, "layers": ["l1"],
         "overlay": {"to": "a", "x": 0, "y": 0, "w": 0, "h": 0, "opacity": 100, "z": 0}}
    cfg["screens"].append(d)
    cfg["screens"][2]["overlay"]["z"] = 5
    host, frames = host_for(cfg)
    frames["d"] = img(QColor(0, 255, 0))
    host._screen_canvases["d"] = frames["d"]
    host._overlay_cache = {}
    out = AutoVJEngine._overlay_output_frame(host, cfg, "a", frames["a"])
    assert QColor(out.pixelColor(16, 8)) == QColor(0, 0, 255)   # C z=5 on top
    cfg["screens"][2]["overlay"]["z"] = -1
    host._overlay_cache = {}
    out = AutoVJEngine._overlay_output_frame(host, cfg, "a", frames["a"])
    assert QColor(out.pixelColor(16, 8)) == QColor(0, 255, 0)   # D z=0 on top


def test_overlay_rotation_90_270_swaps_footprint_without_stretch():
    cfg = make_plan()
    cfg["screens"][0]["width"] = 32
    cfg["screens"][0]["height"] = 32
    host, frames = host_for(cfg)
    frames["a"] = img(QColor(255, 0, 0), 32, 32)
    host.canvas = frames["a"]
    frames["c"] = quad_img()
    host._screen_canvases["c"] = frames["c"]
    for angle, expected in (
        (90, {(4, 4): (0, 0, 255), (12, 4): (255, 0, 0),
              (4, 28): (255, 255, 0), (12, 28): (0, 255, 0)}),
        (270, {(4, 4): (0, 255, 0), (12, 4): (255, 255, 0),
               (4, 28): (255, 0, 0), (12, 28): (0, 0, 255)}),
    ):
        cfg["screens"][2]["overlay"] = {
            "to": "a", "x": 0, "y": 0, "w": 0, "h": 0, "opacity": 100,
            "rotate": angle}
        host._overlay_cache = {}
        out = AutoVJEngine._overlay_output_frame(host, cfg, "a", frames["a"])
        for (px, py), col in expected.items():
            assert QColor(out.pixelColor(px, py)).getRgb()[:3] == col
        # Footprint is portrait 16x32 anchored at (0,0), not stretched across 32x32.
        assert QColor(out.pixelColor(20, 16)) == QColor(255, 0, 0)
    # 180 keeps 32x16 footprint anchored at (0,0); outside footprint stays base.
    cfg["screens"][0]["height"] = 16
    host.canvas = frames["a"] = img(QColor(255, 0, 0), 32, 16)
    cfg["screens"][2]["overlay"]["rotate"] = 180
    host._overlay_cache = {}
    out = AutoVJEngine._overlay_output_frame(host, cfg, "a", frames["a"])
    assert _corners(out) == [(255, 255, 0), (0, 0, 255), (0, 255, 0), (255, 0, 0)]


def test_mapping_display_rect_swaps_footprint_for_90_270():
    import output_studio as studio
    cfg = make_plan()
    s = cfg["screens"][0]
    s["mapping"] = {"size": [32, 16], "rotate": 90}
    s["layout"] = [5, 7]
    assert studio.mapping_display_rect(cfg, s) == (5, 7, 16, 32)
    s["mapping"]["rotate"] = 180
    assert studio.mapping_display_rect(cfg, s) == (5, 7, 32, 16)
    s["mapping"]["rotate"] = 270
    assert studio.mapping_display_rect(cfg, s) == (5, 7, 16, 32)


def test_covered_gui_keeps_overlay_and_split_sources_rendered():
    cfg = make_plan()
    cfg["screens"][0]["spout"] = False   # main has no own output, shown by display route
    cfg["screens"][2]["spout"] = False   # overlay source has no own output
    host = SimpleNamespace(_gui_covered=True, _single_out_full=False,
                           _out_cfg=cfg, _display_route_ids={"a"})
    hidden = AutoVJEngine._hidden_screen_ids(host)
    assert "a" not in hidden and "c" not in hidden
    # Split screen shown as an output keeps its source rendered; split target
    # keeps its own overlay source rendered too.
    logo = {"id": "logo", "name": "logo", "type": "split", "source_id": "a",
            "width": 32, "height": 16, "uv": [0.0, 0.0, 1.0, 1.0],
            "spout": True, "ndi": False, "include": True, "layers": None}
    cfg["screens"].append(logo)
    logo["overlay"] = {"to": "a"}
    cfg["screens"][2]["overlay"] = {"to": "logo"}
    cfg["screens"][2]["spout"] = False
    cfg["screens"][0]["spout"] = False
    cfg["screens"][0]["display"] = -2
    host2 = SimpleNamespace(_gui_covered=True, _single_out_full=False,
                            _out_cfg=cfg, _display_route_ids=set())
    hidden2 = AutoVJEngine._hidden_screen_ids(host2)
    # logo has Spout output; its overlay source C and split source A must stay.
    assert not ({"a", "c", "logo"} & hidden2)


def test_render_capture_includes_source_of_split_used_only_as_overlay_source():
    cfg = make_plan()
    cfg["screens"][2]["overlay"] = {"to": "a"}   # C still overlays main
    d = {"id": "d", "name": "D", "type": "independent", "width": 32, "height": 16,
         "spout": False, "ndi": False, "include": True, "display": 0, "layers": ["l1"]}
    cfg["screens"].append(d)
    logo = {"id": "logo", "name": "logo", "type": "split", "source_id": "d",
            "width": 32, "height": 16, "uv": [0.0, 0.0, 1.0, 1.0],
            "spout": False, "ndi": False, "include": True, "layers": None,
            "overlay": {"to": "a"}}
    cfg["screens"].append(logo)
    host = SimpleNamespace(
        _out_cfg=cfg, _render_active=True, _stage_spout_sids=set(),
        _render_job_sids=set(), _display_route_ids=set(),
        _route_thumb_consumers=False)
    need = AutoVJEngine._render_engine_frame_sids(
        host, AutoVJEngine._route_specs(host))
    # logo is an overlay source only; its split source D must be captured too.
    assert "logo" in need and "d" in need


def test_split_screen_can_host_and_source_overlays():
    cfg = make_plan()
    logo = {"id": "logo", "name": "logo", "type": "split", "source_id": "a",
            "width": 32, "height": 16, "uv": [0.0, 0.0, 1.0, 1.0],
            "spout": False, "ndi": False, "include": True, "layers": None}
    cfg["screens"].append(logo)
    # C overlays onto split logo: logo output = red crop + blue overlay.
    cfg["screens"][2]["overlay"] = {"to": "logo", "x": 0, "y": 0, "w": 0, "h": 0,
                                    "opacity": 100}
    assert [s["id"] for s in om.overlay_screens(cfg, "logo")] == ["c"]
    host, frames = host_for(cfg)
    host._split_cache = {}
    host._render_active = False
    logo_raw = AutoVJEngine._route_frame(host, cfg, "logo", "split")
    assert logo_raw is not None and QColor(logo_raw.pixelColor(16, 8)) == QColor(255, 0, 0)
    host._overlay_cache = {}
    logo_out = AutoVJEngine._overlay_output_frame(host, cfg, "logo", logo_raw)
    assert QColor(logo_out.pixelColor(16, 8)) == QColor(0, 0, 255)
    # Raw main/split semantics stay: main target unaffected, split crop stays raw.
    assert QColor(frames["a"].pixelColor(16, 8)) == QColor(255, 0, 0)
    # A split screen can itself be an overlay source on another target.
    cfg2 = make_plan()
    cfg2["screens"][2].pop("overlay", None)   # C no longer overlays anything
    logo2 = dict(logo)
    logo2["id"] = "logo2"
    cfg2["screens"].append(logo2)
    logo2["overlay"] = {"to": "c", "x": 0, "y": 0, "w": 0, "h": 0, "opacity": 100}
    assert [s["id"] for s in om.overlay_screens(cfg2, "c")] == ["logo2"]
    # Split logo2 (red crop of A) overlays target C (blue) => C output becomes red.
    host2, frames2 = host_for(cfg2)
    host2._split_cache = {}
    out_c = AutoVJEngine._overlay_output_frame(host2, cfg2, "c", frames2["c"])
    assert QColor(out_c.pixelColor(16, 8)) == QColor(255, 0, 0)
    # consumed_sources must include an overlay source when the split target is shown.
    needed = om.consumed_sources(cfg, shown=("logo",), preview="", thumbnails=False)
    assert "a" in needed and "c" in needed


def test_render_preview_split_target_gets_composed_display_thumb_and_raw(monkeypatch):
    monkeypatch.setattr(engine, "_output_health_write", lambda line: None)
    cfg = make_plan()
    logo = {"id": "logo", "name": "logo", "type": "split", "source_id": "a",
            "width": 32, "height": 16, "uv": [0.0, 0.0, 1.0, 1.0],
            "spout": False, "ndi": False, "include": True, "layers": None}
    cfg["screens"].append(logo)
    cfg["screens"][2]["overlay"] = {"to": "logo", "x": 0, "y": 0, "w": 0, "h": 0,
                                    "opacity": 100}
    host, frames = host_for(cfg)

    class _Cli:
        def poll_thumbs(self):
            return {"a": img(QColor(255, 0, 0)), "c": img(QColor(0, 0, 255))}

        def poll_route_frames(self, pooled=False):
            return dict(frames)

        def poll_preview(self):
            return img(QColor(255, 0, 0))

    host._render_active = True
    host._render_client = None
    host._render_clients = {"a": _Cli(), "c": _Cli()}
    host._split_cache = {}
    host._single_out_full = False
    host._display_route_ids = {"logo"}
    host._route_thumb_consumers = True
    host._gui_covered = False
    host._route_thumbs = {}
    host._route_raw_thumbs = {}
    host._route_thumb_rev = 0
    host._latest_output_frame = None
    host._preview_res = 1.0
    host._render_route_frames = {}
    host._display_frames = {}
    host._frame_seq = 0
    host.frame_ready = SimpleNamespace(emit=lambda *_: None)
    host._thumb_gate = True
    host._publish_gui_frame = lambda frame, **k: True
    host._out_snap_token = 1
    host._overlay_cache = {}
    host._overlay_pools = {}
    AutoVJEngine._publish_render_preview(host, emit_preview=False)
    assert QColor(host._display_frames["logo"].pixelColor(16, 8)) == QColor(0, 0, 255)
    assert QColor(host._route_thumbs["logo"].pixelColor(16, 8)) == QColor(0, 0, 255)
    assert QColor(host._route_raw_thumbs["logo"].pixelColor(16, 8)) == QColor(255, 0, 0)
    # Main raw thumb remains untouched; target main is not overlaid by C now.
    assert QColor(host._route_thumbs["a"].pixelColor(16, 8)) == QColor(255, 0, 0)


def test_overlay_include_false_excludes_from_output_and_targets():
    cfg = make_plan()
    cfg["screens"][2]["include"] = False
    assert om.overlay_screens(cfg, "a") == []
    assert om.overlay_targets(cfg) == {}
    assert "c" not in om.consumed_sources(cfg, shown=(), preview="", thumbnails=False)
    host, frames = host_for(cfg)
    assert AutoVJEngine._overlay_output_frame(host, cfg, "a", frames["a"]) is frames["a"]


def test_route_specs_include_overlay_source_and_capture_needs():
    cfg = make_plan()
    host, _ = host_for(cfg)
    # Overlay sources keep their own output route too.
    assert [s[0] for s in AutoVJEngine._route_specs(host)] == ["a", "b", "c"]
    need = AutoVJEngine._render_engine_frame_sids(host, AutoVJEngine._route_specs(host))
    assert {"a", "c"} <= set(need)


def test_all_editable_screens_can_overlay_and_be_overlaid_with_chains():
    cfg = make_plan()
    d = {"id": "d", "name": "D", "type": "independent", "width": 32, "height": 16,
         "spout": False, "ndi": False, "include": True, "layers": ["l1"]}
    cfg["screens"].append(d)
    # main A overlays independent D; independent C overlays main A -> chain C -> A -> D
    cfg["screens"][0]["overlay"] = {"to": "d", "x": 0, "y": 0, "w": 0, "h": 0, "opacity": 100}
    assert om.overlay_target_id(cfg["screens"][0]) == "d"
    assert [s["id"] for s in om.overlay_screens(cfg, "d")] == ["a"]
    assert [s["id"] for s in om.overlay_screens(cfg, "a")] == ["c"]
    assert set(om.overlay_targets(cfg)) == {"a", "d"}
    # Explicit D -> C would close the loop and is rejected.
    assert om.overlay_would_cycle(cfg, "d", "c") is True
    d["overlay"] = {"to": "c", "x": 0, "y": 0, "w": 0, "h": 0, "opacity": 100}
    om.prune_overlays(cfg)
    assert not any(om.overlay_would_cycle(cfg, s["id"], om.overlay_target_id(s))
                   for s in cfg["screens"] if om.overlay_target_id(s))
    assert "overlay" not in cfg["screens"][0] or "overlay" not in d


def test_overlay_chain_composes_source_output_recursively():
    cfg = make_plan()
    e = {"id": "e", "name": "E", "type": "independent", "width": 32, "height": 16,
         "spout": False, "ndi": False, "include": True, "layers": ["l1"],
         "overlay": {"to": "c", "x": 0, "y": 0, "w": 16, "h": 16, "opacity": 100}}
    cfg["screens"].append(e)
    host, frames = host_for(cfg)
    frames["e"] = alpha_img(QColor(0, 255, 0))
    host._screen_canvases["e"] = frames["e"]
    out = AutoVJEngine._overlay_output_frame(host, cfg, "a", frames["a"])
    assert QColor(out.pixelColor(8, 8)) == QColor(0, 255, 0)
    assert QColor(out.pixelColor(24, 8)) == QColor(0, 0, 255)


def test_overlay_cache_is_scoped_to_one_tick():
    cfg = make_plan()
    host, frames = host_for(cfg)
    host._out_snap_token = object()
    first = AutoVJEngine._overlay_output_frame(host, cfg, "a", frames["a"])
    same = AutoVJEngine._overlay_output_frame(host, cfg, "a", frames["a"])
    assert same is first
    host._out_snap_token = object()
    nxt = AutoVJEngine._overlay_output_frame(host, cfg, "a", frames["a"])
    assert nxt is not first


def test_send_multi_routes_composes_target_and_keeps_split_raw():
    cfg = make_plan()
    cfg["screens"][1]["uv"] = [0.0, 0.0, 1.0, 1.0]
    host, frames = host_for(cfg)
    main_sp, split_sp = [], []

    class _Spout:
        def __init__(self, sink):
            self.sink = sink

        def is_dead(self):
            return False

        def last_error(self):
            return None

        def send_image(self, snap):
            self.sink.append(snap.copy())
            return True

    host.running = True
    host._render_active = True
    host._render_clients = {}
    host._route_state = {}
    host._stage_spout_sids = set()
    host._rate_spout = 0
    host._route_senders = {"a": {"spout": _Spout(main_sp)},
                           "b": {"spout": _Spout(split_sp)}}
    host._overlay_cache = {}
    host._overlay_pools = {}
    host._route_fail = lambda *a, **k: None
    AutoVJEngine._send_multi_routes(host)
    assert len(main_sp) == 1 and len(split_sp) == 1
    assert QColor(main_sp[0].pixelColor(16, 8)) == QColor(0, 0, 255)
    assert QColor(split_sp[0].pixelColor(16, 8)) == QColor(255, 0, 0)


def test_publish_render_preview_overrides_target_thumb_and_display(monkeypatch):
    monkeypatch.setattr(engine, "_output_health_write", lambda line: None)
    cfg = make_plan()
    host, frames = host_for(cfg)

    class _Cli:
        def poll_thumbs(self):
            return {"a": img(QColor(0, 255, 0), 32, 16)}

        def poll_route_frames(self, pooled=False):
            return dict(frames)

        def poll_preview(self):
            return img(QColor(0, 255, 0), 32, 16)

    host._render_client = None
    host._render_clients = {"a": _Cli(), "c": _Cli()}
    host._single_out_full = False
    host._display_route_ids = {"a"}
    host._route_thumb_consumers = True
    host._gui_covered = False
    host._route_thumbs = {}
    host._route_thumb_rev = 0
    host._latest_output_frame = None
    host._preview_res = 1.0
    host._render_route_frames = {}
    host._display_frames = {}
    host._frame_seq = 0
    host.frame_ready = SimpleNamespace(emit=lambda *_: None)
    host._thumb_gate = True
    host._publish_gui_frame = lambda frame, **k: True
    host._out_snap_token = 1
    AutoVJEngine._publish_render_preview(host, emit_preview=False)
    assert QColor(host._display_frames["a"].pixelColor(16, 8)) == QColor(0, 0, 255)
    assert QColor(host._route_thumbs["a"].pixelColor(16, 8)) == QColor(0, 0, 255)
    # 下一 tick 未到缩略图节流点：子进程继续回报裸帧缩略图，不能把目标屏
    # 卡片刷回未叠加画面（否则预览只剩叠加区域在闪）。
    host._out_snap_token = 2
    host._thumb_gate = False
    AutoVJEngine._publish_render_preview(host, emit_preview=False)
    assert QColor(host._route_thumbs["a"].pixelColor(16, 8)) == QColor(0, 0, 255)
