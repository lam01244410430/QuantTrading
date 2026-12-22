import json
from datetime import timezone as datetime_timezone
from os import environ

from arq import cron, func

from . import knowledge, ops_health, runs, telegram, training, training_news, worker, worker_healthcheck


def worker_cron_jobs(*, disabled: bool = False):
    if disabled:
        return []
    return [
        cron(worker.reconcile, second=set(range(0, 60, runs.REAP_INTERVAL))),
        cron(worker.scheduled_market_tick, second=5, timeout=130),
        cron(worker.backfill_history, second=20, timeout=120),
        cron(worker.reconcile_exchange, second=35, timeout=50),
        cron(telegram.tick, second=50, timeout=50),
        cron(ops_health.tick, name="cron:ops_health", second=25, timeout=30),
        cron(training.tick, name="cron:training_tick", second=42, timeout=120),
        cron(training_news.tick, name="cron:training_news_tick", minute={3, 18, 33, 48}, second=15, timeout=110),
        cron(knowledge.weekly_recrawl, weekday="sun", hour=3, minute=0, timeout=172800),
    ]


class WorkerSettings:
    functions = [
        worker.run_backtest,
        worker.run_study,
        worker.reconcile,
        func(knowledge.ingest_source, timeout=knowledge.INGEST_JOB_TIMEOUT),
    ]
    cron_jobs = worker_cron_jobs(disabled=environ.get("QT_DISABLE_WORKER_CRON") == "1")
    on_startup = worker.startup
    on_shutdown = worker.shutdown
    job_timeout = runs.JOB_TIMEOUT + 5
    max_tries = 1
    retry_jobs = False
    max_jobs = 4
    keep_result = runs.QUEUE_TTL
    health_check_interval = 5
    health_check_key = worker_healthcheck.DOCKER_HEALTH_KEY
    timezone = datetime_timezone.utc
    job_serializer = runs.serialize_job
    job_deserializer = json.loads
    redis_settings = runs.redis_settings()
