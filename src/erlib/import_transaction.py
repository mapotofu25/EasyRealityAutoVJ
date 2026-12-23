"""Prepare imports away from live data, then commit both SQLite stores together."""
from contextlib import closing
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

from app_paths import storage_join
from atomic_io import exclusive_lock
import imported_lib as IL

LOG = logging.getLogger(__name__)


class ImportRecoveryError(RuntimeError):
    """Keep the staging directory if a filesystem prevents cover restoration."""


def import_staged(package, base_dir, import_fn, *, on_progress=None, clear_first=False, skip_sids=None):
    cache = Path(storage_join(base_dir, "cache")) / "imports"
    cache.mkdir(parents=True, exist_ok=True)
    with exclusive_lock(Path(storage_join(base_dir, "library-import.lock"))):
        stage = Path(tempfile.mkdtemp(prefix="erlib-", dir=cache)).resolve()
        if not stage.is_relative_to(cache.resolve()):
            raise ValueError("Import workspace escaped its cache")
        preserve = False
        try:
            stats = import_fn(package, str(stage), on_progress=on_progress, skip_sids=skip_sids)
            commit_stage(stage, base_dir, clear_first=clear_first,
                         preserve_build_up=stats.pop("_legacy_no_build_up", False))
            return stats
        except ImportRecoveryError:
            preserve = True
            LOG.exception("Import rollback requires recovery files in %s", stage)
            raise
        finally:
            if not preserve:
                shutil.rmtree(stage)


def commit_stage(stage, base_dir, *, clear_first=False, preserve_build_up=False):
    fingerprints = Path(storage_join(base_dir, "fingerprints.db"))
    covers = Path(IL.cover_dir(base_dir))
    covers.mkdir(parents=True, exist_ok=True)
    recovery = stage / "cover-recovery"
    recovery.mkdir()
    changes, installed = {}, []
    with closing(IL.open_meta(base_dir)) as db:
        db.execute("PRAGMA busy_timeout=2000")
        db.execute("ATTACH DATABASE ? AS recognition", (str(fingerprints),))
        db.execute("CREATE TABLE IF NOT EXISTS recognition.fingerprints(hash TEXT NOT NULL,song_id INTEGER NOT NULL,offset INTEGER NOT NULL)")
        db.execute("CREATE INDEX IF NOT EXISTS recognition.idx_hash ON fingerprints(hash)")
        db.execute("CREATE INDEX IF NOT EXISTS recognition.idx_song ON fingerprints(song_id)")
        db.commit()
        # These files belong to this import. Use native paths: ATTACH URI support
        # depends on how the caller's SQLite connection was opened on Windows.
        for name, path in (("incoming", IL.meta_db_path(str(stage))),
                           ("incoming_fp", storage_join(str(stage), "fingerprints.db"))):
            if not Path(path).is_file():
                raise FileNotFoundError(path)
            db.execute(f"ATTACH DATABASE ? AS {name}", (str(path),))
        columns = [row[1] for row in db.execute("PRAGMA incoming.table_info(songs)")]
        # Prepare rollback copies before replacing covers referenced by the old metadata.
        if clear_first:
            changes.update({path: None for path in covers.glob("*.jpg")})
        for sid, cover in db.execute("SELECT song_id,cover_path FROM incoming.songs"):
            changes[covers / f"{sid}.jpg"] = Path(cover) if cover else None
        backups = {}
        for index, target in enumerate(changes):
            if target.is_file():
                backup = recovery / str(index)
                shutil.copy2(target, backup)
                backups[target] = backup
        try:
            db.execute("BEGIN IMMEDIATE")
            if preserve_build_up:
                # Copy only manual markers for the same song ID, before any
                # clear/replace. Never carry over the previous scan version.
                db.execute("""
                    UPDATE incoming.songs AS staged
                    SET build_up = (SELECT old.build_up FROM main.songs AS old
                                    WHERE old.song_id = staged.song_id)
                    WHERE staged.song_id IN (SELECT song_id FROM main.songs)
                """)
            if clear_first:
                for table in ("songs", "waveforms", "skipped_build_ups"):
                    db.execute(f"DELETE FROM main.{table}")
            else:
                db.execute("DELETE FROM main.waveforms WHERE song_id IN (SELECT song_id FROM incoming.songs)")
            names = ",".join(columns)
            db.execute(f"INSERT OR REPLACE INTO main.songs({names}) SELECT {names} FROM incoming.songs")
            for sid, cover in db.execute("SELECT song_id,cover_path FROM incoming.songs").fetchall():
                db.execute("UPDATE main.songs SET cover_path=? WHERE song_id=?",
                           (str(covers / f"{sid}.jpg") if cover else "", sid))
            db.execute("INSERT OR REPLACE INTO main.waveforms SELECT * FROM incoming.waveforms")
            for (name,) in db.execute("SELECT file_name FROM incoming.songs").fetchall():
                db.execute("DELETE FROM main.skipped_build_ups WHERE file_name=?", (os.path.basename(name).lower(),))
            db.execute("INSERT OR REPLACE INTO main.skipped_build_ups SELECT * FROM incoming.skipped_build_ups")
            db.execute("DELETE FROM recognition.fingerprints WHERE song_id IN (SELECT song_id FROM incoming.songs)")
            db.execute("INSERT INTO recognition.fingerprints(hash,song_id,offset) SELECT hash,song_id,offset FROM incoming_fp.fingerprints")
            version = int(db.execute("PRAGMA incoming_fp.user_version").fetchone()[0])
            db.execute(f"PRAGMA recognition.user_version={version}")
            for target, source in changes.items():
                if source is None:
                    if target.exists():
                        target.unlink()
                        installed.append(target)
                else:
                    os.replace(source, target)
                    installed.append(target)
            db.commit()
        except BaseException:
            db.rollback()
            failed = []
            for target in reversed(installed):
                try:
                    if target in backups:
                        shutil.copy2(backups[target], target)
                    else:
                        target.unlink(missing_ok=True)
                except OSError:
                    LOG.exception("Could not restore cover %s", target)
                    failed.append(str(target))
            if failed:
                raise ImportRecoveryError(f"Cover rollback failed: {failed}; recovery: {recovery}")
            raise
