"""
A small, dependency-free QR code encoder (ISO/IEC 18004) for the share fliers.

Byte mode, error correction level M (~15% of the code can be damaged and it
still scans), versions 1-6 (up to ~100 characters - share links are ~45). The
structure follows the well-known reference implementations: build the data
codewords, add Reed-Solomon error correction per block, interleave, draw the
fixed patterns, place the data in the zig-zag order, then keep whichever of the
8 masks scores best for readability.

    qr_matrix("https://ekatostore.com/c/2041?ref=AMA") -> list of rows of bools (True = dark)
    qr_image(text, box=10) -> a Pillow image with the standard 4-module quiet zone
"""

# Level M, versions 0..6 (index 0 unused): EC codewords per block, number of blocks.
_ECC_PER_BLOCK = (-1, 10, 16, 26, 18, 24, 16)
_NUM_BLOCKS = (-1, 1, 1, 1, 2, 2, 4)
_FORMAT_BITS_M = 0  # L=1, M=0, Q=3, H=2
MAX_VERSION = 6


def _raw_modules(ver):
    result = (16 * ver + 128) * ver + 64
    if ver >= 2:
        n = ver // 7 + 2
        result -= (25 * n - 10) * n - 55
    return result


def _data_codewords(ver):
    return _raw_modules(ver) // 8 - _ECC_PER_BLOCK[ver] * _NUM_BLOCKS[ver]


def _rs_mul(x, y):
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree):
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _rs_mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _rs_mul(root, 0x02)
    return result


def _rs_remainder(data, divisor):
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _rs_mul(coef, factor)
    return result


def _encode_data(payload: bytes):
    ver = next((v for v in range(1, MAX_VERSION + 1) if 4 + 8 + 8 * len(payload) <= _data_codewords(v) * 8), None)
    if ver is None:
        raise ValueError(f"Too long for a version-{MAX_VERSION} QR code ({len(payload)} bytes).")
    bits = []

    def put(val, n):
        bits.extend((val >> i) & 1 for i in reversed(range(n)))

    put(0b0100, 4)               # byte mode
    put(len(payload), 8)         # character count (8 bits for versions 1-9)
    for b in payload:
        put(b, 8)
    capacity = _data_codewords(ver) * 8
    put(0, min(4, capacity - len(bits)))          # terminator
    put(0, (8 - len(bits) % 8) % 8)               # to a byte boundary
    pad = 0xEC
    while len(bits) < capacity:                   # pad bytes 0xEC, 0x11, ...
        put(pad, 8)
        pad ^= 0xEC ^ 0x11
    data = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    return ver, data


def _add_ecc_and_interleave(ver, data):
    nblocks, ecclen = _NUM_BLOCKS[ver], _ECC_PER_BLOCK[ver]
    raw = _raw_modules(ver) // 8
    nshort = nblocks - raw % nblocks
    shortlen = raw // nblocks
    divisor = _rs_divisor(ecclen)
    blocks, k = [], 0
    for i in range(nblocks):
        dat = data[k: k + shortlen - ecclen + (0 if i < nshort else 1)]
        k += len(dat)
        ecc = _rs_remainder(dat, divisor)
        if i < nshort:
            dat = dat + [0]
        blocks.append(dat + ecc)
    out = []
    for i in range(len(blocks[0])):
        for j, blk in enumerate(blocks):
            if i != shortlen - ecclen or j >= nshort:
                out.append(blk[i])
    return out


def _alignment_positions(ver, size):
    if ver == 1:
        return []
    n = ver // 7 + 2
    step = (ver * 8 + n * 3 + 5) // (n * 4 - 4) * 2
    return list(reversed([size - 7 - i * step for i in range(n - 1)] + [6]))


_MASKS = (
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
)


def _penalty(m):
    size, score = len(m), 0
    for lines in (m, [list(col) for col in zip(*m)]):     # long runs of one colour
        for line in lines:
            run, prev = 0, None
            for v in line:
                run = run + 1 if v == prev else 1
                prev = v
                if run == 5:
                    score += 3
                elif run > 5:
                    score += 1
    for y in range(size - 1):                              # 2x2 blocks of one colour
        for x in range(size - 1):
            if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                score += 3
    dark = sum(map(sum, m))                                # dark/light balance
    total = size * size
    score += (abs(dark * 20 - total * 10) + total - 1) // total * 10
    return score


def qr_matrix(text: str):
    ver, data = _encode_data(text.encode("utf-8"))
    codewords = _add_ecc_and_interleave(ver, data)
    size = ver * 4 + 17
    mods = [[False] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def setf(x, y, dark):
        mods[y][x] = dark
        func[y][x] = True

    for i in range(size):                                  # timing patterns
        setf(6, i, i % 2 == 0)
        setf(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):  # finder patterns + separators
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    setf(x, y, max(abs(dx), abs(dy)) not in (2, 4))
    pos = _alignment_positions(ver, size)                  # alignment patterns
    for i, ay in enumerate(pos):
        for j, ax in enumerate(pos):
            if (i == 0 and j == 0) or (i == 0 and j == len(pos) - 1) or (i == len(pos) - 1 and j == 0):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    setf(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)

    def draw_format(mask):
        data5 = _FORMAT_BITS_M << 3 | mask
        rem = data5
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (data5 << 10 | rem) ^ 0x5412
        bit = lambda i: (bits >> i) & 1 == 1  # noqa: E731
        for i in range(6):
            setf(8, i, bit(i))
        setf(8, 7, bit(6))
        setf(8, 8, bit(7))
        setf(7, 8, bit(8))
        for i in range(9, 15):
            setf(14 - i, 8, bit(i))
        for i in range(8):
            setf(size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            setf(8, size - 15 + i, bit(i))
        setf(8, size - 8, True)                            # the always-dark module

    draw_format(0)                                         # reserve the format areas
    i, nbits = 0, len(codewords) * 8                       # data, in the zig-zag order
    right = size - 1
    while right >= 1:
        if right == 6:
            right = 5
        for vert in range(size):
            for j in range(2):
                x = right - j
                upward = ((right + 1) & 2) == 0
                y = size - 1 - vert if upward else vert
                if not func[y][x] and i < nbits:
                    mods[y][x] = (codewords[i >> 3] >> (7 - (i & 7))) & 1 == 1
                    i += 1
        right -= 2

    best = None
    for mask, fn in enumerate(_MASKS):
        trial = [[(not func[y][x] and fn(x, y)) ^ mods[y][x] for x in range(size)] for y in range(size)]
        saved = [row[:] for row in mods]
        mods[:] = trial
        draw_format(mask)
        score = _penalty(mods)
        if best is None or score < best[0]:
            best = (score, [row[:] for row in mods])
        mods[:] = saved
    return best[1]


def qr_image(text: str, box: int = 10, border: int = 4, dark=(15, 28, 51), light=(255, 255, 255)):
    """A Pillow image of the code, with the standard quiet zone around it."""
    from PIL import Image, ImageDraw

    m = qr_matrix(text)
    n = len(m) + 2 * border
    img = Image.new("RGB", (n * box, n * box), light)
    d = ImageDraw.Draw(img)
    for y, row in enumerate(m):
        for x, dark_mod in enumerate(row):
            if dark_mod:
                px, py = (x + border) * box, (y + border) * box
                d.rectangle([px, py, px + box - 1, py + box - 1], fill=dark)
    return img
