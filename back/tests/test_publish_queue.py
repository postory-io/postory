"""Publishing has its own queue, and every stack has a worker reading it.

On one pool of slots shared with generations, imports, email sync and broadcasts,
a full pool makes a due post late. So it routes to ``publish``, which a worker of
its own consumes. A queue nobody reads loses no message and raises no error:
posts just stop going out, so both halves are held here.
"""

from __future__ import annotations

import re

import pytest
import yaml

from app.celery_app import celery_app
from tests.support.repo import REPO_ROOT

PUBLISH_PATH = (
    "app.tasks.scheduler.check_due_posts",
    "app.tasks.publisher.publish_scheduled_post",
    "app.tasks.publisher.publish_post_task",
    "app.tasks.publisher.continue_part_chains",
    "app.tasks.publisher.reap_stale_publish_tasks",
)


def _queue(task: str) -> str:
    route = celery_app.amqp.router.route({}, task)
    queue = route.get("queue")
    return getattr(queue, "name", queue) or celery_app.conf.task_default_queue


def _worker_queues(compose_file: str) -> dict[str, set[str]]:
    """service -> the queues its `celery ... worker` commands consume."""
    path = REPO_ROOT / compose_file
    if not path.exists():
        pytest.skip(f"{compose_file} is not mounted in the backend container")
    found: dict[str, set[str]] = {}
    for name, service in yaml.safe_load(path.read_text())["services"].items():
        command = service.get("command") or ""
        text = " ".join(command) if isinstance(command, list) else command
        for tail in re.findall(r"celery -A app\.celery_app worker([^&|;'\n]*)", text):
            flag = re.search(r"-Q (\S+)", tail)
            queues = set(flag.group(1).split(",")) if flag else {celery_app.conf.task_default_queue}
            found.setdefault(name, set()).update(queues)
    return found


@pytest.mark.parametrize("task", PUBLISH_PATH)
def test_the_publish_path_routes_to_its_own_queue(task: str) -> None:
    assert _queue(task) == "publish"


def test_other_work_stays_on_the_default_queue() -> None:
    for task in ("app.tasks.videos.submit_video", "app.tasks.rescue_orphaned_agent_task"):
        assert _queue(task) == celery_app.conf.task_default_queue


def test_the_stack_consumes_every_routed_queue() -> None:
    routed = {route["queue"] for route in celery_app.conf.task_routes.values()}
    consumed = set().union(*_worker_queues("docker-compose.yml").values())
    assert routed | {celery_app.conf.task_default_queue} <= consumed
