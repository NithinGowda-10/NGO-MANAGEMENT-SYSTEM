"""
qr_code.py
----------
A small QR code generator written in plain Python (it needs NO extra package).

Why our own file?  The project only has to turn a short text such as the Volunteer ID
"VOL-7K3PQ2" into a QR picture, so a compact generator is enough and the project
keeps working without installing anything new.

How a QR code is made (the steps are numbered in the code below):
    1. Turn the text into bytes and add a small header (mode + length).
    2. Pick the smallest QR "version" (size) that can hold the data.
    3. Add error-correction bytes (Reed-Solomon) so the code can still be read
       when it is dirty, bent, or shown on a shiny phone screen.
    4. Draw the fixed patterns (3 big corner squares, timing lines, alignment squares).
    5. Place the data bits in the zig-zag order.
    6. Try the 8 "masks" and keep the one with the lowest penalty (easiest to scan).
    7. Draw the format information and (from version 7) the version information.

Public functions:
    make_qr_matrix(text, ecc="Q")          -> list of rows, True = dark square
    make_qr_png(text, scale=8, border=4)   -> PNG file content as bytes
"""

import struct
import zlib

# Error-correction levels: the number is how the QR standard writes the level in the format bits.
ECC_FORMAT_BITS = {"L": 1, "M": 0, "Q": 3, "H": 2}
ECC_INDEX = {"L": 0, "M": 1, "Q": 2, "H": 3}

# Tables from the QR standard for versions 1..10 (enough for IDs up to ~100 characters).
# Index: [ecc level][version - 1]
ECC_CODEWORDS_PER_BLOCK = (
    (7, 10, 15, 20, 26, 18, 20, 24, 30, 18),    # L
    (10, 16, 26, 18, 24, 16, 18, 22, 22, 26),   # M
    (13, 22, 18, 26, 18, 24, 18, 22, 20, 24),   # Q
    (17, 28, 22, 16, 22, 28, 26, 26, 24, 28),   # H
)
NUM_ERROR_CORRECTION_BLOCKS = (
    (1, 1, 1, 1, 1, 2, 2, 2, 2, 4),             # L
    (1, 1, 1, 2, 2, 4, 4, 4, 5, 5),             # M
    (1, 1, 2, 2, 4, 4, 6, 6, 8, 8),             # Q
    (1, 1, 2, 4, 4, 4, 5, 6, 8, 8),             # H
)
MIN_VERSION, MAX_VERSION = 1, 10


# ---------------------------------------------------------------- helpers

def _raw_data_modules(version):
    """How many squares of a QR of this version can hold data bits (the rest are fixed patterns)."""
    result = (16 * version + 128) * version + 64
    if version >= 2:
        num_align = version // 7 + 2
        result -= (25 * num_align - 10) * num_align - 55
        if version >= 7:
            result -= 36
    return result


def _data_codewords(version, ecc):
    e = ECC_INDEX[ecc]
    return (_raw_data_modules(version) // 8
            - ECC_CODEWORDS_PER_BLOCK[e][version - 1] * NUM_ERROR_CORRECTION_BLOCKS[e][version - 1])


def _alignment_positions(version):
    if version == 1:
        return []
    num_align = version // 7 + 2
    size = version * 4 + 17
    step = (version * 4 + num_align * 2 + 1) // (num_align * 2 - 2) * 2
    positions = [size - 7 - i * step for i in range(num_align - 1)] + [6]
    positions.reverse()
    return positions


# ---------------------------------------------------------------- Reed-Solomon error correction

def _gf_multiply(x, y):
    """Multiply two numbers in the field GF(256) used by QR codes."""
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree):
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_multiply(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_multiply(root, 0x02)
    return result


def _rs_remainder(data, divisor):
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_multiply(coef, factor)
    return result


# ---------------------------------------------------------------- the QR matrix

def _append_bits(bits, value, count):
    for i in range(count - 1, -1, -1):
        bits.append((value >> i) & 1)


def make_qr_matrix(text, ecc="Q"):
    """
    Build the QR code for 'text' and return it as a list of rows of True/False (True = dark).
    The smallest version that fits is chosen. Raises ValueError if the text is too long.
    """
    data = text.encode("utf-8")

    # ---- 1 + 2. header + choose the version
    version = None
    for v in range(MIN_VERSION, MAX_VERSION + 1):
        count_bits = 8 if v < 10 else 16                     # length field size for byte mode
        if 4 + count_bits + len(data) * 8 <= _data_codewords(v, ecc) * 8:
            version = v
            break
    if version is None:
        raise ValueError("The text is too long for this QR generator.")

    bits = []
    _append_bits(bits, 0x4, 4)                               # mode: byte
    _append_bits(bits, len(data), 8 if version < 10 else 16)
    for b in data:
        _append_bits(bits, b, 8)
    capacity_bits = _data_codewords(version, ecc) * 8
    _append_bits(bits, 0, min(4, capacity_bits - len(bits)))  # terminator
    _append_bits(bits, 0, -len(bits) % 8)                    # fill the last byte
    pad = 0xEC
    while len(bits) < capacity_bits:                         # padding bytes the standard asks for
        _append_bits(bits, pad, 8)
        pad ^= 0xEC ^ 0x11
    codewords = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]

    # ---- 3. error correction, then interleave the blocks
    e = ECC_INDEX[ecc]
    num_blocks = NUM_ERROR_CORRECTION_BLOCKS[e][version - 1]
    block_ecc_len = ECC_CODEWORDS_PER_BLOCK[e][version - 1]
    raw_codewords = _raw_data_modules(version) // 8
    num_short_blocks = num_blocks - raw_codewords % num_blocks
    short_block_len = raw_codewords // num_blocks
    divisor = _rs_divisor(block_ecc_len)
    blocks, k = [], 0
    for i in range(num_blocks):
        length = short_block_len - block_ecc_len + (0 if i < num_short_blocks else 1)
        block = codewords[k:k + length]
        k += length
        ecc_bytes = _rs_remainder(block, divisor)
        if i < num_short_blocks:
            block.append(0)                                  # placeholder so all blocks line up
        blocks.append(block + ecc_bytes)
    final = []
    for i in range(len(blocks[0])):
        for j, block in enumerate(blocks):
            if i != short_block_len - block_ecc_len or j >= num_short_blocks:
                final.append(block[i])

    # ---- 4. fixed patterns
    size = version * 4 + 17
    modules = [[False] * size for _ in range(size)]
    is_function = [[False] * size for _ in range(size)]

    def set_function(x, y, dark):
        modules[y][x] = dark
        is_function[y][x] = True

    for i in range(size):                                    # timing lines
        set_function(6, i, i % 2 == 0)
        set_function(i, 6, i % 2 == 0)

    def finder(cx, cy):                                      # the three big corner squares
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    dist = max(abs(dx), abs(dy))
                    set_function(x, y, dist not in (2, 4))
    finder(3, 3)
    finder(size - 4, 3)
    finder(3, size - 4)

    positions = _alignment_positions(version)
    for i, cx in enumerate(positions):                       # small alignment squares
        for j, cy in enumerate(positions):
            if (i == 0 and j == 0) or (i == 0 and j == len(positions) - 1) or (i == len(positions) - 1 and j == 0):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    set_function(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)

    def draw_format(mask):
        data_bits = (ECC_FORMAT_BITS[ecc] << 3) | mask
        rem = data_bits
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        value = ((data_bits << 10) | rem) ^ 0x5412
        get = lambda i: (value >> i) & 1 == 1
        for i in range(0, 6):
            set_function(8, i, get(i))
        set_function(8, 7, get(6))
        set_function(8, 8, get(7))
        set_function(7, 8, get(8))
        for i in range(9, 15):
            set_function(14 - i, 8, get(i))
        for i in range(0, 8):
            set_function(size - 1 - i, 8, get(i))
        for i in range(8, 15):
            set_function(8, size - 15 + i, get(i))
        set_function(8, size - 8, True)                      # the always-dark square

    draw_format(0)                                           # reserve the format areas

    if version >= 7:                                         # version information
        rem = version
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        value = (version << 12) | rem
        for i in range(18):
            dark = (value >> i) & 1 == 1
            a, b = size - 11 + i % 3, i // 3
            set_function(a, b, dark)
            set_function(b, a, dark)

    # ---- 5. place the data bits in the zig-zag order
    data_bits_list = []
    for byte in final:
        _append_bits(data_bits_list, byte, 8)
    i = 0
    for right in range(size - 1, 0, -2):
        if right <= 6:               # skip the vertical timing line (column 6) for all columns left of it
            right -= 1
        for vert in range(size):
            for j in range(2):
                x = right - j
                upward = ((right + 1) & 2) == 0
                y = (size - 1 - vert) if upward else vert
                if not is_function[y][x] and i < len(data_bits_list):
                    modules[y][x] = data_bits_list[i] == 1
                    i += 1

    # ---- 6. choose the best mask
    mask_rules = [
        lambda x, y: (x + y) % 2 == 0,
        lambda x, y: y % 2 == 0,
        lambda x, y: x % 3 == 0,
        lambda x, y: (x + y) % 3 == 0,
        lambda x, y: (x // 3 + y // 2) % 2 == 0,
        lambda x, y: x * y % 2 + x * y % 3 == 0,
        lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
        lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
    ]
    best_mask, best_score, best_modules = 0, None, None
    for mask in range(8):
        trial = [row[:] for row in modules]
        for y in range(size):
            for x in range(size):
                if not is_function[y][x] and mask_rules[mask](x, y):
                    trial[y][x] = not trial[y][x]
        score = _penalty(trial)
        if best_score is None or score < best_score:
            best_mask, best_score, best_modules = mask, score, trial
    modules = best_modules

    # ---- 7. write the final format information (now that the mask is known)
    draw_format(best_mask)        # set_function writes into the chosen 'modules'
    return modules


def _penalty(m):
    """A lower score means a QR that is easier for a camera to read (standard rules 1-4)."""
    size = len(m)
    score = 0
    lines = [row for row in m] + [[m[y][x] for y in range(size)] for x in range(size)]
    for line in lines:                                       # rule 1: long runs of one colour
        run = 1
        for i in range(1, size):
            if line[i] == line[i - 1]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    for y in range(size - 1):                                # rule 2: 2x2 blocks of one colour
        for x in range(size - 1):
            if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                score += 3
    pattern_a = "10111010000"                                # rule 3: look-alikes of the corner squares
    pattern_b = "00001011101"
    for line in lines:
        text = "".join("1" if v else "0" for v in line)
        for pattern in (pattern_a, pattern_b):
            start = text.find(pattern)
            while start != -1:
                score += 40
                start = text.find(pattern, start + 1)
    dark = sum(v for row in m for v in row)                  # rule 4: balance of dark and light
    percent = dark * 100 // (size * size)
    score += abs(percent - 50) // 5 * 10
    return score


# ---------------------------------------------------------------- PNG picture

def make_qr_png(text, scale=8, border=4, ecc="Q"):
    """Return the QR code of 'text' as the bytes of a black-and-white PNG file."""
    matrix = make_qr_matrix(text, ecc)
    size = len(matrix)
    width = (size + border * 2) * scale
    row_white = b"\x00" + b"\xff" * width
    rows = [row_white] * (border * scale)
    for y in range(size):
        line = b"\xff" * (border * scale)
        for x in range(size):
            line += (b"\x00" if matrix[y][x] else b"\xff") * scale
        line += b"\xff" * (border * scale)
        rows.extend([b"\x00" + line] * scale)
    rows.extend([row_white] * (border * scale))

    def chunk(kind, payload):
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, width, 8, 0, 0, 0, 0)     # 8-bit greyscale
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))
