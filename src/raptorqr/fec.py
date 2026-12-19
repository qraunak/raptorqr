"""RaptorQ forward error correction over the PyPI ``raptorq`` wheel.

The wheel (cberner's PyO3 binding) exposes only
``Encoder.with_defaults(data, mtu)`` / ``Decoder.with_defaults(length, mtu)``.
Those derive an ``ObjectTransmissionInformation`` with the symbol size rounded
down to the symbol alignment (8 bytes for MTU >= 64) and a sub-block count
chosen from a 10 MiB decoder memory budget.

Upstream RaptorQR instead builds the OTI explicitly with
``symbol_size = MTU - 4``, one sub-block and alignment 1.  The RaptorQ code is
linear over symbol bytes and its coefficient matrices depend only on the source
symbol count ``K`` and the encoding symbol id, so both parameterisations can be
reconciled:

* encode: pad to whole symbols and, when the wheel picks several sub-blocks,
  pre-apply the inverse sub-block interleaving so the emitted symbols are in
  upstream's contiguous layout;
* decode: pad upstream symbols up to the wheel symbol size, decode, then apply
  the sub-block interleaving and strip the padding.

The OTI derivation below is a faithful port of
``ObjectTransmissionInformation::generate_encoding_parameters`` (decoder memory
requirement 10 MiB).
"""

from __future__ import annotations

from dataclasses import dataclass

import raptorq

MAX_SOURCE_SYMBOLS_PER_BLOCK = 56_403
DECODER_MEMORY_REQUIREMENT = 10 * 1024 * 1024
PAYLOAD_ID_BYTES = 4
MIN_RAPTORQ_REPAIR_PERCENT = 0
MAX_RAPTORQ_REPAIR_PERCENT = 100
DEFAULT_RAPTORQ_REPAIR_PERCENT = 10

# K' values from RFC 6330 table 2 as shipped by the raptorq crate
# (`SYSTEMATIC_INDICES_AND_PARAMETERS`).
_KPRIMES: tuple[int, ...] = (
    10,
    12,
    18,
    20,
    26,
    30,
    32,
    36,
    42,
    46,
    48,
    49,
    55,
    60,
    62,
    69,
    75,
    84,
    88,
    91,
    95,
    97,
    101,
    114,
    119,
    125,
    127,
    138,
    140,
    149,
    153,
    160,
    166,
    168,
    179,
    181,
    185,
    187,
    200,
    213,
    217,
    225,
    236,
    242,
    248,
    257,
    263,
    269,
    280,
    295,
    301,
    305,
    324,
    337,
    341,
    347,
    355,
    362,
    368,
    372,
    380,
    385,
    393,
    405,
    418,
    428,
    434,
    447,
    453,
    466,
    478,
    486,
    491,
    497,
    511,
    526,
    532,
    542,
    549,
    557,
    563,
    573,
    580,
    588,
    594,
    600,
    606,
    619,
    633,
    640,
    648,
    666,
    675,
    685,
    693,
    703,
    718,
    728,
    736,
    747,
    759,
    778,
    792,
    802,
    811,
    821,
    835,
    845,
    860,
    870,
    891,
    903,
    913,
    926,
    938,
    950,
    963,
    977,
    989,
    1002,
    1020,
    1032,
    1050,
    1074,
    1085,
    1099,
    1111,
    1136,
    1152,
    1169,
    1183,
    1205,
    1220,
    1236,
    1255,
    1269,
    1285,
    1306,
    1347,
    1361,
    1389,
    1404,
    1420,
    1436,
    1461,
    1477,
    1502,
    1522,
    1539,
    1561,
    1579,
    1600,
    1616,
    1649,
    1673,
    1698,
    1716,
    1734,
    1759,
    1777,
    1800,
    1824,
    1844,
    1863,
    1887,
    1906,
    1926,
    1954,
    1979,
    2005,
    2040,
    2070,
    2103,
    2125,
    2152,
    2195,
    2217,
    2247,
    2278,
    2315,
    2339,
    2367,
    2392,
    2416,
    2447,
    2473,
    2502,
    2528,
    2565,
    2601,
    2640,
    2668,
    2701,
    2737,
    2772,
    2802,
    2831,
    2875,
    2906,
    2938,
    2979,
    3015,
    3056,
    3101,
    3151,
    3186,
    3224,
    3265,
    3299,
    3344,
    3387,
    3423,
    3466,
    3502,
    3539,
    3579,
    3616,
    3658,
    3697,
    3751,
    3792,
    3840,
    3883,
    3924,
    3970,
    4015,
    4069,
    4112,
    4165,
    4207,
    4252,
    4318,
    4365,
    4418,
    4468,
    4513,
    4567,
    4626,
    4681,
    4731,
    4780,
    4838,
    4901,
    4954,
    5008,
    5063,
    5116,
    5172,
    5225,
    5279,
    5334,
    5391,
    5449,
    5506,
    5566,
    5637,
    5694,
    5763,
    5823,
    5896,
    5975,
    6039,
    6102,
    6169,
    6233,
    6296,
    6363,
    6427,
    6518,
    6589,
    6655,
    6730,
    6799,
    6878,
    6956,
    7033,
    7108,
    7185,
    7281,
    7360,
    7445,
    7520,
    7596,
    7675,
    7770,
    7855,
    7935,
    8030,
    8111,
    8194,
    8290,
    8377,
    8474,
    8559,
    8654,
    8744,
    8837,
    8928,
    9019,
    9111,
    9206,
    9303,
    9400,
    9497,
    9601,
    9708,
    9813,
    9916,
    10017,
    10120,
    10241,
    10351,
    10458,
    10567,
    10676,
    10787,
    10899,
    11015,
    11130,
    11245,
    11358,
    11475,
    11590,
    11711,
    11829,
    11956,
    12087,
    12208,
    12333,
    12460,
    12593,
    12726,
    12857,
    13002,
    13143,
    13284,
    13417,
    13558,
    13695,
    13833,
    13974,
    14115,
    14272,
    14415,
    14560,
    14713,
    14862,
    15011,
    15170,
    15325,
    15496,
    15651,
    15808,
    15977,
    16161,
    16336,
    16505,
    16674,
    16851,
    17024,
    17195,
    17376,
    17559,
    17742,
    17929,
    18116,
    18309,
    18503,
    18694,
    18909,
    19126,
    19325,
    19539,
    19740,
    19939,
    20152,
    20355,
    20564,
    20778,
    20988,
    21199,
    21412,
    21629,
    21852,
    22073,
    22301,
    22536,
    22779,
    23010,
    23252,
    23491,
    23730,
    23971,
    24215,
    24476,
    24721,
    24976,
    25230,
    25493,
    25756,
    26022,
    26291,
    26566,
    26838,
    27111,
    27392,
    27682,
    27959,
    28248,
    28548,
    28845,
    29138,
    29434,
    29731,
    30037,
    30346,
    30654,
    30974,
    31285,
    31605,
    31948,
    32272,
    32601,
    32932,
    33282,
    33623,
    33961,
    34302,
    34654,
    35031,
    35395,
    35750,
    36112,
    36479,
    36849,
    37227,
    37606,
    37992,
    38385,
    38787,
    39176,
    39576,
    39980,
    40398,
    40816,
    41226,
    41641,
    42067,
    42490,
    42916,
    43388,
    43840,
    44279,
    44729,
    45183,
    45638,
    46104,
    46574,
    47047,
    47523,
    48007,
    48489,
    48976,
    49470,
    49978,
    50511,
    51017,
    51530,
    52062,
    52586,
    53114,
    53650,
    54188,
    54735,
    55289,
    55843,
    56403,
)


class FECError(RuntimeError):
    """Raised when RaptorQ parameters are invalid or a packet cannot be decoded."""


@dataclass(frozen=True)
class OTIParameters:
    """Object transmission information fields that affect the RaptorQ code."""

    symbol_size: int
    source_blocks: int
    sub_blocks: int
    alignment: int


@dataclass(frozen=True)
class RaptorQEncoded:
    """Serialized RaptorQ packets plus index metadata."""

    packets: list[bytes]
    source_packet_indices: list[int]
    repair_packet_indices: list[int]
    data_length: int
    #: Serialized RaptorQ payload length (4-byte Payload ID + symbol).
    symbol_size: int
    total_generations: int


def _ceil_div(value: int, divisor: int) -> int:
    if value == 0:
        return 0
    return (value - 1) // divisor + 1


def _partition(total: int, parts: int) -> tuple[int, int, int, int]:
    """RFC 6330 ``Partition[I, J]``: (large, small, num_large, num_small)."""
    if parts <= 0:
        raise FECError(f"Cannot partition {total} into {parts} parts")
    large = _ceil_div(total, parts)
    small = total // parts
    num_large = total - small * parts
    num_small = parts - num_large
    return large, small, num_large, num_small


def _kl(n: int, symbol_size: int, alignment: int) -> int:
    bound = DECODER_MEMORY_REQUIREMENT // (alignment * _ceil_div(symbol_size, alignment * n))
    for kprime in reversed(_KPRIMES):
        if kprime <= bound:
            return kprime
    raise FECError(f"No RFC 6330 K' fits decoder memory bound {bound}")


def derive_oti(transfer_length: int, maximum_transmission_unit: int) -> OTIParameters:
    """Port of ``ObjectTransmissionInformation::with_defaults`` (10 MiB budget)."""
    if transfer_length <= 0:
        raise FECError("RaptorQ requires a non-empty transfer")
    if maximum_transmission_unit < 1:
        raise FECError(f"RaptorQ symbol size must be positive, got {maximum_transmission_unit}")
    if maximum_transmission_unit >= 64:
        alignment, sub_symbol_size = 8, 8
    else:
        alignment, sub_symbol_size = 1, 1

    symbol_size = maximum_transmission_unit - (maximum_transmission_unit % alignment)
    if symbol_size <= 0:
        raise FECError(f"Invalid RaptorQ symbol size derived from MTU {maximum_transmission_unit}")

    kt = _ceil_div(transfer_length, symbol_size)
    n_max = symbol_size // (sub_symbol_size * alignment)
    if n_max < 1:
        raise FECError(f"RaptorQ MTU {maximum_transmission_unit} is too small")

    source_blocks = _ceil_div(kt, _kl(n_max, symbol_size, alignment))
    sub_blocks = 1
    for candidate in range(1, n_max + 1):
        sub_blocks = candidate
        if _ceil_div(kt, source_blocks) <= _kl(candidate, symbol_size, alignment):
            break

    return OTIParameters(
        symbol_size=symbol_size,
        source_blocks=source_blocks,
        sub_blocks=sub_blocks,
        alignment=alignment,
    )


def wheel_symbol_size(max_transport_payload_size: int) -> int:
    """Largest symbol size the wheel can derive without exceeding the MTU.

    The wheel's ``maximum_transmission_unit`` argument is really a cap on the
    *symbol* size: it rounds the value down to the symbol alignment and the
    serialized packet is 4 bytes larger.  This returns the largest symbol size
    such that ``4 + symbol_size <= max_transport_payload_size``.
    """
    if max_transport_payload_size <= PAYLOAD_ID_BYTES:
        raise FECError(
            "RaptorQ transport payload size must be greater than the 4-byte "
            f"Payload ID, got {max_transport_payload_size}"
        )
    candidate = max_transport_payload_size - PAYLOAD_ID_BYTES
    if candidate < 64:
        return candidate
    return candidate - candidate % 8


def _block_symbol_counts(total_symbols: int, source_blocks: int) -> list[int]:
    large, small, num_large, num_small = _partition(total_symbols, source_blocks)
    return [large] * num_large + [small] * num_small


def _sub_block_shape(oti: OTIParameters) -> tuple[int, int, int, int]:
    return _partition(oti.symbol_size // oti.alignment, oti.sub_blocks)


def _pack_block(block: bytes, oti: OTIParameters, shape: tuple[int, int, int, int]) -> bytes:
    """Contiguous data -> interleaved symbols (crate ``create_symbols``)."""
    large, small, num_large, num_small = shape
    count = len(block) // oti.symbol_size
    out = bytearray(len(block))
    offset = 0
    symbol_offset = 0
    for sub_block in range(num_large + num_small):
        size = (large if sub_block < num_large else small) * oti.alignment
        for symbol_index in range(count):
            dest = symbol_index * oti.symbol_size + symbol_offset
            out[dest : dest + size] = block[offset : offset + size]
            offset += size
        symbol_offset += size
    return bytes(out)


def _unpack_block(block: bytes, oti: OTIParameters, shape: tuple[int, int, int, int]) -> bytes:
    """Interleaved symbols -> contiguous data (crate ``unpack_sub_blocks``)."""
    large, small, num_large, num_small = shape
    count = len(block) // oti.symbol_size
    out = bytearray(len(block))
    offset = 0
    symbol_offset = 0
    for sub_block in range(num_large + num_small):
        size = (large if sub_block < num_large else small) * oti.alignment
        for symbol_index in range(count):
            src = symbol_index * oti.symbol_size + symbol_offset
            out[offset : offset + size] = block[src : src + size]
            offset += size
        symbol_offset += size
    return bytes(out)


def _transform_blocks(data: bytes, oti: OTIParameters, *, pack: bool) -> bytes:
    """Apply the sub-block transform to every source block of full-block data."""
    if len(data) % oti.symbol_size != 0:
        raise FECError("Sub-block transform requires whole symbols")
    total_symbols = len(data) // oti.symbol_size
    blocks = _block_symbol_counts(total_symbols, oti.source_blocks)
    shape = _sub_block_shape(oti)
    out = bytearray()
    offset = 0
    for count in blocks:
        size = count * oti.symbol_size
        chunk = data[offset : offset + size]
        out += _pack_block(chunk, oti, shape) if pack else _unpack_block(chunk, oti, shape)
        offset += size
    return bytes(out)


def _repair_count(source_packets: int, repair_percent: int) -> int:
    return (source_packets * repair_percent + 99) // 100


def encode_raptorq(
    data: bytes,
    max_transport_payload_size: int = 201,
    repair_percent: int = DEFAULT_RAPTORQ_REPAIR_PERCENT,
) -> RaptorQEncoded:
    """Encode ``data`` into upstream-compatible RaptorQ transport payloads.

    ``max_transport_payload_size`` is the MTU: the serialized RaptorQ payload
    (4-byte Payload ID + symbol) fits in at most that many bytes.
    """
    if not data:
        raise FECError("RaptorQ requires non-empty data")
    if not (MIN_RAPTORQ_REPAIR_PERCENT <= repair_percent <= MAX_RAPTORQ_REPAIR_PERCENT):
        raise FECError(f"Invalid repair percent: {repair_percent}")

    symbol_size = wheel_symbol_size(max_transport_payload_size)
    oti = derive_oti(len(data), symbol_size)

    total_symbols = _ceil_div(len(data), symbol_size)
    padded_length = total_symbols * symbol_size
    padded = data + bytes(padded_length - len(data))
    fed = padded if oti.sub_blocks == 1 else _transform_blocks(padded, oti, pack=False)

    encoder = raptorq.Encoder.with_defaults(fed, symbol_size)
    block_counts = _block_symbol_counts(total_symbols, oti.source_blocks)
    max_repair = max((_repair_count(count, repair_percent) for count in block_counts), default=0)
    raw_packets = [bytes(packet) for packet in encoder.get_encoded_packets(max_repair)]

    packets: list[bytes] = []
    source_indices: list[int] = []
    repair_indices: list[int] = []
    position = 0
    for count in block_counts:
        wanted_repair = _repair_count(count, repair_percent)
        for _ in range(count):
            source_indices.append(len(packets))
            packets.append(raw_packets[position])
            position += 1
        for _ in range(wanted_repair):
            repair_indices.append(len(packets))
            packets.append(raw_packets[position])
            position += 1
        position += max_repair - wanted_repair

    if position != len(raw_packets):
        raise FECError(
            f"RaptorQ packet accounting mismatch: consumed {position} of {len(raw_packets)}"
        )

    return RaptorQEncoded(
        packets=packets,
        source_packet_indices=source_indices,
        repair_packet_indices=repair_indices,
        data_length=len(data),
        symbol_size=symbol_size + PAYLOAD_ID_BYTES,
        total_generations=len(packets),
    )


class RaptorQDecoder:
    """Incremental decoder for upstream RaptorQ transport payloads."""

    def __init__(self, transfer_length: int, max_transport_payload_size: int) -> None:
        if transfer_length <= 0:
            raise FECError("RaptorQ requires a non-empty transfer")
        if max_transport_payload_size <= PAYLOAD_ID_BYTES:
            raise FECError(
                "RaptorQ transport payload size must be greater than the 4-byte "
                f"Payload ID, got {max_transport_payload_size}"
            )
        self._transfer_length = transfer_length
        self._wire_symbol_size = max_transport_payload_size - PAYLOAD_ID_BYTES
        self._source_symbols = _ceil_div(transfer_length, self._wire_symbol_size)

        # The wheel's "MTU" argument caps the symbol size.  Upstream symbols
        # must be padded to a symbol size the wheel accepts: any value below 64
        # works, otherwise the value must be a multiple of the 8-byte alignment.
        wire_symbol = self._wire_symbol_size
        wheel_symbol = wire_symbol if wire_symbol < 64 else ((wire_symbol + 7) // 8) * 8
        self._wheel_symbol_size = wheel_symbol

        padded_length = self._source_symbols * wheel_symbol
        self._oti = derive_oti(padded_length, wheel_symbol)
        self._decoder = raptorq.Decoder.with_defaults(padded_length, wheel_symbol)
        self._decoded: bool = False

    @property
    def transfer_length(self) -> int:
        """Original preprocessed payload length."""
        return self._transfer_length

    @property
    def max_transport_payload_size(self) -> int:
        """Wire payload size (Payload ID + symbol) of the packets being consumed."""
        return self._wire_symbol_size + PAYLOAD_ID_BYTES

    @property
    def source_symbols(self) -> int:
        """Number of source symbols in the upstream layout."""
        return self._source_symbols

    def push(self, packet: bytes) -> bytes | None:
        """Feed one serialized RaptorQ payload; return the data when complete."""
        if len(packet) != self._wire_symbol_size + PAYLOAD_ID_BYTES:
            raise FECError(
                f"RaptorQ payload size changed: expected "
                f"{self._wire_symbol_size + PAYLOAD_ID_BYTES}, got {len(packet)}"
            )
        if self._decoded:
            return None

        pad = self._wheel_symbol_size - self._wire_symbol_size
        padded = packet[:PAYLOAD_ID_BYTES] + packet[PAYLOAD_ID_BYTES:] + bytes(pad)
        result = self._decoder.decode(padded)
        if result is None:
            return None

        decoded = bytes(result)
        if self._oti.sub_blocks > 1:
            decoded = _transform_blocks(decoded, self._oti, pack=True)

        pieces = [
            decoded[index * self._wheel_symbol_size : (index + 1) * self._wheel_symbol_size][
                : self._wire_symbol_size
            ]
            for index in range(self._source_symbols)
        ]
        self._decoded = True
        return b"".join(pieces)[: self._transfer_length]
