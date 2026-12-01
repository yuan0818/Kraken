"""Bounded multipart JPEG decoding and atomic preview frame envelopes."""

import io
import json
import struct

from PIL import Image

MAX_FRAME = 2_000_000


class MjpegParser:
    def __init__(self):
        self.buffer = bytearray()
        self.length = None

    def feed(self, chunk):
        self.buffer.extend(chunk)
        if len(self.buffer) > MAX_FRAME + 8192:
            raise ValueError("MJPEG frame exceeds size limit")
        frames = []
        while True:
            if self.length is None:
                end = self.buffer.find(b"\r\n\r\n")
                if end < 0:
                    if len(self.buffer) > 8192:
                        raise ValueError("Invalid MJPEG headers")
                    break
                headers = bytes(self.buffer[:end]).lower().split(b"\r\n")
                values = [
                    line.split(b":", 1)[1].strip()
                    for line in headers
                    if line.startswith(b"content-length:")
                ]
                if len(values) != 1:
                    raise ValueError("MJPEG requires Content-Length")
                self.length = int(values[0])
                if not 0 < self.length <= MAX_FRAME:
                    raise ValueError("Invalid MJPEG frame length")
                del self.buffer[: end + 4]
            if len(self.buffer) < self.length:
                break
            frame = bytes(self.buffer[: self.length])
            del self.buffer[: self.length]
            self.length = None
            if not frame.startswith(b"\xff\xd8") or not frame.endswith(b"\xff\xd9"):
                raise ValueError("Invalid JPEG frame")
            frames.append(frame)
        return frames


def encode_frame(jpeg, geometry):
    with Image.open(io.BytesIO(jpeg)) as image:
        width, height = image.size
    if abs(width / height - geometry["width"] / geometry["height"]) > 0.02:
        return None  # Drop a frame crossing a rotation boundary.
    meta = json.dumps(
        {
            "width": width,
            "height": height,
            "viewport": geometry["viewport"],
            "orientation": geometry["orientation"],
        }
    ).encode()
    packet = struct.pack(">I", len(meta)) + meta + jpeg
    decode_frame(packet)
    return packet


def decode_frame(packet):
    if not 8 < len(packet) <= MAX_FRAME:
        raise ValueError("Invalid preview packet length")
    size = int.from_bytes(packet[:4], "big")
    if not 0 < size < min(4096, len(packet) - 4):
        raise ValueError("Invalid preview header")
    try:
        meta = json.loads(packet[4 : 4 + size])
        if not isinstance(meta, dict):
            raise ValueError("Invalid preview metadata")
        if not all(
            isinstance(meta.get(k), int) and 0 < meta[k] <= 10000 for k in ("width", "height")
        ):
            raise ValueError("Invalid preview size")
        if not isinstance(meta.get("viewport"), str) or len(meta["viewport"]) != 24:
            raise ValueError("Invalid preview viewport")
        if meta.get("orientation") not in {
            "PORTRAIT",
            "LANDSCAPE",
            "PORTRAIT_UPSIDEDOWN",
            "LANDSCAPELEFT",
            "LANDSCAPERIGHT",
        }:
            raise ValueError("Invalid preview orientation")
    except (TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid preview header") from exc
    jpeg = packet[4 + size :]
    if not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
        raise ValueError("Invalid preview JPEG")
    return meta, jpeg
