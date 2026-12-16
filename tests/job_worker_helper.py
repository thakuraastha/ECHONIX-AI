"""Subprocess entry point used by test_job_recovery to simulate a worker that dies mid-stage.

Usage: python -m tests.job_worker_helper <db_url> <job_id> <marker_dir> <mode>
mode "hang": the second stage writes a marker and then blocks forever (parent kills -9).
mode "finish": all stages complete quickly.
"""
import os
import sys
import time

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.jobs.runner import JobRunner, StageSpec


def build(marker_dir: str, mode: str):
    def count(name):
        path = os.path.join(marker_dir, f"{name}.count")
        value = int(open(path).read()) + 1 if os.path.exists(path) else 1
        with open(path, "w") as handle:
            handle.write(str(value))

    def first(ctx):
        count("first")
        return {"ok": 1}

    def second(ctx):
        count("second")
        if mode == "hang":
            open(os.path.join(marker_dir, "second.started"), "w").close()
            while True:
                time.sleep(0.2)
        return {"ok": 2}

    def third(ctx):
        count("third")
        return {"ok": 3}

    return [StageSpec("first", first), StageSpec("second", second), StageSpec("third", third)]


if __name__ == "__main__":
    db_url, job_id, marker_dir, mode = sys.argv[1:5]
    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    Session = sessionmaker(bind=engine)
    runner = JobRunner(Session, build(marker_dir, mode), worker_id=f"worker-{mode}", lease_seconds=1,
                       backoff_seconds=(0.01,), sleep=lambda s: None)
    print(runner.run(job_id)["status"], flush=True)
