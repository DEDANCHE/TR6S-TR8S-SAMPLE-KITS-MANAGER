"""Generate multi-resolution Windows .ico and .png icons for TR-8S / TR-6S Sample & Kits Manager."""

from __future__ import annotations

import os
import struct
import zlib


def render_icon_rgba(size: int) -> tuple[int, int, bytearray]:
    """Render a Roland TR-8S / TR-6S inspired drum pad icon as a flat RGBA bytearray."""
    import math

    pixels = bytearray(size * size * 4)
    margin = 0.05
    radius = 0.16
    clamp_low = margin + radius
    clamp_high = 1.0 - margin - radius
    aa = 1.5 / size

    pad_colors = [
        [(255, 61, 0), (255, 145, 0), (255, 214, 0), (0, 229, 255)],
        [(255, 87, 34), (255, 171, 0), (0, 230, 118), (213, 0, 249)],
    ]
    rows_y = [(0.50, 0.67), (0.72, 0.89)]
    cols_x = [(0.13, 0.29), (0.32, 0.48), (0.52, 0.68), (0.71, 0.87)]

    for y in range(size):
        ny = (y + 0.5) / size
        cy = min(max(ny, clamp_low), clamp_high)

        for x in range(size):
            nx = (x + 0.5) / size
            cx = min(max(nx, clamp_low), clamp_high)
            dist = math.hypot(nx - cx, ny - cy)
            chassis_alpha = min(max((radius - dist) / aa, 0.0), 1.0)

            cr = int(20 + (1.0 - ny) * 14)
            cg = int(22 + (1.0 - ny) * 15)
            cb = int(28 + (1.0 - ny) * 18)
            ca = int(chassis_alpha * 255)

            if radius - 0.035 <= dist <= radius:
                cr, cg, cb = 62, 68, 82

            if 0.12 <= ny <= 0.185 and 0.13 <= nx <= 0.87:
                cr, cg, cb = 255, 87, 34

            scr = 0.23 <= ny <= 0.44 and 0.13 <= nx <= 0.87
            if scr:
                cr, cg, cb = 10, 14, 20
                wave_center_y = 0.335
                wave_env = math.exp(-((nx - 0.38) ** 2) / 0.035) * 0.085
                wave_y = wave_center_y + math.sin((nx - 0.13) * 48.0) * wave_env
                if abs(ny - wave_y) <= max(0.014, 1.4 / size):
                    cr, cg, cb = 0, 229, 255

            for r_idx, (y0, y1) in enumerate(rows_y):
                if not y0 <= ny <= y1:
                    continue
                for c_idx, (x0, x1) in enumerate(cols_x):
                    if not x0 <= nx <= x1:
                        continue
                    pr, pg, pb = pad_colors[r_idx][c_idx]
                    cr = int(pr * 0.28 + 20)
                    cg = int(pg * 0.28 + 22)
                    cb = int(pb * 0.28 + 28)
                    if (
                        ny >= y1 - 0.045
                        or ny <= y0 + 0.015
                        or nx <= x0 + 0.015
                        or nx >= x1 - 0.015
                    ):
                        cr, cg, cb = pr, pg, pb
                    break

            offset = (y * size + x) * 4
            pixels[offset : offset + 4] = bytes((cr, cg, cb, ca))

    return size, size, pixels


def encode_png(rgba: tuple[int, int, bytearray]) -> bytes:
    """Encode a flat (H, W, 4) RGBA bytearray as a standard PNG byte stream."""
    h, w, pixels = rgba
    raw_rows = b"".join(
        b"\x00" + bytes(pixels[y * w * 4 : (y + 1) * w * 4])
        for y in range(h)
    )

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    idat = zlib.compress(raw_rows, level=9)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def encode_dib_32(rgba: tuple[int, int, bytearray]) -> bytes:
    """Encode an RGBA bytearray as a Windows ICO 32-bit BGRA DIB plus AND mask."""
    h, w, pixels = rgba
    bgra = bytearray(w * h * 4)
    for source_y in range(h):
        target_y = h - 1 - source_y
        for x in range(w):
            source = (source_y * w + x) * 4
            target = (target_y * w + x) * 4
            bgra[target : target + 4] = bytes((
                pixels[source + 2],
                pixels[source + 1],
                pixels[source],
                pixels[source + 3],
            ))
    xor_bytes = bytes(bgra)
    and_row_bytes = ((w + 31) // 32) * 4
    and_bytes = b"\x00" * (and_row_bytes * h)
    bmi_header = struct.pack(
        "<IIIHHIIIIII",
        40,  # biSize
        w,  # biWidth
        h * 2,  # biHeight (XOR + AND combined height)
        1,  # biPlanes
        32,  # biBitCount
        0,  # biCompression (BI_RGB)
        len(xor_bytes) + len(and_bytes),
        0,
        0,
        0,
        0,
    )
    return bmi_header + xor_bytes + and_bytes


def build_ico(sizes: list[int]) -> bytes:
    """Build a multi-resolution Windows .ico file."""
    entries = []
    payloads = []
    offset = 6 + 16 * len(sizes)

    for sz in sizes:
        rgba = render_icon_rgba(sz)
        # Use PNG for 256x256 and 32-bit DIB for smaller sizes for universal Windows compatibility
        data = encode_png(rgba) if sz >= 256 else encode_dib_32(rgba)
        w_byte = 0 if sz >= 256 else sz
        h_byte = 0 if sz >= 256 else sz
        entry = struct.pack(
            "<BBBBHHII",
            w_byte,
            h_byte,
            0,  # color count
            0,  # reserved
            1,  # color planes
            32,  # bits per pixel
            len(data),
            offset,
        )
        entries.append(entry)
        payloads.append(data)
        offset += len(data)

    header = struct.pack("<HHH", 0, 1, len(sizes))
    return header + b"".join(entries) + b"".join(payloads)


def build_icns() -> bytes:
    """Build a multi-resolution Apple macOS .icns icon file using PNG-encoded chunks."""
    chunk_types = [
        (b"icp4", 16),
        (b"icp5", 32),
        (b"icp6", 64),
        (b"ic07", 128),
        (b"ic08", 256),
        (b"ic09", 512),
    ]
    blocks = []
    for tag, sz in chunk_types:
        png_data = encode_png(render_icon_rgba(sz))
        blocks.append(tag + struct.pack(">I", 8 + len(png_data)) + png_data)
    body = b"".join(blocks)
    return b"icns" + struct.pack(">I", 8 + len(body)) + body


def main() -> None:
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assets_dir = os.path.join(repo_root, "tr_manager", "assets")
    os.makedirs(assets_dir, exist_ok=True)

    ico_path = os.path.join(assets_dir, "tr_manager.ico")
    icns_path = os.path.join(assets_dir, "tr_manager.icns")
    png_path = os.path.join(assets_dir, "tr_manager.png")

    ico_bytes = build_ico([16, 24, 32, 48, 64, 128, 256])
    with open(ico_path, "wb") as f:
        f.write(ico_bytes)

    icns_bytes = build_icns()
    with open(icns_path, "wb") as f:
        f.write(icns_bytes)

    png_bytes = encode_png(render_icon_rgba(256))
    with open(png_path, "wb") as f:
        f.write(png_bytes)

    print(f"Generated Windows icon: {ico_path} ({len(ico_bytes):,} bytes)")
    print(f"Generated macOS icon:   {icns_path} ({len(icns_bytes):,} bytes)")
    print(f"Generated Linux/PNG:    {png_path} ({len(png_bytes):,} bytes)")


if __name__ == "__main__":
    main()
