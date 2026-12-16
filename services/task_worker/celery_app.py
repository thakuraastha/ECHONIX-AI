from celery import Celery
from kombu import Exchange, Queue
from core.config import settings

celery_app = Celery(
    "echonix_ai",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=[
        "services.task_worker.tasks.stt",
        "services.task_worker.tasks.correction",
        "services.task_worker.tasks.summary",
        "services.task_worker.tasks.aggregation",
        "services.task_worker.tasks.pipeline",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    result_expires=86400,           # 24 hours

    # Queue routing: STT tasks → stt queue, LLM tasks → llm queue
    # Declare each queue with its own exchange/routing key. Without explicit
    # bindings Kombu inherits the default ("llm") exchange for both queues,
    # which leaves STT jobs stranded in Redis while the STT worker waits on a
    # different binding.
    task_queues=(
        Queue("stt", Exchange("stt", type="direct"), routing_key="stt"),
        Queue("llm", Exchange("llm", type="direct"), routing_key="llm"),
    ),
    task_routes={
        "services.task_worker.tasks.stt.*":         {"queue": "stt"},
        "services.task_worker.tasks.pipeline.*":    {"queue": "stt"},
        "services.task_worker.tasks.correction.*":  {"queue": "llm"},
        "services.task_worker.tasks.summary.*":     {"queue": "llm"},
        "services.task_worker.tasks.aggregation.*": {"queue": "llm"},
    },
    task_default_queue="llm",
    # Redelivery after a worker crash: unacked messages return to the queue
    # once the visibility timeout passes; job state itself is in the database.
    task_reject_on_worker_lost=True,
    broker_transport_options={"visibility_timeout": 4 * 3600},
)
