"""Packet playback scheduling strategies.

Ports ``@raptorqr/core/sender/raptorq_playback.ts``.  The scheduler only
reorders canonical packet indexes; packet bytes are never copied or modified.

* ``fast-start``  - source packets first, always.
* ``balanced``    - source packets first, then an even source/repair spread.
* ``even-spread`` - even source/repair spread from the first frame.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Literal, TypeAlias

PlaybackStrategy: TypeAlias = Literal["fast-start", "balanced", "even-spread"]
PlaybackPhase: TypeAlias = Literal["initial", "loop"]

DEFAULT_PLAYBACK_STRATEGY: PlaybackStrategy = "balanced"
PLAYBACK_STRATEGIES: tuple[PlaybackStrategy, ...] = (
    "fast-start",
    "balanced",
    "even-spread",
)


@dataclass(frozen=True)
class PlaybackOrders:
    """Initial and looping packet-index orders for a transfer."""

    initial_order: list[int]
    loop_order: list[int]

    def order_for(self, phase: PlaybackPhase) -> list[int]:
        """Return the order active in ``phase``."""
        return self.initial_order if phase == "initial" else self.loop_order


def normalize_playback_strategy(value: object) -> PlaybackStrategy:
    """Normalize persisted or untrusted strategy values to the stable default."""
    for strategy in PLAYBACK_STRATEGIES:
        if value == strategy:
            return strategy
    return DEFAULT_PLAYBACK_STRATEGY


def format_playback_strategy(value: PlaybackStrategy) -> str:
    """Human-readable strategy label used by the CLI status bar."""
    return {
        "fast-start": "Fast start",
        "even-spread": "Even spread",
        "balanced": "Balanced",
    }.get(value, "Balanced")


def _validate_packet_indexes(
    source_packet_indices: Sequence[int],
    repair_packet_indices: Sequence[int],
) -> None:
    seen: set[int] = set()
    for packet_index in [*source_packet_indices, *repair_packet_indices]:
        if not isinstance(packet_index, int) or packet_index < 0:
            raise ValueError(f"Invalid RaptorQ packet index: {packet_index!r}")
        if packet_index in seen:
            raise ValueError(f"Duplicate RaptorQ packet index: {packet_index}")
        seen.add(packet_index)


def iter_source_first(
    source_packet_indices: Sequence[int],
    repair_packet_indices: Sequence[int],
) -> Iterator[int]:
    """Yield all source indexes followed by all repair indexes."""
    _validate_packet_indexes(source_packet_indices, repair_packet_indices)
    yield from source_packet_indices
    yield from repair_packet_indices


def iter_evenly_interleaved(
    source_packet_indices: Sequence[int],
    repair_packet_indices: Sequence[int],
) -> Iterator[int]:
    """Yield an even source/repair spread using cumulative proportions.

    After each source packet, the repair count is accumulated.  Once the
    accumulated value reaches the source count, a repair packet is emitted and
    the source count is subtracted.  Source gaps therefore differ by at most
    one packet and every input index is yielded exactly once.
    """
    source = list(source_packet_indices)
    repair = list(repair_packet_indices)
    _validate_packet_indexes(source, repair)

    if not source:
        yield from repair
        return
    if not repair:
        yield from source
        return

    source_index = 0
    repair_index = 0
    accumulated_repair = 0
    while source_index < len(source):
        yield source[source_index]
        source_index += 1
        accumulated_repair += len(repair)
        while repair_index < len(repair) and accumulated_repair >= len(source):
            yield repair[repair_index]
            repair_index += 1
            accumulated_repair -= len(source)

    # Keep the result total and deterministic for synthetic metadata too.
    yield from repair[repair_index:]


def create_playback_orders(
    source_packet_indices: Sequence[int],
    repair_packet_indices: Sequence[int],
    strategy: PlaybackStrategy = DEFAULT_PLAYBACK_STRATEGY,
) -> PlaybackOrders:
    """Build the initial and looping orders for a playback strategy."""
    normalized = normalize_playback_strategy(strategy)
    source_first = list(iter_source_first(source_packet_indices, repair_packet_indices))
    even_spread = list(iter_evenly_interleaved(source_packet_indices, repair_packet_indices))

    initial_order = even_spread if normalized == "even-spread" else source_first
    loop_order = source_first if normalized == "fast-start" else even_spread
    return PlaybackOrders(initial_order=initial_order, loop_order=loop_order)


def iter_playback_window(
    orders: PlaybackOrders,
    active_phase: PlaybackPhase,
    parallel_count: int,
    start_frame_index: int,
    window_frame_count: int,
) -> Iterator[int]:
    """Yield canonical packet indexes for a render window in display order.

    An initial-phase window that crosses the first cycle boundary uses the
    loop order for its wrapped portion, so ``balanced`` can pre-render its
    first repair-spread loop.
    """
    if not isinstance(parallel_count, int) or parallel_count <= 0:
        raise ValueError(f"Invalid parallel QR count: {parallel_count}")
    if not isinstance(start_frame_index, int) or start_frame_index < 0:
        raise ValueError(f"Invalid playback start frame: {start_frame_index}")
    if not isinstance(window_frame_count, int) or window_frame_count < 0:
        raise ValueError(f"Invalid playback window frame count: {window_frame_count}")
    if len(orders.initial_order) != len(orders.loop_order):
        raise ValueError("RaptorQ initial and loop orders must have the same length.")
    if not orders.initial_order or window_frame_count == 0:
        return

    display_frame_count = -(-len(orders.initial_order) // parallel_count)
    seen: set[int] = set()
    for offset in range(window_frame_count):
        absolute_frame_index = start_frame_index + offset
        use_loop = active_phase == "loop" or absolute_frame_index >= display_frame_count
        order = orders.loop_order if use_loop else orders.initial_order
        normalized_frame_index = absolute_frame_index % display_frame_count
        first_packet_position = normalized_frame_index * parallel_count
        for tile_index in range(parallel_count):
            position = first_packet_position + tile_index
            if position >= len(order):
                continue
            packet_index = order[position]
            if packet_index in seen:
                continue
            seen.add(packet_index)
            yield packet_index


def playback_window_indices(
    orders: PlaybackOrders,
    active_phase: PlaybackPhase,
    parallel_count: int,
    start_frame_index: int,
    window_frame_count: int,
) -> list[int]:
    """List form of :func:`iter_playback_window`."""
    return list(
        iter_playback_window(
            orders,
            active_phase,
            parallel_count,
            start_frame_index,
            window_frame_count,
        )
    )


def iter_looping_frames(orders: PlaybackOrders) -> Iterator[int]:
    """Yield the loop order forever (terminal/GIF playback helper)."""
    if not orders.loop_order:
        return
    while True:
        yield from orders.loop_order
