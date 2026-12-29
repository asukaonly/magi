from magi.runtime_trace.timing import build_trace_timing


def test_build_trace_timing_uses_monotonic_delta_for_duration_ms() -> None:
    timing = build_trace_timing(
        started_at_ms=1710751000123,
        ended_at_ms=1710751001123,
        started_monotonic=10.0,
        ended_monotonic=11.125,
    )

    assert timing.started_at_ms == 1710751000123
    assert timing.ended_at_ms == 1710751001123
    assert timing.duration_ms == 1125
