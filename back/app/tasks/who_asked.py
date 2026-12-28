"""A Celery task a person on the site set off knows it, and so does each task it starts
(``request_context.by_person_var``), through a header of its message.

A module of its own: the chat turn worker publishes tasks without loading ``app.celery_app``, so both import this.
"""

from __future__ import annotations

from celery.signals import before_task_publish, task_prerun

from app.request_context import by_person_var


@before_task_publish.connect
def _keep(headers=None, **kwargs):
    if isinstance(headers, dict) and by_person_var.get():
        headers["by_person"] = True


@task_prerun.connect
def _know(task=None, **kwargs):
    by_person_var.set(getattr(getattr(task, "request", None), "by_person", None) is True)
