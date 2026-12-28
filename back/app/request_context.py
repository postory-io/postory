"""Request-scoped context propagated via contextvars.

Lives in its own module so both `app.main` (which sets the value in middleware)
and a log handler (which reads the value when emitting log records) can import
it without forming an import cycle.
"""

import contextvars

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id", default=None
)

# Set by `get_current_user` (app/api/deps.py) on every authenticated request, so
# an error logged deep in the service layer is attributed to the caller instead
# of the synthetic person "server". `request.state.user_id` only reaches the
# global exception handler; a `logger.error()` raised and handled inside a route
# never passes through it, which is why this needs to be a contextvar too.
user_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "user_id", default=None
)

# A person signed in on the site asked for this work: set by `get_current_user`, never for an automated test
# browser's token or a test account. It goes on with a queued chat turn (`turn_queue`) and a Celery task
# (`tasks/who_asked`). Only a development stack reads it (`ai_access.media_headers`): their picture or video is made for
# real, a test's or anything unknown comes free from the stand-in.
by_person_var: contextvars.ContextVar[bool] = contextvars.ContextVar("by_person", default=False)
