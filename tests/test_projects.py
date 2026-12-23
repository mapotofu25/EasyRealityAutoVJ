from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch
import zipfile

from support import scratch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from project_store import ProjectSession, ProjectConflict, read_project, write_project
from project_transfer import export_package, prepare_import, inspect_package, MissingDependencies


class ProjectTests(unittest.TestCase):
    def test_imported_only_recognition_and_external_and_embedded_cue_media(self):
        with scratch() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            import imported_lib
            with closing(imported_lib.open_meta(str(source))) as db, db:
                imported_lib.add_song(db, 555, {"file_name": "absent.flac", "fp_id": "fp2-imported",
                    "file_md5": "md5-imported", "sections_auto": False, "manual": {"bpm_manual": 125},
                    "sections": [{"t0": 1, "t1": 2}], "build_up": [{"start": 1}]}, "")
            with closing(sqlite3.connect(source / "fingerprints.db")) as db, db:
                db.execute("CREATE TABLE fingerprints(hash TEXT,song_id INTEGER,offset INTEGER)")
                db.executemany("INSERT INTO fingerprints VALUES (?,?,?)", [("imported",555,12),("cue",666,24)])
                db.execute("PRAGMA user_version=2")
            media = source / "clip.mov"
            media.write_bytes(b"cue external media")
            content = {"format_version": 1, "media": [{"clip_id": "c1", "name": "clip.mov"}], "tracks": []}
            plain = source / "external.json"
            plain.write_text(json.dumps(content), encoding="utf-8")
            packed = source / "embedded.ercue"
            with zipfile.ZipFile(packed,"w") as z:
                z.writestr("cuesheet.json",json.dumps(content))
                z.writestr("media/clip.mov",b"cue embedded media")
            state = {"cue": {"sheets": [{"path":str(plain)}, {"path":str(packed)}],
                     "fp_songs": {"fp2-cue": {"song_id":666, "title":"no audio"}}}}
            session = ProjectSession(source,state)
            package = root / "show.eravjpack"
            export_package(state,source,session.document,package,mode="collect",scratch=root/"export")
            result = prepare_import(package,root/"receiver",{},root/"imported",scratch=root/"staged")
            imported = result["state"]
            import cuesheet
            for entry, expected in zip(imported["cue"]["sheets"],(b"cue external media",b"cue embedded media")):
                path = entry["path"]
                _, info = cuesheet.load(path,media_overrides=imported["cue"]["media_overrides"][path])
                self.assertEqual(Path(info["present_media"]["c1"]).read_bytes(),expected)
            with closing(imported_lib.open_meta(str(Path(result["generation"])/"library"))) as db:
                row=db.execute("SELECT fp_id,file_md5,sections_auto,manual,sections,build_up FROM songs WHERE song_id=555").fetchone()
                self.assertEqual(row[:3],("fp2-imported","md5-imported",0))
                self.assertEqual(json.loads(row[3]),{"bpm_manual":125})
                self.assertEqual(json.loads(row[4]),[{"t0":1,"t1":2}])
            self.assertEqual(imported["cue"]["fp_songs"]["fp2-cue"]["song_id"],666)
            # A second import against the first staged generation reuses identities.
            again = prepare_import(package,Path(result["generation"]),imported,root/"again",scratch=root/"again-stage")
            self.assertEqual(again["state"]["cue"]["fp_songs"]["fp2-cue"]["song_id"],666)
            with closing(imported_lib.open_meta(str(Path(again["generation"])/"library"))) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM songs").fetchone()[0],2)

    def test_missing_fingerprints_require_explicit_incomplete_export(self):
        with scratch() as directory:
            root = Path(directory)
            state = {"cue": {"fp_songs": {"missing": {"song_id": 42, "title": "recognition only"}}}}
            project = ProjectSession(root,state)
            with self.assertRaises(MissingDependencies) as raised:
                export_package(state,root,project.document,root/"ref.eravjpack",mode="reference",scratch=root/"stage")
            self.assertEqual(raised.exception.missing[0]["reason"],"fingerprints-not-found")
            manifest = export_package(state,root,project.document,root/"partial.eravjpack",mode="reference",
                                      scratch=root/"stage2",allow_incomplete=True)
            self.assertFalse(manifest["complete"])
            with self.assertRaises(MissingDependencies):
                prepare_import(root/"partial.eravjpack",root/"receiver",{},root/"out",scratch=root/"stage3")

    def test_nested_cue_json_is_bounded_and_names_are_unambiguous(self):
        from project_cues import read_cue_document
        with scratch() as directory:
            root = Path(directory)
            bad = root/"duplicate.ercue"
            with zipfile.ZipFile(bad,"w") as archive:
                archive.writestr("cuesheet.json","{}")
                archive.writestr("media/clip.mov",b"first")
                archive.writestr("media/CLIP.mov",b"second")
            with self.assertRaises(ValueError):
                read_cue_document(bad)
            raw = root/"large.json"
            raw.write_bytes(b'{"large":"oversize"}')
            with patch("project_transfer.MAX_JSON",8),self.assertRaises(ValueError):
                read_cue_document(raw)

    def test_independent_projects_devices_and_stale_writer(self):
        with scratch() as directory:
            root = Path(directory)
            state = {"audio": {"device": "mine"}, "library": ["F:/a.mov"],
                     "clip_score": {"F:/a.mov": .8}, "clip_roles": {"F:/a.mov": {"fg": True}},
                     "output": {"configs": [{"screens": [{"display": 3, "name": "stage"}]}]}}
            session = ProjectSession(root, state)
            default_id = session.document["id"]
            clone = root / "another.eravjproject"
            session.save_as(state, clone)
            self.assertNotEqual(default_id, session.document["id"])
            document = read_project(clone)
            document["project"]["library"] = ["F:/other.mov"]
            write_project(clone, document["project"], previous=document)
            state["library"] = []
            with self.assertRaises(ProjectConflict):
                session.save(state)
            restored = session.activate(state, session.default_path)
            self.assertEqual(restored["library"], ["F:/a.mov"])
            self.assertEqual(restored["audio"]["device"], "mine")
            self.assertEqual(restored["output"]["configs"][0]["screens"][0]["display"], -2)

    def test_collected_and_reference_packages_with_id_collision_and_missing(self):
        with scratch() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            a, b = source / "a", source / "b"
            a.mkdir(); b.mkdir()
            clip_a, clip_b = a / "同名.mov", b / "同名.mov"
            clip_a.write_bytes(b"first"); clip_b.write_bytes(b"second")
            song = source / "song.flac"
            song.write_bytes(b"no audio decode")
            state = {"audio": {"device": "source"}, "library": [str(clip_a), str(clip_b)],
                     "clip_scanned": {str(clip_a): True}, "clip_tags": {str(clip_a): ["tag"]},
                     "clip_scan_version": {str(clip_a): "1.7"},
                     "clip_score": {str(clip_a): .8}, "dyn_tag_ver": 9,
                     "clip_roles": {str(clip_a): {"fg": True}}, "music_library": [str(song)],
                     "music_meta": {str(song): {"song_id": 123, "title": "test", "scan_version": "1.6", "grid_manual": {"bpm": 120},
                                               "build_ups": [{"start": 1,"beats": 8}]}},
                     "layers": [{"clips": [str(clip_a),str(clip_b)]}]}
            session = ProjectSession(source, state)
            with closing(sqlite3.connect(source / "fingerprints.db")) as db, db:
                db.execute("CREATE TABLE fingerprints(hash TEXT,song_id INTEGER,offset INTEGER)")
                db.execute("INSERT INTO fingerprints VALUES ('0123456789abcdef0123',123,12)")
                db.execute("PRAGMA user_version=2")
            receiving = root / "receiving"
            (receiving / "library").mkdir(parents=True)
            with closing(sqlite3.connect(receiving / "library/fingerprints.db")) as db, db:
                db.execute("CREATE TABLE fingerprints(hash TEXT,song_id INTEGER,offset INTEGER)")
                db.execute("INSERT INTO fingerprints VALUES ('unrelated',123,99)")
                db.execute("PRAGMA user_version=2")
            package = root / "show.eravjpack"
            manifest = export_package(state, source, session.document, package, mode="collect", scratch=root / "export")
            self.assertTrue(manifest["complete"])
            target = {"audio": {"device": "receiver"}, "music_meta": {"X:/unrelated.flac": {"song_id": 123}}}
            result = prepare_import(package, receiving, target, root / "collected", scratch=root / "import")
            imported = result["state"]
            self.assertEqual(imported["audio"]["device"], "receiver")
            self.assertEqual([Path(p).read_bytes() for p in imported["library"]], [b"first", b"second"])
            new_song = imported["music_library"][0]
            self.assertEqual(imported["clip_scan_version"][imported["library"][0]], "1.7")
            self.assertEqual(imported["music_meta"][new_song]["scan_version"], "1.6")
            new_id = imported["music_meta"][new_song]["song_id"]
            self.assertNotEqual(new_id, 123)
            self.assertEqual(imported["music_meta"][new_song]["build_ups"], [{"start": 1,"beats": 8}])
            with closing(sqlite3.connect(Path(result["generation"]) / "library/fingerprints.db")) as db:
                self.assertEqual(db.execute("SELECT hash FROM fingerprints WHERE song_id=123").fetchone()[0], "unrelated")
                self.assertEqual(db.execute("SELECT offset FROM fingerprints WHERE song_id=?", (new_id,)).fetchone()[0],12)
            # A failed commit never changes the receiving generation, and rollback is reversible.
            from data_migration import migrate_data
            from data_operations import commit_import, restore_previous
            from state_store import StateStore
            machine = root / "machine"
            layout = migrate_data(machine)
            pointer = machine / "layout.json"
            original = pointer.read_bytes()
            import data_operations
            atomic = data_operations.atomic_write_json
            def fail_switch(path, value):
                if path == pointer:
                    raise OSError("injected interrupted commit")
                return atomic(path, value)
            with patch("data_operations.atomic_write_json", side_effect=fail_switch):
                with self.assertRaises(OSError):
                    commit_import(machine, result)
            self.assertEqual(pointer.read_bytes(), original)
            committed = commit_import(machine, result, latest_state={"audio": {"device": "latest"}})
            self.assertEqual(StateStore(machine / committed["active"]).load()["audio"]["device"], "latest")
            self.assertEqual(restore_previous(machine)["active"], layout["active"])
            self.assertEqual(restore_previous(machine)["active"], committed["active"])
            ref = root / "ref.eravjpack"
            export_package(state, source, session.document, ref, mode="reference", scratch=root / "ref-export")
            reference = prepare_import(ref, receiving, target, root / "reference", scratch=root / "ref-import")
            self.assertEqual(reference["state"]["library"], state["library"])
            clip_a.unlink()
            with self.assertRaises(MissingDependencies):
                export_package(state, source, session.document, package, mode="collect", scratch=root / "missing-export")
            old = package.read_bytes()
            with self.assertRaises(InterruptedError):
                export_package(state, source, session.document, package, mode="collect", scratch=root / "cancel-export",
                               allow_incomplete=True, cancelled=lambda: True)
            self.assertEqual(package.read_bytes(), old)
            partial = export_package(state, source, session.document, root / "partial.eravjpack", mode="collect",
                                     scratch=root / "partial-export", allow_incomplete=True)
            self.assertFalse(partial["complete"])

    def test_path_traversal_and_case_collisions_refused(self):
        with scratch() as directory:
            root = Path(directory)
            for index, names in enumerate((["../escape"], ["A", "a"], ["CON.txt"], ["a:bad"])):
                path = root / f"bad-{index}.eravjpack"
                with zipfile.ZipFile(path, "w") as archive:
                    for name in names:
                        archive.writestr(name, b"bad")
                with self.assertRaises(ValueError):
                    inspect_package(path)
