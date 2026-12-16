"""Long-recording reliability benchmark on the real pipeline (no mocks).

Scenario, against a fresh database / storage / vector store:
1. Build a ~12-minute recording (the eval recordings concatenated three times).
2. Start ``echonix-ai process`` in a subprocess and SIGKILL it while the STT stage runs.
3. Verify the job is left ``running`` with STT unfinished and nothing half-written is reported.
4. Re-run the same command (a restarted worker): stale lease recovered, completed stages skipped.
5. Re-run it a third time (duplicate submission): no new job, no new transcript version, no new items.
6. Check that per-job scratch directories were removed.

Writes evaluation/reports/reliability/reliability_report.json.
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
AUDIO = ROOT / "data" / "eval_audio"
OUT = ROOT / "evaluation" / "reports" / "reliability"


def build_long(repeats: int = 3) -> Path:
    src = AUDIO / "long01.wav"
    dst = AUDIO / f"long01_x{repeats}.wav"
    if dst.exists():
        return dst
    with wave.open(str(src)) as handle:
        params, frames = handle.getparams(), handle.readframes(handle.getnframes())
    audio = np.frombuffer(frames, dtype=np.int16)
    with wave.open(str(dst), "wb") as handle:
        handle.setparams(params)
        handle.writeframes(np.concatenate([audio] * repeats).tobytes())
    return dst


def duration(path: Path) -> float:
    with wave.open(str(path)) as handle:
        return handle.getnframes() / handle.getframerate()


def job_row(db: Path) -> dict | None:
    if not db.exists():
        return None
    con = sqlite3.connect(db)
    try:
        row = con.execute("select id, status, stages, recoveries, submissions, transcript_id, meeting_id "
                          "from processing_jobs").fetchall()
    except sqlite3.OperationalError:
        return None
    finally:
        con.close()
    if not row:
        return None
    jid, status, stages, recoveries, submissions, tid, mid = row[0]
    return {"jobs": len(row), "id": jid, "status": status, "stages": json.loads(stages), "recoveries": recoveries,
            "submissions": submissions, "transcript_id": tid, "meeting_id": mid}


def count(db: Path, table: str) -> int:
    con = sqlite3.connect(db)
    try:
        return con.execute(f"select count(*) from {table}").fetchone()[0]
    finally:
        con.close()


def main() -> None:
    audio = build_long()
    work = Path(tempfile.mkdtemp(prefix="echonix-reliability-"))
    scratch_root = Path(tempfile.gettempdir()) / "echonix-jobs"
    db = work / "echonix.db"
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db}", "LOCAL_STORAGE_PATH": str(work / "storage"),
           "CHROMA_PATH": str(work / "chroma"), "JOB_LEASE_SECONDS": "6", "HF_HUB_OFFLINE": "1",
           "PYTHONPATH": str(ROOT)}
    cmd = [sys.executable, "-m", "cli.main", "process", str(audio), "--title", "Reliability long recording",
           "--date", "2026-12-01", "--stt-model", "tiny", "--term", "North Wind=Northwind"]
    report: dict = {"audio_seconds": round(duration(audio), 1), "steps": []}

    # 1) start and kill during STT
    started = time.perf_counter()
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    killed_at = None
    while proc.poll() is None and time.perf_counter() - started < 600:
        row = job_row(db)
        if row and row["stages"].get("stt", {}).get("status") == "running":
            time.sleep(3)                       # let STT get well under way
            os.kill(proc.pid, signal.SIGKILL)
            killed_at = round(time.perf_counter() - started, 1)
            break
        time.sleep(0.2)
    proc.wait(timeout=30)
    after_kill = job_row(db)
    report["steps"].append({
        "step": "kill during STT", "killed_after_s": killed_at, "exit_code": proc.returncode,
        "job_status": after_kill["status"] if after_kill else None,
        "stage_states": {k: v.get("status") for k, v in (after_kill or {}).get("stages", {}).items()},
        "transcript_versions_written": len(list((work / "storage").rglob("v*_*.json"))),
    })

    # 2) restart (lease must expire first: 6 s)
    time.sleep(7)
    t0 = time.perf_counter()
    second = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    resumed_s = round(time.perf_counter() - t0, 1)
    row = job_row(db)
    report["steps"].append({
        "step": "restart after crash", "exit_code": second.returncode, "seconds": resumed_s,
        "job_status": row["status"], "recoveries": row["recoveries"],
        "stage_states": {k: v.get("status") for k, v in row["stages"].items()},
        "stt_attempts": row["stages"]["stt"].get("attempts"), "stt_interrupted": row["stages"]["stt"].get("interrupted"),
        "stage_outputs": {k: v.get("output") for k, v in row["stages"].items() if v.get("output")},
    })
    versions_after = sorted(p.name for p in (work / "storage").rglob("v*_*.json"))
    items_after = count(db, "action_items")
    transcripts_after = count(db, "transcripts")

    # 3) duplicate submission
    t0 = time.perf_counter()
    third = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    row3 = job_row(db)
    report["steps"].append({
        "step": "duplicate submission", "exit_code": third.returncode, "seconds": round(time.perf_counter() - t0, 1),
        "jobs_in_db": row3["jobs"], "submissions": row3["submissions"],
        "transcript_versions_before": versions_after,
        "transcript_versions_after": sorted(p.name for p in (work / "storage").rglob("v*_*.json")),
        "action_items_before": items_after, "action_items_after": count(db, "action_items"),
        "transcript_rows_before": transcripts_after, "transcript_rows_after": count(db, "transcripts"),
        "said_existing_job": "Existing job" in third.stdout,
    })
    import uuid as _uuid
    job_dir = scratch_root / str(_uuid.UUID(row3["id"]))       # SQLite stores UUIDs without hyphens
    report["scratch_dir_checked"] = str(job_dir)
    leftover = [p for p in job_dir.rglob("*") if p.is_file()] if job_dir.exists() else []
    report["scratch_files_left"] = len(leftover)
    report["scratch_dir_exists"] = job_dir.exists()
    stt_out = row["stages"]["stt"].get("output") or {}
    report["checks"] = {
        "job_not_reported_done_after_kill": after_kill is not None and after_kill["status"] == "running",
        "recovered_and_succeeded": row["status"] == "succeeded" and row["recoveries"] >= 1,
        "ingest_not_rerun": row["stages"]["ingest"].get("attempts") == 1,
        "no_duplicate_job": row3["jobs"] == 1,
        "no_duplicate_versions": report["steps"][2]["transcript_versions_before"] == report["steps"][2]["transcript_versions_after"],
        "no_duplicate_action_items": report["steps"][2]["action_items_before"] == report["steps"][2]["action_items_after"],
        "no_duplicate_transcript_rows": report["steps"][2]["transcript_rows_before"] == report["steps"][2]["transcript_rows_after"],
        "scratch_cleaned": len(leftover) == 0,
    }
    report["stt_segments"] = stt_out.get("segments")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "reliability_report.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
