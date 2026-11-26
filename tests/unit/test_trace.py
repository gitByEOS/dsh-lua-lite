"""平台测量不持有业务生命周期，缺失采样不填零。"""

import pytest

from dsh_lua.application import trace as timing


@pytest.fixture
def clock(monkeypatch):
    now = [0]
    monkeypatch.setattr(timing, "monotonic_ns", lambda: now[0])
    monkeypatch.setattr(timing, "time_ns", lambda: 1_000_000_000 + now[0])
    return now


def test_unsampled_execution_has_no_timing(clock):
    measured = timing.ExecutionTiming()
    assert measured.snapshot() is None
    assert timing.sample_clock() == {"time": 1000, "monotonic_ns": 0}


def test_model_without_text_omits_first_text(clock):
    measured = timing.ExecutionTiming()
    clock[0] = 3_000_000
    measured.begin()
    clock[0] = 8_000_000
    measured.finish()
    assert measured.snapshot() == {"start_ns": 3_000_000, "end_ns": 8_000_000}


def test_first_text_and_snapshot_remain_stable(clock):
    measured = timing.ExecutionTiming()
    clock[0] = 2_000_000
    measured.begin()
    clock[0] = 5_000_000
    measured.text()
    clock[0] = 7_000_000
    measured.text()
    clock[0] = 12_000_000
    measured.finish()
    snapshot = measured.snapshot()
    assert snapshot == {"start_ns": 2_000_000, "first_text_ns": 5_000_000, "end_ns": 12_000_000}
    snapshot.clear()
    assert measured.snapshot()["first_text_ns"] == 5_000_000


def test_execution_measurement_includes_exception_cleanup(clock):
    measured = timing.ExecutionTiming()
    clock[0] = 4_000_000
    with pytest.raises(RuntimeError):
        with measured.execution():
            clock[0] = 11_000_000
            raise RuntimeError("执行失败")
    assert measured.snapshot() == {"start_ns": 4_000_000, "end_ns": 11_000_000}
