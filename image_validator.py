"""Small, deterministic validation helpers for generated post images."""
from pathlib import Path
import struct

def validate_png(path, width=1080, height=1350, min_bytes=1000):
    path = Path(path)
    if not path.exists() or path.stat().st_size < min_bytes:
        raise ValueError(f"PNG отсутствует или слишком мал: {path}")
    with path.open("rb") as stream:
        header = stream.read(24)
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"Файл не является PNG: {path}")
    actual = struct.unpack(">II", header[16:24])
    if actual != (width, height):
        raise ValueError(f"Неверный размер PNG {actual}; ожидался {(width, height)}")
    return path
