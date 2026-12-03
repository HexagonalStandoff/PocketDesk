"""Self-contained QR Code generator (Byte mode, EC Level M, Versions 1-6)."""

from __future__ import annotations

from typing import Sequence

# GF(256) lookup tables for primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11d)
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coeff in enumerate(poly):
            nxt[j] ^= coeff
            nxt[j + 1] ^= _gf_mul(coeff, root)
        poly = nxt
    return poly


def _rs_remainder(data: Sequence[int], ec_count: int) -> list[int]:
    gen = _rs_generator_poly(ec_count)
    buf = list(data) + [0] * ec_count
    for i in range(len(data)):
        factor = buf[i]
        if factor != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], factor)
    return buf[len(data) :]


# ISO/IEC 18004 Level M specs for Versions 1..6:
# (version, size, max_bytes, num_blocks, data_per_block, ec_per_block, align_positions)
_VERSION_SPECS: list[tuple[int, int, int, int, int, int, list[int]]] = [
    (1, 21, 14, 1, 16, 10, []),
    (2, 25, 26, 1, 28, 16, [6, 18]),
    (3, 29, 42, 1, 44, 26, [6, 22]),
    (4, 33, 62, 2, 32, 18, [6, 26]),
    (5, 37, 84, 2, 43, 24, [6, 30]),
    (6, 41, 106, 4, 27, 16, [6, 34]),
]

_MASK_FNS = [
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: ((r // 2) + (c // 3)) % 2 == 0,
    lambda r, c: ((r * c) % 2) + ((r * c) % 3) == 0,
    lambda r, c: (((r * c) % 2) + ((r * c) % 3)) % 2 == 0,
    lambda r, c: (((r + c) % 2) + ((r * c) % 3)) % 2 == 0,
]


def _format_bits(mask_id: int) -> int:
    # EC Level M = 0b00
    data = (0b00 << 3) | (mask_id & 0b111)
    rem = data << 10
    gen = 0b10100110111
    for bit in range(14, 9, -1):
        if rem & (1 << bit):
            rem ^= gen << (bit - 10)
    return ((data << 10) | rem) ^ 0b101010000010010


def _penalty_score(grid: list[list[int]]) -> int:
    n = len(grid)
    score = 0

    # Rule 1: 5+ consecutive same-color modules in row/col
    for r in range(n):
        run = 1
        for c in range(1, n):
            if grid[r][c] == grid[r][c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)

    for c in range(n):
        run = 1
        for r in range(1, n):
            if grid[r][c] == grid[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)

    # Rule 2: 2x2 blocks of same color
    for r in range(n - 1):
        for c in range(n - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3

    # Rule 3: finder-like patterns 10111010000 or 00001011101
    p1 = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0]
    p2 = [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1]
    for r in range(n):
        row = grid[r]
        for c in range(n - 10):
            seg = row[c : c + 11]
            if seg == p1 or seg == p2:
                score += 40
    for c in range(n):
        for r in range(n - 10):
            seg = [grid[r + k][c] for k in range(11)]
            if seg == p1 or seg == p2:
                score += 40

    # Rule 4: dark module ratio deviation from 50%
    dark = sum(sum(row) for row in grid)
    pct = (dark * 100) // (n * n)
    prev5 = abs(pct - (pct % 5) - 50) // 5
    next5 = abs(pct + (5 - (pct % 5)) - 50) // 5
    score += min(prev5, next5) * 10
    return score


def encode_qr_matrix(text: str) -> list[list[bool]]:
    """Encode UTF-8 text into a QR matrix (True = dark module)."""
    payload = text.encode("utf-8")
    spec = None
    for candidate in _VERSION_SPECS:
        if len(payload) <= candidate[2]:
            spec = candidate
            break
    if spec is None:
        raise ValueError(f"QR payload too long ({len(payload)} bytes; max 106)")

    version, size, _, num_blocks, data_per_block, ec_per_block, align_pos = spec
    total_data_cw = num_blocks * data_per_block

    # Encode bit stream: Mode 0100 (Byte), 8-bit length (for V1..V9), payload bytes
    bits: list[int] = []

    def push_bits(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push_bits(0b0100, 4)
    push_bits(len(payload), 8)
    for b in payload:
        push_bits(b, 8)

    # Terminator up to 4 zero bits
    max_bits = total_data_cw * 8
    term = min(4, max_bits - len(bits))
    bits.extend([0] * term)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_cw: list[int] = []
    for i in range(0, len(bits), 8):
        byte = 0
        for j in range(8):
            byte = (byte << 1) | bits[i + j]
        data_cw.append(byte)

    pad_bytes = (0xEC, 0x11)
    pad_idx = 0
    while len(data_cw) < total_data_cw:
        data_cw.append(pad_bytes[pad_idx % 2])
        pad_idx += 1

    # Split into blocks and compute RS EC codewords
    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    for b in range(num_blocks):
        block = data_cw[b * data_per_block : (b + 1) * data_per_block]
        data_blocks.append(block)
        ec_blocks.append(_rs_remainder(block, ec_per_block))

    # Interleave codewords
    interleaved: list[int] = []
    for i in range(data_per_block):
        for b in range(num_blocks):
            interleaved.append(data_blocks[b][i])
    for i in range(ec_per_block):
        for b in range(num_blocks):
            interleaved.append(ec_blocks[b][i])

    bitstream: list[int] = []
    for cw in interleaved:
        for shift in range(7, -1, -1):
            bitstream.append((cw >> shift) & 1)

    # Build base matrix and reserved mask
    base = [[0] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_fn(r: int, c: int, val: int) -> None:
        base[r][c] = val
        reserved[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    if 0 <= dr <= 6 and 0 <= dc <= 6:
                        on = (
                            dr in (0, 6)
                            or dc in (0, 6)
                            or (2 <= dr <= 4 and 2 <= dc <= 4)
                        )
                        set_fn(r, c, 1 if on else 0)
                    else:
                        set_fn(r, c, 0)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Alignment patterns
    for ar in align_pos:
        for ac in align_pos:
            if reserved[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    on = abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0)
                    set_fn(ar + dr, ac + dc, 1 if on else 0)

    # Timing patterns
    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        if not reserved[6][i]:
            set_fn(6, i, val)
        if not reserved[i][6]:
            set_fn(i, 6, val)

    # Dark module
    set_fn(4 * version + 9, 8, 1)

    # Reserve format info areas
    for i in range(9):
        if not reserved[8][i]:
            reserved[8][i] = True
        if not reserved[i][8]:
            reserved[i][8] = True
    for i in range(size - 8, size):
        reserved[8][i] = True
    for i in range(size - 7, size):
        reserved[i][8] = True

    # Place data bits in upward/downward zigzag
    bit_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        row_range = range(size - 1, -1, -1) if upward else range(size)
        for r in row_range:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    if bit_idx < len(bitstream):
                        base[r][c] = bitstream[bit_idx]
                        bit_idx += 1
                    else:
                        base[r][c] = 0
        upward = not upward
        col -= 2

    # Evaluate all 8 masks and choose lowest penalty
    best_grid: list[list[int]] | None = None
    best_score = 10**9
    for mask_id, mask_fn in enumerate(_MASK_FNS):
        grid = [row[:] for row in base]
        for r in range(size):
            for c in range(size):
                if not reserved[r][c] and mask_fn(r, c):
                    grid[r][c] ^= 1

        fmt = _format_bits(mask_id)
        for i in range(15):
            bit = (fmt >> (14 - i)) & 1
            # Copy 1: around top-left finder
            if i < 6:
                grid[8][i] = bit
            elif i == 6:
                grid[8][7] = bit
            elif i == 7:
                grid[8][8] = bit
            elif i == 8:
                grid[7][8] = bit
            else:
                grid[14 - i][8] = bit

            # Copy 2: bottom-left + top-right
            if i < 7:
                grid[size - 1 - i][8] = bit
            else:
                grid[8][size - 15 + i] = bit

        score = _penalty_score(grid)
        if score < best_score:
            best_score = score
            best_grid = grid

    assert best_grid is not None
    return [[bool(cell) for cell in row] for row in best_grid]


def qr_to_svg(text: str, quiet_zone: int = 2) -> str:
    """Render a QR code as a crisp, self-contained SVG string."""
    matrix = encode_qr_matrix(text)
    n = len(matrix)
    total = n + quiet_zone * 2
    rects: list[str] = []
    for r, row in enumerate(matrix):
        for c, dark in enumerate(row):
            if dark:
                rects.append(f'<rect x="{c + quiet_zone}" y="{r + quiet_zone}" width="1" height="1"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'shape-rendering="crispEdges" role="img" aria-label="Pairing QR Code">'
        f'<rect width="{total}" height="{total}" fill="#ffffff"/>'
        f'<g fill="#0b0d10">{"".join(rects)}</g></svg>'
    )


def qr_to_terminal(text: str, quiet_zone: int = 1) -> str:
    """Render a compact QR code for UTF-8 terminals using Unicode half-blocks."""
    matrix = encode_qr_matrix(text)
    n = len(matrix)
    padded: list[list[bool]] = []
    pad_row = [False] * (n + quiet_zone * 2)
    for _ in range(quiet_zone):
        padded.append(pad_row)
    for row in matrix:
        padded.append([False] * quiet_zone + row + [False] * quiet_zone)
    for _ in range(quiet_zone):
        padded.append(pad_row)

    lines: list[str] = []
    # Invert so light modules render as bright blocks on dark terminals
    for r in range(0, len(padded), 2):
        top = padded[r]
        bot = padded[r + 1] if r + 1 < len(padded) else [False] * len(top)
        chars: list[str] = []
        for t, b in zip(top, bot):
            # Dark QR module = space (dark background), light quiet/module = white block
            if not t and not b:
                chars.append("█")
            elif not t and b:
                chars.append("▀")
            elif t and not b:
                chars.append("▄")
            else:
                chars.append(" ")
        lines.append("".join(chars))
    return "\n".join(lines)
