"""Utilities for existing time-stamped records."""
import struct,zlib
from datetime import datetime

class SavedEvents:
    @staticmethod
    def _parse_ts(value):
        try:return datetime.fromisoformat(str(value).strip().replace('Z','+00:00')).timestamp()
        except (ValueError,OverflowError,OSError):return None

    @staticmethod
    def _decode_ylz_frames(chunk: bytes, pos: int, total: int):
        """Read complete compressed blocks from a locally stored event list."""
        while pos + 12 <= total:
            header = chunk[pos:pos + 12]
            if header[:4] != b"YLZ1":
                break
            try:
                encoded, decoded = struct.unpack("<II", header[4:12])
            except struct.error:
                break
            if not (0 < encoded <= 8 * 1024 * 1024 and 0 < decoded <= 8 * 1024 * 1024):
                break
            end = pos + 12 + encoded
            if end > total:
                break
            try:
                reader = zlib.decompressobj()
                payload = reader.decompress(chunk[pos + 12:end], decoded+1)
                if not reader.eof or reader.unused_data:break
            except zlib.error:
                break
            if len(payload) != decoded:
                break
            yield end, payload
            pos = end

