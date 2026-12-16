"""Celery entry point for the recoverable recording pipeline.

Celery only *delivers* the job id; all durable state (stage status, outputs,
attempts, lease) lives in the ``processing_jobs`` table, so a lost message or a
killed worker never loses work: on worker start-up stale jobs are requeued.
"""
import logging
from functools import lru_cache

from celery.signals import worker_ready

from core.config import settings
from core.database import SessionLocal
from core.jobs.runner import JobRunner
from core.jobs.stages import PipelineServices, build_stages
from core.models.job import JOB_QUEUED, ProcessingJob
from core.storage import get_storage
from services.task_worker.celery_app import celery_app

logger = logging.getLogger(__name__)


def _diarize(audio_path: str, spans):
    from core.stt.diarization import diarize_segments, load_audio
    return diarize_segments(load_audio(audio_path), spans, threshold=settings.diarization_threshold).labels


@lru_cache
def _runner() -> JobRunner:
    from core.llm.litellm_client import LiteLLMClient
    from core.rag.rag_pipeline import RAGPipeline
    from core.stt.http_client import HTTPSTTClient

    services = PipelineServices(
        session_factory=SessionLocal,
        storage=get_storage(),
        stt_factory=HTTPSTTClient.from_settings,
        llm_factory=lru_cache(LiteLLMClient.from_settings),
        rag_factory=lru_cache(RAGPipeline),
        diarize=_diarize,
    )
    return JobRunner(SessionLocal, build_stages(services), lease_seconds=settings.job_lease_seconds)


@celery_app.task(name="services.task_worker.tasks.pipeline.run_job", bind=True, acks_late=True)
def run_job(self, job_id: str) -> dict:
    result = _runner().run(job_id)
    # Log ids and states only — never transcript content.
    logger.info("job %s finished with status=%s error_stage=%s", job_id, result.get("status"), result.get("error_stage"))
    return {"status": result.get("status"), "error_stage": result.get("error_stage")}


@worker_ready.connect
def _recover_on_startup(**_):
    try:
        from core.database import init_db, run_migrations
        init_db()
        run_migrations()
        runner = _runner()
        recovered = runner.recover_stale()
        with SessionLocal() as session:
            queued = [str(j.id) for j in session.query(ProcessingJob).filter(ProcessingJob.status == JOB_QUEUED)]
        for job_id in set(recovered) | set(queued):
            celery_app.send_task("services.task_worker.tasks.pipeline.run_job", args=[job_id], queue="stt")
        if recovered:
            logger.warning("requeued %d interrupted job(s) after restart", len(recovered))
    except Exception:  # never prevent the worker from starting
        logger.exception("stale-job recovery failed")
