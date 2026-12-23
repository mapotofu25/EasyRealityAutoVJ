import json
from pathlib import Path
import runpy
import pytest
from project_store import FORMAT, ProjectSession, ProjectConflict, read_project


def test_architecture_contract():
    runpy.run_path(str(Path(__file__).resolve().parents[1]/"tools/check_architecture.py"))["check"]()


@pytest.mark.parametrize("version", [None, 0])
def test_upgrade_copy_reopen(tmp_path, version):
    path = tmp_path/"usb.eravjproject"
    doc = {"format": FORMAT, "revision":"old", "id":"portable", "project":{
        "layers":[], "build_up":False, "custom":{"gain":0}}, "unknown":42}
    if version is not None:
        doc["schema_version"] = version
    path.write_text(json.dumps(doc))
    before = path.read_bytes()
    for i in range(3):
        state = {"_active_project":{"path":str(path), "id":"portable"}}
        session = ProjectSession(tmp_path,state)
        assert session.path != path and session.document["unknown"] == 42
        assert state["custom"]["gain"] == i
        assert not state["build_up"] and state["layers"] == []
        state["custom"]["gain"] += 1
        session.save(state)
        assert path.read_bytes() == before


@pytest.mark.parametrize("version", [True, 2, -1, "1", None])
def test_no_unsafe_open(tmp_path, version):
    path = tmp_path/"show.eravjproject"
    doc = {"format":FORMAT,"revision":"abc","id":"x","project":{},"schema_version":version}
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError):
        read_project(path,allow_legacy=True)
    doc["schema_version"] = 1
    path.write_text(json.dumps(doc))
    with pytest.raises(ProjectConflict):
        ProjectSession(tmp_path,{"_active_project":{"path":str(path),"id":"wrong"}})
