"""Draws the Tessera Wall icon and writes tesserawall.ico (for the exe, shortcuts and installer) and
tesserawall.png (for the app's own windows). Pure standard library; run from the repository root:

    python tools/make_icon.py

The picture is the app's hover moment: a 3x3 wall of videos with the middle one grown over its
neighbours and lit, a play mark on it. The wall is in mpv's plum (a nod to the player underneath,
whose own icon is a purple disc), the playing video in amber, so the two icons stay distinct side by
side. assets/logo/tessera-wall.svg is the same drawing as SVG, for the README and anything printed.

Large sizes are drawn from MASTER (a 64-unit grid). 16, 24 and 32 pixels have their own drawings on
whole pixels (SMALL), because the master scaled down puts tile edges between pixels and turns them to
mush. Change shapes or colours here and re-run; commit the generated files. It also writes the installer
wizard's images (assets/installer/*.bmp, named in installer.iss): the icon on white for the corner of each
page, and a plum panel with the icon for the side of the first and last pages.
"""
import struct
import zlib

PLATE = (0x3B, 0x15, 0x41)                 # mpv's dark plum (its logo uses #420143 and #691F69)
DIM_A, DIM_B = (0x5E, 0x2D, 0x67), (0x4B, 0x22, 0x54)
LIT = ("grad", (0xFF, 0xC8, 0x61), (0xFF, 0x8A, 0x3D))   # amber, top left to bottom right
MARK = (0x1E, 0x14, 0x07)
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
SS = 6  # supersampling per axis, for smooth edges


def wall(unit, plate, outer, centre, ring, lit, play):
    """Shapes for one drawing, in a 0..unit square: the plate, eight tiles (outer and centre give each
    column's / row's span), the ring of plate colour that sets the lit tile off its neighbours, the
    lit tile, and the play mark (centre x, centre y, height, corner rounding). Returned in 0..1."""
    def rect(x0, y0, x1, y1, r, fill):
        return ("rect", x0 / unit, y0 / unit, x1 / unit, y1 / unit, r / unit, fill)
    shapes = [rect(*plate, PLATE)]
    spans = [outer[0], centre, outer[1]]
    for j, (y0, y1) in enumerate(spans):
        for i, (x0, x1) in enumerate(spans):
            if (i, j) != (1, 1):
                shapes.append(rect(x0, y0, x1, y1, outer[2], DIM_A if (i + j) % 2 else DIM_B))
    shapes.append(rect(*ring, PLATE))
    shapes.append(rect(*lit, LIT))
    cx, cy, h, r = play
    pts = [(cx - h * 0.36, cy - h / 2), (cx - h * 0.36, cy + h / 2), (cx + h * 0.5, cy)]
    shapes.append(("tri", [(x / unit, y / unit) for x, y in pts], r / unit, MARK))
    return shapes


# The master, on the 64 grid of assets/logo/tessera-wall.svg: tiles 12 wide at 11, 26 and 41.
MASTER = wall(64, plate=(2, 2, 62, 62, 14), outer=((11, 23), (41, 53), 2.5), centre=(26, 38),
              ring=(17.5, 17.5, 46.5, 46.5, 6.5), lit=(19, 19, 45, 45, 5), play=(33, 32, 11, 0.88))
SMALL = {
    32: wall(32, plate=(0.5, 0.5, 31.5, 31.5, 7), outer=((4, 9), (23, 28), 1.2), centre=(12, 20),
             ring=(9, 9, 23, 23, 3.5), lit=(10, 10, 22, 22, 2.5), play=(16.5, 16, 6, 0.45)),
    24: wall(24, plate=(0.5, 0.5, 23.5, 23.5, 5.5), outer=((3, 7), (17, 21), 1), centre=(9, 15),
             ring=(6, 6, 18, 18, 3), lit=(7, 7, 17, 17, 2), play=(12.4, 12, 5, 0.35)),
    16: wall(16, plate=(0, 0, 16, 16, 3.5), outer=((2, 5), (11, 14), 0.6), centre=(6, 10),
             ring=(4, 4, 12, 12, 1.8), lit=(5, 5, 11, 11, 1.2), play=(8.3, 8, 3.4, 0.25)),
}


def in_rect(x, y, x0, y0, x1, y1, r):
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def in_tri(x, y, pts, r):
    """Inside the triangle, or within r of its edges (corners rounded the way a stroke rounds them)."""
    (ax, ay), (bx, by), (cx, cy) = pts

    def side(px, py, qx, qy):
        return (qx - px) * (y - py) - (qy - py) * (x - px)
    d1, d2, d3 = side(ax, ay, bx, by), side(bx, by, cx, cy), side(cx, cy, ax, ay)
    if (d1 >= 0 and d2 >= 0 and d3 >= 0) or (d1 <= 0 and d2 <= 0 and d3 <= 0):
        return True
    for (px, py), (qx, qy) in (((ax, ay), (bx, by)), ((bx, by), (cx, cy)), ((cx, cy), (ax, ay))):
        dx, dy = qx - px, qy - py
        t = max(0.0, min(1.0, ((x - px) * dx + (y - py) * dy) / (dx * dx + dy * dy)))
        if (x - px - t * dx) ** 2 + (y - py - t * dy) ** 2 <= r * r:
            return True
    return False


def colour_at(fill, x, y, box):
    if fill[0] != "grad":
        return fill
    x0, y0, x1, y1 = box
    t = min(1.0, max(0.0, ((x - x0) + (y - y0)) / ((x1 - x0) + (y1 - y0))))
    return tuple(round(a + (b - a) * t) for a, b in zip(fill[1], fill[2]))


def render(size, shapes):
    """Rows of (r, g, b, a) tuples, top to bottom."""
    rows = []
    n = SS * SS
    for py in range(size):
        row = []
        for px in range(size):
            acc = [0, 0, 0, 0]
            for sy in range(SS):
                y = (py + (sy + 0.5) / SS) / size
                for sx in range(SS):
                    x = (px + (sx + 0.5) / SS) / size
                    colour = None
                    for shape in shapes:
                        if shape[0] == "rect":
                            _, x0, y0, x1, y1, r, fill = shape
                            if in_rect(x, y, x0, y0, x1, y1, r):
                                colour = colour_at(fill, x, y, (x0, y0, x1, y1))
                        elif in_tri(x, y, shape[1], shape[2]):
                            colour = shape[3]
                    if colour:
                        acc[0] += colour[0]; acc[1] += colour[1]; acc[2] += colour[2]; acc[3] += 1
            a = acc[3]
            row.append((acc[0] // a, acc[1] // a, acc[2] // a, a * 255 // n) if a else (0, 0, 0, 0))
        rows.append(row)
    return rows


def png(rows):
    size = len(rows)
    raw = b"".join(b"\x00" + bytes(v for px in row for v in px) for row in rows)

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def dib(rows):
    """Classic 32-bit icon image (BGRA, bottom-up, plus an empty 1-bit mask): readable by everything."""
    size = len(rows)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    pixels = b"".join(bytes(v for (r, g, b, a) in row for v in (b, g, r, a)) for row in reversed(rows))
    mask = bytes(((size + 31) // 32) * 4) * size
    return header + pixels + mask


def bmp(rows):
    """24-bit Windows bitmap (bottom-up, rows padded to 4 bytes), for Inno Setup's wizard images."""
    h, w = len(rows), len(rows[0])
    pad = (4 - (w * 3) % 4) % 4
    pixels = b"".join(bytes(v for (r, g, b) in row for v in (b, g, r)) + bytes(pad) for row in reversed(rows))
    header = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0, len(pixels), 2835, 2835, 0, 0)
    return b"BM" + struct.pack("<IHHI", 14 + 40 + len(pixels), 0, 0, 54) + header + pixels


def over(rows, background, x0=0, y0=0):
    """Composite RGBA rows onto an RGB canvas (a list of lists, changed in place) at (x0, y0)."""
    for j, row in enumerate(rows):
        for i, (r, g, b, a) in enumerate(row):
            if a:
                br, bg, bb = background[y0 + j][x0 + i]
                background[y0 + j][x0 + i] = (round(r * a / 255 + br * (255 - a) / 255),
                                              round(g * a / 255 + bg * (255 - a) / 255),
                                              round(b * a / 255 + bb * (255 - a) / 255))
    return background


# Inno Setup's wizard: the small image (top right of every page, on white) at its sizes for 100-250 %
# scaling, and the side panel of the first and last pages (164 x 314 at 100 %) at 100, 150 and 200 %.
WIZARD_SMALL = (55, 64, 69, 83, 92, 110, 119, 138)
WIZARD_LARGE = ((164, 314), (246, 471), (328, 628))
PANEL_TOP, PANEL_BOTTOM = (0x4A, 0x1C, 0x52), (0x24, 0x0D, 0x29)


def wizard_images(folder):
    import os
    os.makedirs(folder, exist_ok=True)
    for s in WIZARD_SMALL:
        canvas = [[(255, 255, 255)] * s for _ in range(s)]
        icon = render(round(s * 0.86), drawing_for(round(s * 0.86)))
        off = (s - len(icon)) // 2
        with open(os.path.join(folder, f"wizard-small-{s}.bmp"), "wb") as f:
            f.write(bmp(over(icon, canvas, off, off)))
    for w, h in WIZARD_LARGE:
        canvas = [[tuple(round(a + (b - a) * y / (h - 1)) for a, b in zip(PANEL_TOP, PANEL_BOTTOM))] * w
                  for y in range(h)]
        size = round(w * 0.56)
        icon = render(size, MASTER)
        with open(os.path.join(folder, f"wizard-{w}.bmp"), "wb") as f:
            f.write(bmp(over(icon, canvas, (w - size) // 2, round(h * 0.36) - size // 2)))
    print("wrote wizard images to", folder)


def drawing_for(size):
    """The hand-drawn version for 16, 24 and 32; 20 uses the 24 drawing (closest); the rest the master."""
    return SMALL.get(size) or (SMALL[24] if size == 20 else MASTER)


def main():
    images = {s: render(s, drawing_for(s)) for s in ICO_SIZES}
    blobs = [(s, png(images[s]) if s >= 256 else dib(images[s])) for s in ICO_SIZES]
    offset = 6 + 16 * len(blobs)
    out = struct.pack("<HHH", 0, 1, len(blobs))
    for s, data in blobs:
        out += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    with open("tesserawall.ico", "wb") as f:
        f.write(out + b"".join(d for _, d in blobs))
    with open("tesserawall.png", "wb") as f:
        f.write(png(images[64]))
    with open("tesserawall-256.png", "wb") as f:       # preview only; not shipped
        f.write(png(images[256]))
    print("wrote tesserawall.ico", [s for s, _ in blobs], "and tesserawall.png (64 px)")
    wizard_images("assets/installer")


if __name__ == "__main__":
    main()
