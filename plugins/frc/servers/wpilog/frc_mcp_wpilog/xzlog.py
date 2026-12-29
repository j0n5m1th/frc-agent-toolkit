"""Compressed logs: a `.wpilog` inside an XZ file, as AdvantageKit 27 writes it (`.wpilogxz`).

The log is unpacked in memory (nothing is written), so every log tool works on it. AdvantageKit flushes the XZ stream every 250 ms and
ends it only when the robot program closes the log, so a robot that was switched off, or is still recording, leaves a stream with no
end. What was flushed is all readable.
"""

import lzma
from dataclasses import dataclass
from pathlib import Path

from .errors import WPILogError

SUFFIX = ".wpilogxz"
SUFFIXES = (SUFFIX, ".wpilog.xz")  # the second is what the `xz` command makes of a .wpilog
_READ_BYTES = 1 << 18
_PIECE_BYTES = 1 << 12  # unpacked at a time: damaged data loses at most this much of what came before it
_DECODER_BYTES = 256 << 20  # the file says how much memory its decoder needs; the strongest preset (9) needs 65 MB


@dataclass(frozen=True)
class Unpacked:
    data: bytearray
    damaged: bool  # the XZ data turned unreadable part way; `data` is what came before
    ended: bool  # the XZ stream was closed properly


def is_xz(path: Path) -> bool:
    return path.name.lower().endswith(SUFFIXES)


def unpack(path: Path, size: int, limit: int) -> Unpacked:
    """The WPILOG bytes in the first `size` bytes of `path` (a log still being recorded grows past them).

    Unpacks a piece at a time and stops at `limit` bytes, so a small file cannot fill the memory.
    Raises WPILogError: when nothing can be unpacked, or there is more than `limit`.
    """
    data = bytearray()
    damaged = False
    decoder = lzma.LZMADecompressor(lzma.FORMAT_XZ, memlimit=_DECODER_BYTES)
    with path.open("rb") as f:
        while not decoder.eof:
            packed = f.read(min(_READ_BYTES, size - f.tell())) if decoder.needs_input else b""
            if decoder.needs_input and not packed:
                break  # the file stops before the stream does
            try:
                data += decoder.decompress(packed, _PIECE_BYTES)
            except lzma.LZMAError as e:
                if not data:
                    if "Memory usage limit" in str(e):  # liblzma has no error type of its own for this
                        raise WPILogError(f"{path.name} needs more than {_DECODER_BYTES >> 20} MB of memory to unpack. Pack it again with a normal `xz` preset (0 to 9).") from e
                    raise WPILogError(f"{path.name} is not a readable XZ file ({e}).") from e
                damaged = True
                break
            if len(data) > limit:
                raise WPILogError(f"{path.name} unpacks to more than {limit / 2**20:.0f} MB, over the WPILOG_MAX_MB limit; raise it to open this log.")
    if not data:
        raise WPILogError(f"{path.name} is empty, or was cut off before its first data.")
    return Unpacked(data, damaged, decoder.eof)
