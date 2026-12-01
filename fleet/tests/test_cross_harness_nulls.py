#!/usr/bin/env python3
"""Regression: receipt rows with real nulls must not poison the aggregate.

The plugin mapping emits `None` (real null) for fields it never observed, where
the older mapping emitted numbers. Aggregating `int + None` raised
`TypeError: unsupported operand type(s) for +=: 'int' and 'NoneType'`, and
dividing the observed sum by the row count invented a mean for absent samples.

Run with either:  python fleet/tests/test_cross_harness_nulls.py
                  python -m pytest fleet/tests/test_cross_harness_nulls.py
"""
import sys
from pathlib import Path

FLEET = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FLEET))

from cross_harness import _aggregate_receipt_rows  # noqa: E402


def _null_row():
    return {
        "source": "opencode-plugin",
        "modelID": "deepseek/deepseek-v4.1-flash",
        "finish": "stop",
        "cost_usd": None,
        "latency_ms": None,
        "tokens": {"input": None, "output": None, "reasoning": None,
                   "cache_read": None, "cache_write": None},
    }


def _full_row():
    return {
        "source": "opencode-plugin",
        "modelID": "deepseek/deepseek-v4.1-flash",
        "finish": "stop",
        "cost_usd": 0.004944,
        "latency_ms": 1661,
        "tokens": {"input": 16468, "output": 3, "reasoning": 12,
                   "cache_read": 100, "cache_write": 0},
    }


def test_null_rows_aggregate_with_observed_counts():
    agg = _aggregate_receipt_rows([_null_row(), _full_row()])

    assert len(agg) == 1, agg
    a = agg[0]
    assert a["modelID"] == "deepseek/deepseek-v4.1-flash"
    # both rows count as messages
    assert a["msgs"] == 2, a
    # each mean is over the observed sample count (1), not the message count
    assert a["mean_input_tokens"] == 16468, a
    assert a["mean_cache_read_tokens"] == 100, a
    assert a["mean_reasoning_tokens"] == 12, a
    assert a["mean_cost_per_msg_usd"] == round(0.004944, 6), a
    assert a["mean_latency_ms"] == 1661, a
    assert a["total_cost_usd"] == round(0.004944, 6), a
    assert a["agg_latency_ms"] == 1661, a
    assert a["finish"] == {"stop": 2}, a
    # output shape unchanged
    assert set(a) == {"source", "modelID", "msgs", "total_cost_usd",
                      "mean_cost_per_msg_usd", "agg_latency_ms",
                      "mean_latency_ms", "mean_input_tokens",
                      "mean_cache_read_tokens", "mean_reasoning_tokens",
                      "finish"}, a


def test_only_nulls_produce_a_zero_row_not_a_crash():
    agg = _aggregate_receipt_rows([_null_row()])
    assert len(agg) == 1
    a = agg[0]
    assert a["msgs"] == 1
    assert a["mean_input_tokens"] == 0
    assert a["mean_latency_ms"] is None
    assert a["total_cost_usd"] == 0.0


def test_old_accumulator_raises_on_the_same_rows():
    """The exact assertion the fix removes: old `+=` on an observed null."""
    total = 0
    try:
        for r in (_null_row(), _full_row()):
            total += (r.get("tokens") or {}).get("input", 0)  # old code
    except TypeError as exc:
        assert "NoneType" in str(exc), exc
    else:
        raise AssertionError("old accumulator was expected to raise TypeError")


if __name__ == "__main__":
    test_null_rows_aggregate_with_observed_counts()
    test_only_nulls_produce_a_zero_row_not_a_crash()
    test_old_accumulator_raises_on_the_same_rows()
    print("cross_harness null regression: all 3 tests passed")
