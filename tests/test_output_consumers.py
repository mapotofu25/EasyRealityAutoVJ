from types import SimpleNamespace

import output_model
from engine import AutoVJEngine


def plan():
    return {"screens": [{"id": "main", "type": "main", "layers": ["shared", "a"]},
                        {"id": "side", "type": "independent", "layers": ["shared", "b"]},
                        {"id": "copy", "type": "split", "source_id": "side"}]}


def test_unwatched_sources_are_skipped_but_visible_copy_keeps_source():
    cfg = plan()
    assert output_model.consumed_sources(cfg) == {"main"}
    for kwargs in ({"shown": ["side"]}, {"preview": "copy"}, {"thumbnails": True}):
        assert output_model.consumed_sources(cfg, **kwargs) == {"main", "side"}
    cfg["screens"][2]["ndi"] = True
    assert output_model.consumed_sources(cfg) == {"main", "side"}


def test_hidden_source_does_not_suspend_layers_shared_with_visible_screen():
    host = SimpleNamespace(_out_cfg=plan(), _hidden_sids={"side"},
        layers=[SimpleNamespace(lid=lid) for lid in ["a", "b", "shared"]])
    host._consumed_sources = lambda: AutoVJEngine._consumed_sources(host)
    assert AutoVJEngine._output_layer_ids(host) == {"a", "shared"}
    host._hidden_sids.clear()
    host._preview_route_id = "copy"
    assert AutoVJEngine._output_layer_ids(host) == {"a", "b", "shared"}


def test_start_restores_decoder_cap_before_next_render_tick(monkeypatch):
    import media_manager
    monkeypatch.setattr(media_manager, "DECODE_FPS_CAP", 15)
    host = SimpleNamespace()
    AutoVJEngine.resume_after_vj_start(host)
    assert media_manager.DECODE_FPS_CAP == 0
    assert host._dec_cap_pub == 0
