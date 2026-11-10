from services.task_worker.celery_app import celery_app


def test_stt_and_llm_queues_have_distinct_bindings():
    queues = {queue.name: queue for queue in celery_app.conf.task_queues}

    assert queues["stt"].exchange.name == "stt"
    assert queues["stt"].routing_key == "stt"
    assert queues["llm"].exchange.name == "llm"
    assert queues["llm"].routing_key == "llm"
