"""PC-98 partition table and FAT BPB detection."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .image import DiskImage, Geometry


@dataclass
class Partition:
    index: int
    name: str
    mid: int
    sid: int
    byte_offset: int
    byte_size: int | None
    scheme: str = "pc98"


def is_valid_bpb(sector: bytes) -> bool:
    """Return True if sector looks like a FAT12/FAT16 BPB."""
    if len(sector) < 64:
        return False
    if sector[0] not in (0xEB, 0xE9):
        return False
    bytes_per_sec = struct.unpack_from("<H", sector, 11)[0]
    sec_per_clus = sector[13]
    rsvd_secs = struct.unpack_from("<H", sector, 14)[0]
    num_fats = sector[16]
    root_entries = struct.unpack_from("<H", sector, 17)[0]
    if bytes_per_sec not in (128, 256, 512, 1024, 2048, 4096):
        return False
    if sec_per_clus == 0 or (sec_per_clus & (sec_per_clus - 1)) != 0:
        return False
    if rsvd_secs == 0 or num_fats == 0 or num_fats > 4:
        return False
    if root_entries == 0:
        return False
    return True


def _parse_pc98_table(
    img: DiskImage, table_offset: int, geom: Geometry
) -> list[Partition]:
    if table_offset + 512 > img.size():
        return []
    buf = img.read_at(table_offset, min(512, img.size() - table_offset))
    parts: list[Partition] = []
    for idx in range(len(buf) // 32):
        entry = buf[idx * 32 : (idx + 1) * 32]
        mid, sid = entry[0], entry[1]
        if mid == 0 and sid == 0:
            continue
        start_sec, start_head, start_cyl = struct.unpack_from("<BBH", entry, 8)
        end_sec, end_head, end_cyl = struct.unpack_from("<BBH", entry, 12)
        name_raw = entry[16:32].split(b"\x00", 1)[0]
        name = name_raw.decode("ascii", errors="replace").strip()

        start_lba = (start_cyl * geom.heads + start_head) * geom.sectors + start_sec
        end_lba = (end_cyl * geom.heads + end_head) * geom.sectors + end_sec
        byte_off = start_lba * geom.sector_size
        byte_sz = (end_lba - start_lba + 1) * geom.sector_size if end_lba >= start_lba else None

        if byte_off + 512 <= img.size():
            bpb = img.read_at(byte_off, 512)
            if is_valid_bpb(bpb):
                parts.append(Partition(idx, name or f"part{idx}", mid, sid, byte_off, byte_sz))
    return parts


def _parse_mbr_table(img: DiskImage) -> list[Partition]:
    """Parse an IBM PC / PC-AT / DOS/V MBR partition table at LBA 0 (512B sectors)."""
    if img.size() < 512:
        return []
    mbr = img.read_at(0, 512)
    if mbr[510:512] != b"\x55\xAA":
        return []
    parts: list[Partition] = []
    for idx in range(4):
        entry = mbr[446 + idx * 16 : 446 + (idx + 1) * 16]
        status = entry[0]
        part_type = entry[4]
        lba_start, lba_count = struct.unpack_from("<II", entry, 8)
        if part_type == 0 or lba_start == 0 or lba_count == 0:
            continue
        byte_off = lba_start * 512
        byte_sz = lba_count * 512
        if byte_off + 512 <= img.size():
            bpb = img.read_at(byte_off, 512)
            if is_valid_bpb(bpb):
                parts.append(Partition(idx, f"MBR{idx}", part_type, status, byte_off, byte_sz, scheme="mbr"))
    return parts


def detect_partitions(
    img: DiskImage, geometry_override: Geometry | None = None
) -> list[Partition]:
    """Detect FAT partitions in a PC-98 or IBM PC/AT (MBR) FD or HDD image."""
    sec0 = img.read_at(0, min(512, img.size()))
    if is_valid_bpb(sec0):
        return [Partition(0, "FLOPPY/RAW", 0, 0, 0, img.size(), scheme="superfloppy")]

    # Check IBM PC/AT MBR partition table first when signature 0x55AA is present
    mbr_parts = _parse_mbr_table(img)
    if mbr_parts:
        return mbr_parts

    geom = geometry_override or img.geometry
    candidates: list[Geometry] = []
    if geom is not None:
        candidates.append(geom)
    else:
        # Common PC-98 IDE/SASI geometries for raw HDD images without headers
        for sec_size in (512, 256):
            for heads, spt in ((8, 17), (8, 33), (4, 17), (4, 33), (16, 63), (8, 32)):
                candidates.append(Geometry(0, heads, spt, sec_size))

    for g in candidates:
        for table_off in (g.sector_size, 512, 256):
            parts = _parse_pc98_table(img, table_off, g)
            if parts:
                return parts

    return []
