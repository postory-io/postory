"""Every module the turn worker warms at boot is one this edition has: a name of the other's stops the worker
(open copy 12-19: the cloud's billing named in the core's list, the agent worker never started)."""

import importlib.util

from app.services import agent_preload


def test_every_module_the_worker_warms_is_in_this_edition():
    missing = [name for name in agent_preload.preload_names() if importlib.util.find_spec(name) is None]
    assert missing == []
