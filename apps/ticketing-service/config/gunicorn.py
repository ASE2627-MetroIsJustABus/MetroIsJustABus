"""gunicorn settings (NFR-071): prometheus_client multiprocess mode for the 2 workers.

Used with `gunicorn --config config/gunicorn.py`. The metrics directory comes from PROMETHEUS_MULTIPROC_DIR via
config.env; it is emptied when the master starts, and a dead worker's live gauges are dropped.
"""

import shutil
from typing import Any  # Any: gunicorn arbiter and worker objects

from prometheus_client import multiprocess

from config.env import env


def on_starting(server: Any) -> None:
    if env.prometheus_multiproc_dir:
        shutil.rmtree(env.prometheus_multiproc_dir, ignore_errors=True)
        env.prometheus_multiproc_dir.mkdir(parents=True, exist_ok=True)


def child_exit(server: Any, worker: Any) -> None:
    if env.prometheus_multiproc_dir:
        multiprocess.mark_process_dead(worker.pid)
