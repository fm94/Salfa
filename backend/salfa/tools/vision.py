"""Image loading and encoding for the ``vision_analyze`` tool.

Self-contained (stdlib only): PNG/JPEG/GIF/WebP images are passed through as data URLs;
QEMU/VNC PPM screenshots (``P6``/``P3``) are converted to PNG with a small pure-Python
encoder and downscaled only when very large. No Pillow dependency is required.
"""

from __future__ import annotations

import base64
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

MAX_IMAGE_BYTES = 25 * 1024 * 1024  # raw file limit before encoding
MAX_SENT_BYTES = 20 * 1024 * 1024  # encoded payload limit for the model request
MAX_DIMENSION = 1280  # PPM images larger than this are downscaled (keeps text readable)
MAX_PIXELS = 2_500_000

_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_SUPPORTED = "PNG, JPEG, GIF, WebP or PPM"


class VisionImageError(ValueError):
    """Raised when an image cannot be read or encoded for the vision model."""


@dataclass
class ImagePayload:
    data_url: str
    mime: str
    width: int | None
    height: int | None
    source_bytes: int
    sent_bytes: int


def _chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def encode_png(width: int, height: int, rgb: bytes) -> bytes:
    """Encode tightly packed 8-bit RGB pixels as a PNG (filter 0 on every scanline)."""
    stride = width * 3
    raw = b"".join(b"\x00" + rgb[y * stride : (y + 1) * stride] for y in range(height))
    return (
        _PNG_SIG
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw, 6))
        + _chunk(b"IEND", b"")
    )


def _sniff_mime(data: bytes) -> str | None:
    if data.startswith(_PNG_SIG):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if len(data) >= 3 and data[:2] in (b"P6", b"P3") and data[2:3] in b" \t\r\n#":
        return "image/x-portable-pixmap"
    return None


def _dimensions(data: bytes, mime: str) -> tuple[int | None, int | None]:
    try:
        if mime == "image/png" and len(data) >= 24:
            w, h = struct.unpack(">II", data[16:24])
            return int(w), int(h)
        if mime == "image/gif" and len(data) >= 10:
            w, h = struct.unpack("<HH", data[6:10])
            return int(w), int(h)
        if mime == "image/jpeg":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    break
                marker = data[i + 1]
                if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                seg_len = struct.unpack(">H", data[i + 2 : i + 4])[0]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", data[i + 5 : i + 9])
                    return int(w), int(h)
                i += 2 + seg_len
        if mime == "image/webp" and len(data) >= 30 and data[12:16] == b"VP8X":
            w = 1 + int.from_bytes(data[24:27], "little")
            h = 1 + int.from_bytes(data[27:30], "little")
            return w, h
    except (struct.error, IndexError):
        pass
    return None, None


def _read_ppm_token(data: bytes, i: int) -> tuple[bytes, int]:
    n = len(data)
    while i < n:
        c = data[i]
        if c in b" \t\r\n":
            i += 1
        elif c == 35:  # '#' comment to end of line
            while i < n and data[i] not in b"\r\n":
                i += 1
        else:
            break
    start = i
    while i < n and data[i] not in b" \t\r\n#":
        i += 1
    return data[start:i], i


def decode_ppm(data: bytes) -> tuple[int, int, bytes]:
    """Decode binary (P6) or ASCII (P3) PPM into tightly packed 8-bit RGB."""
    tokens: list[bytes] = []
    i = 0
    while len(tokens) < 4:
        tok, i = _read_ppm_token(data, i)
        if not tok:
            raise VisionImageError("truncated PPM header")
        tokens.append(tok)
    magic = tokens[0]
    try:
        width, height, maxval = int(tokens[1]), int(tokens[2]), int(tokens[3])
    except ValueError as exc:
        raise VisionImageError("invalid PPM header numbers") from exc
    if width <= 0 or height <= 0 or maxval <= 0 or width * height > 50_000_000:
        raise VisionImageError(f"invalid PPM dimensions {width}x{height}")
    if magic == b"P6":
        # exactly one whitespace byte separates maxval from the raster (CRLF counts as one)
        if i < len(data) and data[i : i + 2] == b"\r\n":
            i += 2
        elif i < len(data) and data[i] in b" \t\r\n":
            i += 1
        pixels = width * height * 3
        if maxval == 255:
            raw = data[i : i + pixels]
            if len(raw) < pixels:
                raise VisionImageError("truncated PPM pixel data")
            return width, height, raw
        if maxval == 65535:
            raw16 = data[i : i + pixels * 2]
            if len(raw16) < pixels * 2:
                raise VisionImageError("truncated PPM pixel data")
            return width, height, bytes(raw16[j * 2] for j in range(pixels))
        raise VisionImageError(f"unsupported PPM maxval {maxval}")
    # P3 ASCII raster: collect remaining integers
    values: list[int] = []
    while i < len(data) and len(values) < width * height * 3:
        tok, i = _read_ppm_token(data, i)
        if not tok:
            break
        try:
            values.append(int(tok))
        except ValueError as exc:
            raise VisionImageError("invalid PPM raster value") from exc
    if len(values) < width * height * 3:
        raise VisionImageError("truncated PPM pixel data")
    if maxval == 255:
        return width, height, bytes(max(0, min(255, v)) for v in values)
    return width, height, bytes(max(0, min(255, round(v * 255 / maxval))) for v in values)


def fit_rgb(width: int, height: int, rgb: bytes) -> tuple[int, int, bytes]:
    """Downscale oversized RGB rasters (nearest neighbour) to keep requests bounded."""
    if max(width, height) <= MAX_DIMENSION and width * height <= MAX_PIXELS:
        return width, height, rgb
    scale = min(MAX_DIMENSION / max(width, height), (MAX_PIXELS / (width * height)) ** 0.5, 1.0)
    nw, nh = max(1, int(width * scale)), max(1, int(height * scale))
    out = bytearray(nw * nh * 3)
    for y in range(nh):
        sy = min(height - 1, int(y * height / nh))
        row_src = sy * width * 3
        row_dst = y * nw * 3
        for x in range(nw):
            sx = min(width - 1, int(x * width / nw))
            src = row_src + sx * 3
            dst = row_dst + x * 3
            out[dst : dst + 3] = rgb[src : src + 3]
    return nw, nh, bytes(out)


def load_image_for_vision(path: Path) -> ImagePayload:
    """Read an image file and return a ready-to-send data URL plus metadata."""
    if not path.exists():
        raise VisionImageError(f"image not found: {path}")
    if path.is_dir():
        raise VisionImageError(f"{path} is a directory, not an image file")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise VisionImageError(f"could not read {path}: {exc}") from exc
    if not raw:
        raise VisionImageError(f"{path} is empty")
    if len(raw) > MAX_IMAGE_BYTES:
        raise VisionImageError(f"{path} is too large ({len(raw)} bytes; max {MAX_IMAGE_BYTES})")
    source_bytes = len(raw)
    mime = _sniff_mime(raw)
    if mime is None:
        raise VisionImageError(f"unsupported image format for {path.name} — use {_SUPPORTED} (or convert it to PNG first)")
    width: int | None = None
    height: int | None = None
    if mime == "image/x-portable-pixmap":
        w, h, rgb = decode_ppm(raw)
        w, h, rgb = fit_rgb(w, h, rgb)
        raw = encode_png(w, h, rgb)
        mime = "image/png"
        width, height = w, h
    else:
        width, height = _dimensions(raw, mime)
    if len(raw) > MAX_SENT_BYTES:
        raise VisionImageError(f"encoded image is too large ({len(raw)} bytes; max {MAX_SENT_BYTES}); scale it down first")
    b64 = base64.b64encode(raw).decode("ascii")
    return ImagePayload(
        data_url=f"data:{mime};base64,{b64}",
        mime=mime,
        width=width,
        height=height,
        source_bytes=source_bytes,
        sent_bytes=len(raw),
    )
