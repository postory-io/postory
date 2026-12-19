"""tests/support/xdist_budget.py — `-n N` clamped to the container's cgroup memory."""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest

from tests.support.xdist_budget import CONTROLLER_BYTES, WORKER_BYTES, WORKER_MIB_ENV, clamp_workers, worker_budget

MIB = 1024 * 1024


@pytest.fixture(autouse=True)
def _default_worker_figure(monkeypatch):
    """The figure a whole-suite runner sets is not these tests' own."""
    monkeypatch.delenv(WORKER_MIB_ENV, raising=False)


def _cgroup(tmp_path, cap: str | None, current: str | None):
    if cap is not None:
        (tmp_path / "memory.max").write_text(cap + "\n")
    if current is not None:
        (tmp_path / "memory.current").write_text(current + "\n")
    return tmp_path


def _config(n, tx=None):
    tx = ["popen"] * n if tx is None and isinstance(n, int) else (tx or [])
    return SimpleNamespace(option=SimpleNamespace(numprocesses=n, tx=tx, dist="load" if tx else "no"))


def test_unlimited_cgroup_has_no_budget(tmp_path):
    assert worker_budget(_cgroup(tmp_path, "max", str(500 * MIB))) is None


def test_missing_cgroup_files_have_no_budget(tmp_path):
    assert worker_budget(tmp_path) is None
    assert worker_budget(_cgroup(tmp_path, str(1280 * MIB), None)) is None


def test_tight_cap_still_allows_one_worker(tmp_path):
    cap = 1280 * MIB
    assert worker_budget(_cgroup(tmp_path, str(cap), str(593 * MIB))) == (1, cap)
    assert worker_budget(_cgroup(tmp_path, str(cap), str(cap))) == (1, cap)


def test_roomy_cap_fits_n_workers(tmp_path):
    cap = 500 * MIB + CONTROLLER_BYTES + 5 * WORKER_BYTES
    assert worker_budget(_cgroup(tmp_path, str(cap), str(500 * MIB))) == (5, cap)


def test_clamp_cuts_tx_and_numprocesses_and_says_so(tmp_path):
    cap = 300 * MIB + CONTROLLER_BYTES + 3 * WORKER_BYTES
    cgroup = _cgroup(tmp_path, str(cap), str(300 * MIB))
    config, out = _config(6), io.StringIO()
    clamp_workers(config, cgroup, stream=out)
    assert config.option.tx == ["popen"] * 3
    assert config.option.numprocesses == 3
    assert config.option.dist == "load"
    assert "-n 6 asked, -n 3 used" in out.getvalue()


def test_a_runner_names_a_bigger_worker_and_fewer_fit(tmp_path, monkeypatch):
    monkeypatch.setenv(WORKER_MIB_ENV, "1536")
    cap = 300 * MIB + CONTROLLER_BYTES + 3 * 1536 * MIB
    config, out = _config(4), io.StringIO()
    clamp_workers(config, _cgroup(tmp_path, str(cap), str(300 * MIB)), stream=out)
    assert config.option.numprocesses == 3
    assert "-n 4 asked, -n 3 used" in out.getvalue() and "~1536 MiB per worker" in out.getvalue()


def test_back_test_cap_with_one_worker_of_room_runs_serial(tmp_path):
    # back-test's 2 GiB on 12-18: -n 6 was cut to -n 2 with no controller reserve and every worker died.
    cgroup = _cgroup(tmp_path, str(2048 * MIB), str(250 * MIB))
    config, out = _config(6), io.StringIO()
    clamp_workers(config, cgroup, stream=out)
    assert config.option.tx == []
    assert config.option.numprocesses == 0
    assert config.option.dist == "no"
    assert "-n 6 asked, -n 0 used" in out.getvalue()
    assert "2048 MiB" in out.getvalue()


def test_a_4_gib_run_budgets_a_large_runs_worker(tmp_path):
    # 12-19: -n 3 on ~30 paths at 4 GiB kept all three workers at ~830 MiB each and they were OOM-killed 5x.
    cgroup = _cgroup(tmp_path, str(4096 * MIB), str(150 * MIB))
    config, out = _config(3), io.StringIO()
    clamp_workers(config, cgroup, stream=out)
    assert config.option.numprocesses == 0
    assert config.option.dist == "no"


def test_clamp_leaves_runs_that_fit_or_are_not_parallel(tmp_path):
    roomy = _cgroup(tmp_path, str(8 * WORKER_BYTES), "0")
    for config in (_config(4), _config(1), _config(None), _config(0)):
        before = (config.option.numprocesses, list(config.option.tx))
        out = io.StringIO()
        clamp_workers(config, roomy, stream=out)
        assert (config.option.numprocesses, config.option.tx) == before
        assert out.getvalue() == ""


def test_clamp_skips_workers_and_custom_tx(tmp_path):
    tight = _cgroup(tmp_path, str(1280 * MIB), str(593 * MIB))
    worker = _config(4)
    worker.workerinput = {"workerid": "gw0"}
    custom = _config(2, tx=["ssh=host", "popen"])
    for config in (worker, custom):
        before = list(config.option.tx)
        clamp_workers(config, tight, stream=io.StringIO())
        assert config.option.tx == before
