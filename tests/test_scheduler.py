"""Tests for playback scheduling strategies."""

from __future__ import annotations

from itertools import pairwise

import pytest

from raptorqr.scheduler import (
    DEFAULT_PLAYBACK_STRATEGY,
    PlaybackOrders,
    create_playback_orders,
    format_playback_strategy,
    iter_evenly_interleaved,
    iter_looping_frames,
    iter_playback_window,
    iter_source_first,
    normalize_playback_strategy,
    playback_window_indices,
)


def index_range(start: int, count: int) -> list[int]:
    return list(range(start, start + count))


def assert_complete(order: list[int], source_count: int, repair_count: int) -> None:
    assert len(order) == source_count + repair_count
    assert sorted(order) == list(range(source_count + repair_count))


def test_normalize_and_format() -> None:
    assert normalize_playback_strategy("fast-start") == "fast-start"
    assert normalize_playback_strategy("balanced") == "balanced"
    assert normalize_playback_strategy("even-spread") == "even-spread"
    assert normalize_playback_strategy("unknown") == DEFAULT_PLAYBACK_STRATEGY
    assert normalize_playback_strategy(None) == "balanced"
    assert format_playback_strategy("fast-start") == "Fast start"
    assert format_playback_strategy("balanced") == "Balanced"
    assert format_playback_strategy("even-spread") == "Even spread"


def test_source_first_is_total() -> None:
    order = list(iter_source_first([0, 2, 4], [1, 3]))
    assert order == [0, 2, 4, 1, 3]


def test_even_interleave_gaps_differ_by_at_most_one() -> None:
    source = index_range(0, 7)
    repair = index_range(7, 3)
    order = list(iter_evenly_interleaved(source, repair))
    assert_complete(order, len(source), len(repair))

    positions = [order.index(index) for index in source]
    gaps = [b - a for a, b in pairwise(positions)]
    gaps.append(len(order) - positions[-1])
    assert max(gaps) - min(gaps) <= 1


def test_even_interleave_degenerate_inputs() -> None:
    assert list(iter_evenly_interleaved([], [4, 5])) == [4, 5]
    assert list(iter_evenly_interleaved([1, 2], [])) == [1, 2]


@pytest.mark.parametrize("repair_percent", [0, 10, 20, 100])
def test_even_interleave_keeps_every_index(repair_percent: int) -> None:
    source = index_range(0, 100)
    repair = index_range(100, repair_percent)
    order = list(iter_evenly_interleaved(source, repair))
    assert_complete(order, len(source), len(repair))
    assert order[0] == 0


def test_strategy_maps_to_initial_and_loop_orders() -> None:
    source = [0, 2, 4, 6]
    repair = [1, 3]
    source_first = [0, 2, 4, 6, 1, 3]
    even = list(iter_evenly_interleaved(source, repair))

    fast = create_playback_orders(source, repair, "fast-start")
    assert fast.initial_order == source_first
    assert fast.loop_order == source_first

    balanced = create_playback_orders(source, repair, "balanced")
    assert balanced.initial_order == source_first
    assert balanced.loop_order == even

    spread = create_playback_orders(source, repair, "even-spread")
    assert spread.initial_order == even
    assert spread.loop_order == even


def test_invalid_packet_indexes() -> None:
    with pytest.raises(ValueError):
        list(iter_source_first([0, 1], [1]))
    with pytest.raises(ValueError):
        list(iter_source_first([-1], []))
    with pytest.raises(ValueError):
        list(iter_evenly_interleaved([0], [0]))


def test_window_prefetches_loop_order_across_boundary() -> None:
    orders = create_playback_orders(index_range(0, 8), index_range(8, 4), "balanced")
    initial_tail = orders.initial_order[8:12]
    loop_head = orders.loop_order[0:8]
    window = playback_window_indices(orders, "initial", 4, 2, 3)
    assert window == list(dict.fromkeys([*initial_tail, *loop_head]))
    assert window != list(dict.fromkeys([*initial_tail, *orders.initial_order[0:8]]))


def test_window_uses_loop_order_when_wrapping() -> None:
    orders = create_playback_orders(index_range(0, 8), index_range(8, 4), "balanced")
    window = playback_window_indices(orders, "loop", 4, 2, 3)
    assert window == [*orders.loop_order[8:12], *orders.loop_order[0:8]]


def test_window_validation_and_empty() -> None:
    orders = PlaybackOrders(initial_order=[0, 1], loop_order=[1, 0])
    with pytest.raises(ValueError):
        list(iter_playback_window(orders, "initial", 0, 0, 1))
    with pytest.raises(ValueError):
        list(iter_playback_window(orders, "initial", 1, -1, 1))
    with pytest.raises(ValueError):
        list(iter_playback_window(orders, "initial", 1, 0, -1))
    with pytest.raises(ValueError):
        list(iter_playback_window(PlaybackOrders([0], [0, 1]), "initial", 1, 0, 1))
    assert playback_window_indices(orders, "initial", 1, 0, 0) == []
    assert playback_window_indices(PlaybackOrders([], []), "initial", 1, 0, 2) == []


def test_looping_frames_repeats_loop_order() -> None:
    orders = create_playback_orders([0, 2], [1], "fast-start")
    frames = iter_looping_frames(orders)
    assert [next(frames) for _ in range(7)] == [0, 2, 1, 0, 2, 1, 0]
