"""Retention purge removes old meetings and all derived data, and keeps recent ones."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SEED = r'''
import uuid
from datetime import datetime, timedelta
from core.database import SessionLocal, init_db
from core.models import Meeting, Transcript, ActionItemRecord
from core.storage import get_storage
init_db()
s = get_storage()
with SessionLocal() as db:
    for name, age in (("old", 40), ("new", 1)):
        mid = uuid.uuid5(uuid.NAMESPACE_URL, name)
        db.add(Meeting(id=mid, title=name, date=datetime(2026, 1, 1), created_at=datetime.utcnow() - timedelta(days=age)))
        db.add(Transcript(id=uuid.uuid4(), meeting_id=mid))
        db.add(ActionItemRecord(id=uuid.uuid4(), meeting_id=mid, task="t"))
        s.upload(f"meetings/{mid}/transcripts/x/v1_raw.json", b"{}")
    db.commit()
'''

CHECK = r'''
import uuid
from core.database import SessionLocal
from core.models import Meeting, Transcript, ActionItemRecord
from core.storage import get_storage
s = get_storage()
with SessionLocal() as db:
    print(db.query(Meeting).count(), db.query(Transcript).count(), db.query(ActionItemRecord).count(),
          s.exists(f"meetings/{uuid.uuid5(uuid.NAMESPACE_URL, 'old')}/transcripts/x/v1_raw.json"),
          s.exists(f"meetings/{uuid.uuid5(uuid.NAMESPACE_URL, 'new')}/transcripts/x/v1_raw.json"))
'''


def _run(args, env):
    return subprocess.run([sys.executable, *args], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)


def test_purge_dry_run_then_execute(tmp_path):
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{tmp_path / 'r.db'}", "LOCAL_STORAGE_PATH": str(tmp_path / "st"),
           "CHROMA_PATH": str(tmp_path / "chroma"), "PYTHONPATH": str(ROOT)}
    assert _run(["-c", SEED], env).returncode == 0
    dry = _run(["-m", "cli.main", "purge", "--older-than-days", "30"], env)
    assert "1 meeting(s)" in dry.stdout and "Dry run" in dry.stdout
    assert _run(["-c", CHECK], env).stdout.split() == ["2", "2", "2", "True", "True"]
    done = _run(["-m", "cli.main", "purge", "--older-than-days", "30", "--execute"], env)
    assert done.returncode == 0, done.stdout + done.stderr
    assert _run(["-c", CHECK], env).stdout.split() == ["1", "1", "1", "False", "True"]
