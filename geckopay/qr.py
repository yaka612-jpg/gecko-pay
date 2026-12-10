"""Pure-Python ISO/IEC 18004 QR Code (Byte mode, Level L, Versions 1-12) SVG generator."""

from __future__ import annotations

from html import escape

# GF(256) tables with primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11D)
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coeff in enumerate(poly):
            nxt[j] ^= coeff
            nxt[j + 1] ^= _gf_mul(coeff, root)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    res = list(data) + [0] * ec_len
    for i in range(len(data)):
        factor = res[i]
        if factor != 0:
            for j in range(1, len(gen)):
                res[i + j] ^= _gf_mul(gen[j], factor)
    return res[len(data) :]


# Level L parameters for Versions 1..12:
# (total_codewords, ec_per_block, group1_blocks, group1_data, group2_blocks, group2_data, align_coords)
_VERSION_SPEC: dict[int, tuple[int, int, int, int, int, int, list[int]]] = {
    1: (26, 7, 1, 19, 0, 0, []),
    2: (44, 10, 1, 34, 0, 0, [6, 18]),
    3: (70, 15, 1, 55, 0, 0, [6, 22]),
    4: (100, 20, 1, 80, 0, 0, [6, 26]),
    5: (134, 26, 1, 108, 0, 0, [6, 30]),
    6: (172, 18, 2, 68, 0, 0, [6, 34]),
    7: (196, 20, 2, 78, 0, 0, [6, 22, 38]),
    8: (242, 24, 2, 97, 0, 0, [6, 24, 42]),
    9: (292, 30, 2, 116, 0, 0, [6, 26, 46]),
    10: (346, 18, 2, 68, 2, 69, [6, 28, 50]),
    11: (404, 20, 4, 81, 0, 0, [6, 30, 54]),
    12: (466, 24, 2, 92, 2, 93, [6, 32, 58]),
}

# Precomputed 15-bit format strings for Level L (01) and masks 0..7, XORed with 0x5412
_FORMAT_STRINGS_L = [
    0x77C4,
    0x72F3,
    0x7DAA,
    0x789D,
    0x662F,
    0x6318,
    0x6C41,
    0x6976,
]

# 18-bit version info strings for Versions 7..12
_VERSION_INFO = {
    7: 0x07C94,
    8: 0x085BC,
    9: 0x09A99,
    10: 0x0A4D3,
    11: 0x0BBF6,
    12: 0x0C762,
}


def _choose_version(byte_len: int) -> int:
    for ver in range(1, 13):
        _, _, g1b, g1d, g2b, g2d, _ = _VERSION_SPEC[ver]
        total_data_bytes = g1b * g1d + g2b * g2d
        header_bits = 4 + (8 if ver < 10 else 16)
        usable_bytes = (total_data_bytes * 8 - header_bits) // 8
        if byte_len <= usable_bytes:
            return ver
    raise ValueError("Payload too long for QR Version 1-12 (max ~365 bytes).")


def _encode_codewords(payload: bytes, ver: int) -> list[int]:
    _, ec_len, g1b, g1d, g2b, g2d, _ = _VERSION_SPEC[ver]
    total_data_bytes = g1b * g1d + g2b * g2d

    bits: list[int] = []

    def push_bits(val: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            bits.append((val >> shift) & 1)

    # Byte mode = 0100
    push_bits(0b0100, 4)
    push_bits(len(payload), 8 if ver < 10 else 16)
    for b in payload:
        push_bits(b, 8)

    capacity_bits = total_data_bytes * 8
    terminator = min(4, capacity_bits - len(bits))
    push_bits(0, terminator)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_bytes: list[int] = []
    for i in range(0, len(bits), 8):
        byte_val = 0
        for bit in bits[i : i + 8]:
            byte_val = (byte_val << 1) | bit
        data_bytes.append(byte_val)

    pad_cycle = (0xEC, 0x11)
    idx = 0
    while len(data_bytes) < total_data_bytes:
        data_bytes.append(pad_cycle[idx % 2])
        idx += 1

    # Split into RS blocks
    blocks_data: list[list[int]] = []
    blocks_ec: list[list[int]] = []
    offset = 0
    for count, size in ((g1b, g1d), (g2b, g2d)):
        for _ in range(count):
            blk = data_bytes[offset : offset + size]
            offset += size
            blocks_data.append(blk)
            blocks_ec.append(_rs_remainder(blk, ec_len))

    # Interleave data & EC codewords
    interleaved: list[int] = []
    max_data = max(len(b) for b in blocks_data)
    for i in range(max_data):
        for blk in blocks_data:
            if i < len(blk):
                interleaved.append(blk[i])
    for i in range(ec_len):
        for ec in blocks_ec:
            interleaved.append(ec[i])
    return interleaved


def _build_base_matrix(ver: int) -> tuple[list[list[int | None]], list[list[bool]]]:
    size = 17 + 4 * ver
    grid: list[list[int | None]] = [[None] * size for _ in range(size)]
    reserved: list[list[bool]] = [[False] * size for _ in range(size)]

    def set_mod(r: int, c: int, val: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = val
            reserved[r][c] = True

    def place_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if dr in (-1, 7) or dc in (-1, 7):
                    set_mod(r, c, 0)
                elif dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4):
                    set_mod(r, c, 1)
                else:
                    set_mod(r, c, 0)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Alignment patterns
    coords = _VERSION_SPEC[ver][6]
    for r_center in coords:
        for c_center in coords:
            if reserved[r_center][c_center]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = 1 if (abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0)) else 0
                    set_mod(r_center + dr, c_center + dc, val)

    # Timing patterns
    for i in range(8, size - 8):
        bit = 1 if i % 2 == 0 else 0
        if not reserved[6][i]:
            set_mod(6, i, bit)
        if not reserved[i][6]:
            set_mod(i, 6, bit)

    # Dark module
    set_mod(4 * ver + 9, 8, 1)

    # Reserve format info cells
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
        reserved[size - 1 - i][8] = True

    # Version info for v >= 7
    if ver >= 7:
        vbits = _VERSION_INFO[ver]
        for i in range(18):
            bit = (vbits >> i) & 1
            r = i // 3
            c = size - 11 + (i % 3)
            set_mod(r, c, bit)
            set_mod(c, r, bit)

    return grid, reserved


def _apply_data(grid: list[list[int | None]], reserved: list[list[bool]], codewords: list[int]) -> None:
    size = len(grid)
    bit_idx = 0
    total_bits = len(codewords) * 8

    col = size - 1
    going_up = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if going_up else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if reserved[r][c]:
                    continue
                if bit_idx < total_bits:
                    cw = codewords[bit_idx >> 3]
                    bit = (cw >> (7 - (bit_idx & 7))) & 1
                    bit_idx += 1
                else:
                    bit = 0
                grid[r][c] = bit
        col -= 2
        going_up = not going_up


def _mask_condition(mask_id: int, r: int, c: int) -> bool:
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask_id == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask_id == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _place_format_info(mat: list[list[int]], mask_id: int) -> None:
    size = len(mat)
    fmt = _FORMAT_STRINGS_L[mask_id]
    for i in range(6):
        mat[8][i] = (fmt >> (14 - i)) & 1
    mat[8][7] = (fmt >> 8) & 1
    mat[8][8] = (fmt >> 7) & 1
    mat[7][8] = (fmt >> 6) & 1
    for i in range(6):
        mat[5 - i][8] = (fmt >> (5 - i)) & 1

    for i in range(8):
        mat[8][size - 1 - i] = (fmt >> i) & 1
    for i in range(7):
        mat[size - 7 + i][8] = (fmt >> (14 - i)) & 1


def _penalty_score(mat: list[list[int]]) -> int:
    size = len(mat)
    score = 0
    # Rule 1: adjacent runs >= 5
    for r in range(size):
        run = 1
        for c in range(1, size):
            if mat[r][c] == mat[r][c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    for c in range(size):
        run = 1
        for r in range(1, size):
            if mat[r][c] == mat[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    # Rule 2: 2x2 blocks
    for r in range(size - 1):
        for c in range(size - 1):
            v = mat[r][c]
            if v == mat[r][c + 1] == mat[r + 1][c] == mat[r + 1][c + 1]:
                score += 3
    return score


def encode_qr_matrix(text: str) -> list[list[int]]:
    """Encode UTF-8 text into a 2D QR module matrix (1 = dark, 0 = light)."""
    payload = text.encode("utf-8")
    ver = _choose_version(len(payload))
    codewords = _encode_codewords(payload, ver)
    base_grid, reserved = _build_base_matrix(ver)
    _apply_data(base_grid, reserved, codewords)

    size = len(base_grid)
    best_mat: list[list[int]] | None = None
    best_score = 10**9

    for mask_id in range(8):
        cand: list[list[int]] = [[0] * size for _ in range(size)]
        for r in range(size):
            for c in range(size):
                val = base_grid[r][c] or 0
                if not reserved[r][c] and _mask_condition(mask_id, r, c):
                    val ^= 1
                cand[r][c] = val
        _place_format_info(cand, mask_id)
        sc = _penalty_score(cand)
        if sc < best_score:
            best_score = sc
            best_mat = cand

    assert best_mat is not None
    return best_mat


def render_qr_svg(text: str, box_size: int = 4, quiet: int = 3) -> str:
    """Render text as a clean, scannable SVG QR code string."""
    mat = encode_qr_matrix(text)
    n = len(mat)
    dim = (n + quiet * 2) * box_size
    rects: list[str] = []
    for r, row in enumerate(mat):
        for c, bit in enumerate(row):
            if bit:
                x = (c + quiet) * box_size
                y = (r + quiet) * box_size
                rects.append(f'<rect x="{x}" y="{y}" width="{box_size}" height="{box_size}"/>')
    title = escape(text[:120])
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{dim}" height="{dim}" role="img" aria-label="QR code for {title}">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<g fill="#0f172a">{"".join(rects)}</g></svg>'
    )
