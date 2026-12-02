"""Regression tests for Task 37 benchmark metric calculations."""

import pytest

pytest.importorskip("fastapi")  # the benchmark script imports the API, an optional dependency

from scripts.benchmark_classical_v1 import (  # noqa: E402
    percentile,
    ru_maxrss_to_mb,
    summarize_api_endpoint,
    summarize_durations,
)


def test_percentile_and_duration_summary():
    assert percentile([], 95) == 0.0
    assert percentile([10.0], 95) == 10.0
    values = [1.0, 2.0, 3.0, 4.0, 5.0]
    summary = summarize_durations(values)
    assert summary == {
        "count": 5,
        "min_ms": 1.0,
        "median_ms": 3.0,
        "p95_ms": 5.0,
        "max_ms": 5.0,
    }
    assert summarize_durations([])["count"] == 0


def test_summarize_api_endpoint_computes_error_rate_and_payload_averages():
    out = summarize_api_endpoint(
        [10.0, 20.0, 30.0],
        failed=1,
        elapsed_s=2.0,
        req_bytes=[100, 100, 100],
        resp_bytes=[200, 300, 400],
    )
    assert out["requests"] == 4
    assert out["succeeded"] == 3
    assert out["failed"] == 1
    assert out["error_rate"] == 0.25
    assert out["median_ms"] == 20.0
    assert out["throughput_rps"] == 2.0
    assert out["request_bytes_avg"] == 100.0
    assert out["response_bytes_avg"] == 300.0


def test_ru_maxrss_to_mb_handles_macos_bytes_and_linux_kib():
    assert ru_maxrss_to_mb(512 * 1024 * 1024, "Darwin") == 512.0
    assert ru_maxrss_to_mb(512 * 1024, "Linux") == 512.0
