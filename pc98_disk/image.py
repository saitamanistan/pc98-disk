"""Disk image container backends (raw, .fdi, .hdi, .nhd, .d88)."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO


@dataclass
class Geometry:
    cylinders: int
    heads: int
    sectors: int
    sector_size: int


class DiskImage:
    """Abstract byte-addressable disk image backend."""

    format_name: str = "raw"
    geometry: Geometry | None = None

    def read_at(self, offset: int, size: int) -> bytes:
        raise NotImplementedError

    def write_at(self, offset: int, data: bytes) -> None:
        raise NotImplementedError

    def size(self) -> int:
        raise NotImplementedError

    def close(self) -> None:
        pass

    def __enter__(self) -> DiskImage:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


class OffsetDiskImage(DiskImage):
    """Linear disk image with an optional fixed header offset (.img, .fdi, .hdi, .nhd)."""

    def __init__(
        self,
        path: Path,
        header_size: int,
        data_size: int,
        format_name: str,
        geometry: Geometry | None = None,
        writable: bool = False,
    ) -> None:
        self.path = path
        self.header_size = header_size
        self.data_size = data_size
        self.format_name = format_name
        self.geometry = geometry
        mode = "r+b" if writable else "rb"
        self._fp: BinaryIO = path.open(mode)

    def read_at(self, offset: int, size: int) -> bytes:
        if offset < 0 or offset + size > self.data_size:
            raise ValueError(f"Read out of bounds: offset={offset}, size={size}")
        self._fp.seek(self.header_size + offset)
        data = self._fp.read(size)
        if len(data) != size:
            raise EOFError(f"Short read at offset={offset}: expected {size}, got {len(data)}")
        return data

    def write_at(self, offset: int, data: bytes) -> None:
        if offset < 0 or offset + len(data) > self.data_size:
            raise ValueError(f"Write out of bounds: offset={offset}, size={len(data)}")
        self._fp.seek(self.header_size + offset)
        self._fp.write(data)
        self._fp.flush()

    def size(self) -> int:
        return self.data_size

    def close(self) -> None:
        self._fp.close()


@dataclass
class _D88SectorSpan:
    lba_start: int
    lba_end: int
    file_offset: int


class D88Image(DiskImage):
    """D88 floppy disk image backend mapping linear LBA bytes to sector records."""

    format_name = "d88"

    def __init__(self, path: Path, writable: bool = False) -> None:
        self.path = path
        mode = "r+b" if writable else "rb"
        self._fp: BinaryIO = path.open(mode)
        self._spans: list[_D88SectorSpan] = []
        self._total_size = 0
        self._parse()

    def _parse(self) -> None:
        self._fp.seek(0)
        hdr = self._fp.read(0x2B0)
        if len(hdr) < 0x2B0:
            raise ValueError("Invalid D88 header (too short)")

        write_protect = hdr[0x1A]
        if write_protect & 0x10 and "+" in self._fp.mode:
            raise PermissionError("D88 image has write-protect flag set")

        track_offsets = struct.unpack_from("<164I", hdr, 0x20)
        spans: list[_D88SectorSpan] = []
        cursor = 0
        max_c = 0
        max_h = 0
        max_r = 0
        sec_size = 0

        # Collect sectors sorted by (C, H, R) to form a linear LBA view
        raw_sectors: list[tuple[int, int, int, int, int]] = []
        for trk_off in track_offsets:
            if trk_off == 0:
                continue
            self._fp.seek(trk_off)
            first_hdr = self._fp.read(16)
            if len(first_hdr) < 16:
                continue
            num_sectors = struct.unpack_from("<H", first_hdr, 4)[0]
            self._fp.seek(trk_off)
            for _ in range(num_sectors):
                sh = self._fp.read(16)
                if len(sh) < 16:
                    break
                c, h, r, _n = sh[0], sh[1], sh[2], sh[3]
                data_sz = struct.unpack_from("<H", sh, 14)[0]
                data_off = self._fp.tell()
                raw_sectors.append((c, h, r, data_sz, data_off))
                self._fp.seek(data_sz, 1)
                max_c = max(max_c, c)
                max_h = max(max_h, h)
                max_r = max(max_r, r)
                if sec_size == 0:
                    sec_size = data_sz

        raw_sectors.sort(key=lambda item: (item[0], item[1], item[2]))
        for _c, _h, _r, data_sz, data_off in raw_sectors:
            spans.append(_D88SectorSpan(cursor, cursor + data_sz, data_off))
            cursor += data_sz

        self._spans = spans
        self._total_size = cursor
        if sec_size > 0:
            self.geometry = Geometry(max_c + 1, max_h + 1, max_r, sec_size)

    def read_at(self, offset: int, size: int) -> bytes:
        if offset < 0 or offset + size > self._total_size:
            raise ValueError(f"Read out of bounds: offset={offset}, size={size}")
        out = bytearray()
        pos = offset
        rem = size
        for span in self._spans:
            if span.lba_end <= pos:
                continue
            if span.lba_start >= pos + rem:
                break
            chunk_off = pos - span.lba_start
            take = min(rem, span.lba_end - pos)
            self._fp.seek(span.file_offset + chunk_off)
            out.extend(self._fp.read(take))
            pos += take
            rem -= take
        if rem != 0:
            raise EOFError("Incomplete D88 sector read")
        return bytes(out)

    def write_at(self, offset: int, data: bytes) -> None:
        if offset < 0 or offset + len(data) > self._total_size:
            raise ValueError(f"Write out of bounds: offset={offset}, size={len(data)}")
        pos = offset
        data_pos = 0
        rem = len(data)
        for span in self._spans:
            if span.lba_end <= pos:
                continue
            if span.lba_start >= pos + rem:
                break
            chunk_off = pos - span.lba_start
            take = min(rem, span.lba_end - pos)
            self._fp.seek(span.file_offset + chunk_off)
            self._fp.write(data[data_pos : data_pos + take])
            pos += take
            data_pos += take
            rem -= take
        self._fp.flush()

    def size(self) -> int:
        return self._total_size

    def close(self) -> None:
        self._fp.close()


def open_image(path: str | Path, writable: bool = False) -> DiskImage:
    """Open a PC-98 disk image (.img/.raw, .fdi, .hdi, .nhd, .d88)."""
    p = Path(path)
    file_size = p.stat().st_size
    ext = p.suffix.lower()

    with p.open("rb") as fp:
        head = fp.read(min(file_size, 512))

    if head.startswith(b"T98HDDIMAGE.R0") or ext == ".nhd":
        if len(head) < 0x11E:
            raise ValueError("Invalid NHD header")
        hdr_size, cyls, heads, secs, sec_size = struct.unpack_from("<IIHHH", head, 0x110)
        data_size = file_size - hdr_size
        return OffsetDiskImage(
            p, hdr_size, data_size, "nhd", Geometry(cyls, heads, secs, sec_size), writable=writable
        )

    if ext == ".d88":
        return D88Image(p, writable=writable)

    if ext in (".fdi", ".hdi"):
        if len(head) < 32:
            raise ValueError(f"Invalid {ext} header")
        _dummy, _type, hdr_size, data_size, sec_size, secs, heads, cyls = struct.unpack_from("<8I", head, 0)
        if hdr_size == 0:
            hdr_size = 4096
        actual_data = min(data_size, file_size - hdr_size) if data_size > 0 else (file_size - hdr_size)
        return OffsetDiskImage(
            p,
            hdr_size,
            actual_data,
            ext.lstrip("."),
            Geometry(cyls, heads, secs, sec_size),
            writable=writable,
        )

    return OffsetDiskImage(p, 0, file_size, "raw", None, writable=writable)


def write_fdi_from_raw(out_path: Path, raw_data: bytes, geom: Geometry, fdd_type: int = 0x90) -> None:
    """Write an Anex86 .fdi image from raw FD bytes."""
    hdr = bytearray(4096)
    struct.pack_into(
        "<8I",
        hdr,
        0,
        0,
        fdd_type,
        4096,
        len(raw_data),
        geom.sector_size,
        geom.sectors,
        geom.heads,
        geom.cylinders,
    )
    out_path.write_bytes(bytes(hdr) + raw_data)


def write_hdi_from_raw(out_path: Path, raw_data: bytes, geom: Geometry, hdd_type: int = 0) -> None:
    """Write an Anex86 .hdi image from raw HDD bytes."""
    hdr = bytearray(4096)
    struct.pack_into(
        "<8I",
        hdr,
        0,
        0,
        hdd_type,
        4096,
        len(raw_data),
        geom.sector_size,
        geom.sectors,
        geom.heads,
        geom.cylinders,
    )
    out_path.write_bytes(bytes(hdr) + raw_data)


def write_nhd_from_raw(out_path: Path, raw_data: bytes, geom: Geometry, comment: str = "") -> None:
    """Write a T98-Next .nhd image from raw HDD bytes."""
    hdr = bytearray(512)
    hdr[0:15] = b"T98HDDIMAGE.R0\x00"
    if comment:
        cb = comment.encode("ascii", errors="ignore")[:0x100]
        hdr[0x10 : 0x10 + len(cb)] = cb
    struct.pack_into(
        "<IIHHH",
        hdr,
        0x110,
        512,
        geom.cylinders,
        geom.heads,
        geom.sectors,
        geom.sector_size,
    )
    out_path.write_bytes(bytes(hdr) + raw_data)


def write_d88_from_raw(
    out_path: Path, raw_data: bytes, geom: Geometry, media_type: int = 0x20, name: str = "PC98FD"
) -> None:
    """Write a .d88 image from raw FD bytes."""
    n_code = {128: 0, 256: 1, 512: 2, 1024: 3}[geom.sector_size]
    hdr = bytearray(0x2B0)
    name_bytes = name.encode("ascii", errors="ignore")[:16]
    hdr[0 : len(name_bytes)] = name_bytes
    hdr[0x1B] = media_type

    tracks_data = bytearray()
    track_offsets = [0] * 164
    offset = 0x2B0
    lba_idx = 0

    for cyl in range(geom.cylinders):
        for head in range(geom.heads):
            trk_idx = cyl * geom.heads + head
            if trk_idx >= 164:
                break
            track_offsets[trk_idx] = offset
            for sec in range(1, geom.sectors + 1):
                sec_hdr = struct.pack(
                    "<BBBBHBBB5sH",
                    cyl,
                    head,
                    sec,
                    n_code,
                    geom.sectors,
                    0x00,
                    0x00,
                    0x00,
                    b"\x00" * 5,
                    geom.sector_size,
                )
                start = lba_idx * geom.sector_size
                sec_data = raw_data[start : start + geom.sector_size]
                tracks_data.extend(sec_hdr)
                tracks_data.extend(sec_data)
                offset += 16 + geom.sector_size
                lba_idx += 1

    struct.pack_into("<I", hdr, 0x1C, offset)
    struct.pack_into("<164I", hdr, 0x20, *track_offsets)
    out_path.write_bytes(bytes(hdr) + bytes(tracks_data))
