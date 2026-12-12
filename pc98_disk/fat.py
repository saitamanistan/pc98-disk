"""Pure-Python FAT12/FAT16 filesystem reader/writer (supports 256/512/1024B sectors)."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from datetime import datetime

from .image import DiskImage, Geometry

ATTR_READ_ONLY = 0x01
ATTR_HIDDEN = 0x02
ATTR_SYSTEM = 0x04
ATTR_VOLUME_ID = 0x08
ATTR_DIRECTORY = 0x10
ATTR_ARCHIVE = 0x20
ATTR_LFN = 0x0F


@dataclass
class DirEntry:
    name: str
    attr: int
    first_cluster: int
    size: int
    wrt_time: int
    wrt_date: int
    entry_offset: int

    @property
    def is_dir(self) -> bool:
        return bool(self.attr & ATTR_DIRECTORY)

    @property
    def is_volume(self) -> bool:
        return bool(self.attr & ATTR_VOLUME_ID)

    def formatted_mtime(self) -> str:
        year = ((self.wrt_date >> 9) & 0x7F) + 1980
        month = (self.wrt_date >> 5) & 0x0F
        day = self.wrt_date & 0x1F
        hour = (self.wrt_time >> 11) & 0x1F
        minute = (self.wrt_time >> 5) & 0x3F
        return f"{year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}"


def encode_83_name(name: str) -> bytes:
    """Encode a DOS 8.3 filename into 11 uppercase space-padded ASCII bytes."""
    upper = name.upper()
    if upper in (".", ".."):
        return upper.ljust(11, " ").encode("ascii")
    if "." in upper:
        base, ext = upper.rsplit(".", 1)
    else:
        base, ext = upper, ""
    if not base or len(base) > 8 or len(ext) > 3:
        raise ValueError(f"Invalid DOS 8.3 name: {name!r}")
    return (base.ljust(8, " ") + ext.ljust(3, " ")).encode("ascii")


def decode_83_name(raw11: bytes) -> str:
    base = raw11[:8].decode("ascii", errors="replace").rstrip(" ")
    ext = raw11[8:11].decode("ascii", errors="replace").rstrip(" ")
    if ext:
        return f"{base}.{ext}"
    return base


def _dos_now() -> tuple[int, int]:
    now = datetime.now()
    year = max(1980, min(2107, now.year)) - 1980
    wrt_date = (year << 9) | (now.month << 5) | now.day
    wrt_time = (now.hour << 11) | (now.minute << 5) | (now.second // 2)
    return wrt_time, wrt_date


class FatFs:
    """FAT12/FAT16 filesystem mounted at a byte offset in a DiskImage."""

    def __init__(self, img: DiskImage, base_offset: int = 0) -> None:
        self.img = img
        self.base = base_offset

        bpb = img.read_at(base_offset, 64)
        self.bytes_per_sec = struct.unpack_from("<H", bpb, 11)[0]
        self.sec_per_clus = bpb[13]
        self.rsvd_secs = struct.unpack_from("<H", bpb, 14)[0]
        self.num_fats = bpb[16]
        self.root_entries = struct.unpack_from("<H", bpb, 17)[0]
        tot_sec16 = struct.unpack_from("<H", bpb, 19)[0]
        self.media_desc = bpb[21]
        self.fat_secs = struct.unpack_from("<H", bpb, 22)[0]
        tot_sec32 = struct.unpack_from("<I", bpb, 32)[0]
        self.total_secs = tot_sec16 if tot_sec16 != 0 else tot_sec32

        self.fat_offset = self.base + self.rsvd_secs * self.bytes_per_sec
        self.fat_bytes = self.fat_secs * self.bytes_per_sec
        self.root_offset = self.fat_offset + self.num_fats * self.fat_bytes
        self.root_bytes = self.root_entries * 32
        root_secs = (self.root_bytes + self.bytes_per_sec - 1) // self.bytes_per_sec
        self.data_offset = self.root_offset + root_secs * self.bytes_per_sec

        data_secs = self.total_secs - (self.rsvd_secs + self.num_fats * self.fat_secs + root_secs)
        self.total_clusters = data_secs // self.sec_per_clus
        self.is_fat16 = self.total_clusters >= 4085
        self.eoc = 0xFFFF if self.is_fat16 else 0x0FFF
        self.cluster_bytes = self.sec_per_clus * self.bytes_per_sec

    @property
    def fat_type(self) -> str:
        return "FAT16" if self.is_fat16 else "FAT12"

    def _read_fat(self) -> bytearray:
        return bytearray(self.img.read_at(self.fat_offset, self.fat_bytes))

    def _write_fat(self, fat: bytes) -> None:
        for i in range(self.num_fats):
            self.img.write_at(self.fat_offset + i * self.fat_bytes, fat)

    def _get_fat_entry(self, fat: bytes, cluster: int) -> int:
        if self.is_fat16:
            return struct.unpack_from("<H", fat, cluster * 2)[0]
        idx = cluster + (cluster // 2)
        val = struct.unpack_from("<H", fat, idx)[0]
        return (val >> 4) if (cluster & 1) else (val & 0x0FFF)

    def _set_fat_entry(self, fat: bytearray, cluster: int, value: int) -> None:
        if self.is_fat16:
            struct.pack_into("<H", fat, cluster * 2, value & 0xFFFF)
            return
        idx = cluster + (cluster // 2)
        cur = struct.unpack_from("<H", fat, idx)[0]
        if cluster & 1:
            new_val = (cur & 0x000F) | ((value & 0x0FFF) << 4)
        else:
            new_val = (cur & 0xF000) | (value & 0x0FFF)
        struct.pack_into("<H", fat, idx, new_val)

    def _is_eoc(self, val: int) -> bool:
        return val >= (0xFFF8 if self.is_fat16 else 0x0FF8)

    def _cluster_offset(self, cluster: int) -> int:
        return self.data_offset + (cluster - 2) * self.cluster_bytes

    def _cluster_chain(self, fat: bytes, start: int) -> list[int]:
        if start < 2:
            return []
        chain: list[int] = []
        cur = start
        seen: set[int] = set()
        while 2 <= cur < self.total_clusters + 2:
            if cur in seen:
                raise ValueError(f"Circular cluster chain at {cur}")
            seen.add(cur)
            chain.append(cur)
            nxt = self._get_fat_entry(fat, cur)
            if self._is_eoc(nxt) or nxt == 0:
                break
            cur = nxt
        return chain

    def free_bytes(self) -> int:
        fat = self._read_fat()
        free = 0
        for c in range(2, self.total_clusters + 2):
            if self._get_fat_entry(fat, c) == 0:
                free += 1
        return free * self.cluster_bytes

    def _dir_sectors(self, dir_cluster: int | None) -> list[tuple[int, int]]:
        """Return list of (byte_offset, byte_length) regions for a directory."""
        if dir_cluster is None:
            return [(self.root_offset, self.root_bytes)]
        fat = self._read_fat()
        return [(self._cluster_offset(c), self.cluster_bytes) for c in self._cluster_chain(fat, dir_cluster)]

    def _read_dir_entries(self, dir_cluster: int | None, include_volume: bool = False) -> list[DirEntry]:
        entries: list[DirEntry] = []
        for reg_off, reg_len in self._dir_sectors(dir_cluster):
            buf = self.img.read_at(reg_off, reg_len)
            for off in range(0, reg_len, 32):
                raw = buf[off : off + 32]
                first = raw[0]
                if first == 0x00:
                    return entries
                if first == 0xE5:
                    continue
                attr = raw[11]
                if attr == ATTR_LFN:
                    continue
                if (attr & ATTR_VOLUME_ID) and not include_volume:
                    continue
                name = decode_83_name(raw[:11])
                wrt_time, wrt_date, clus, size = struct.unpack_from("<HHHI", raw, 22)
                entries.append(
                    DirEntry(name, attr, clus, size, wrt_time, wrt_date, reg_off + off)
                )
        return entries

    def _resolve_dir(self, dos_path: str) -> tuple[int | None, str]:
        parts = [p for p in dos_path.replace("\\", "/").split("/") if p and p != "."]
        if not parts:
            return None, ""
        cur_clus: int | None = None
        for part in parts[:-1]:
            entries = self._read_dir_entries(cur_clus)
            match = next((e for e in entries if e.name.upper() == part.upper() and e.is_dir), None)
            if match is None:
                raise FileNotFoundError(f"Directory not found: {part}")
            cur_clus = match.first_cluster if match.first_cluster != 0 else None
        return cur_clus, parts[-1]

    def list_dir(self, dos_path: str = "/") -> list[DirEntry]:
        parts = [p for p in dos_path.replace("\\", "/").split("/") if p and p != "."]
        cur_clus: int | None = None
        for part in parts:
            entries = self._read_dir_entries(cur_clus)
            match = next((e for e in entries if e.name.upper() == part.upper() and e.is_dir), None)
            if match is None:
                raise FileNotFoundError(f"Directory not found: {dos_path}")
            cur_clus = match.first_cluster if match.first_cluster != 0 else None
        return self._read_dir_entries(cur_clus)

    def read_file(self, dos_path: str) -> bytes:
        dir_clus, filename = self._resolve_dir(dos_path)
        if not filename:
            raise IsADirectoryError(dos_path)
        entries = self._read_dir_entries(dir_clus)
        target = encode_83_name(filename)
        match = next((e for e in entries if encode_83_name(e.name) == target and not e.is_dir), None)
        if match is None:
            raise FileNotFoundError(f"File not found: {dos_path}")
        if match.size == 0 or match.first_cluster < 2:
            return b""
        fat = self._read_fat()
        out = bytearray()
        for clus in self._cluster_chain(fat, match.first_cluster):
            out.extend(self.img.read_at(self._cluster_offset(clus), self.cluster_bytes))
        return bytes(out[: match.size])

    def _alloc_clusters(self, fat: bytearray, count: int) -> list[int]:
        if count == 0:
            return []
        allocated: list[int] = []
        for c in range(2, self.total_clusters + 2):
            if self._get_fat_entry(fat, c) == 0:
                allocated.append(c)
                if len(allocated) == count:
                    break
        if len(allocated) < count:
            raise OSError("No space left on disk image")
        for i, c in enumerate(allocated):
            nxt = allocated[i + 1] if i + 1 < len(allocated) else self.eoc
            self._set_fat_entry(fat, c, nxt)
        return allocated

    def _free_chain(self, fat: bytearray, start: int) -> None:
        for c in self._cluster_chain(fat, start):
            self._set_fat_entry(fat, c, 0)

    def _find_free_dir_slot(self, dir_cluster: int | None) -> int:
        for reg_off, reg_len in self._dir_sectors(dir_cluster):
            buf = self.img.read_at(reg_off, reg_len)
            for off in range(0, reg_len, 32):
                if buf[off] in (0x00, 0xE5):
                    return reg_off + off
        if dir_cluster is None:
            raise OSError("Root directory is full")
        fat = self._read_fat()
        chain = self._cluster_chain(fat, dir_cluster)
        new_c = self._alloc_clusters(fat, 1)[0]
        self._set_fat_entry(fat, chain[-1], new_c)
        self._write_fat(fat)
        self.img.write_at(self._cluster_offset(new_c), b"\x00" * self.cluster_bytes)
        return self._cluster_offset(new_c)

    def write_file(self, dos_path: str, data: bytes) -> None:
        dir_clus, filename = self._resolve_dir(dos_path)
        if not filename:
            raise IsADirectoryError(dos_path)
        raw_name = encode_83_name(filename)
        entries = self._read_dir_entries(dir_clus)
        existing = next((e for e in entries if encode_83_name(e.name) == raw_name), None)
        if existing and existing.is_dir:
            raise IsADirectoryError(dos_path)

        fat = self._read_fat()
        if existing and existing.first_cluster >= 2:
            self._free_chain(fat, existing.first_cluster)

        needed = (len(data) + self.cluster_bytes - 1) // self.cluster_bytes if data else 0
        clusters = self._alloc_clusters(fat, needed)
        self._write_fat(fat)

        for idx, clus in enumerate(clusters):
            chunk = data[idx * self.cluster_bytes : (idx + 1) * self.cluster_bytes]
            if len(chunk) < self.cluster_bytes:
                chunk = chunk + b"\x00" * (self.cluster_bytes - len(chunk))
            self.img.write_at(self._cluster_offset(clus), chunk)

        slot_off = existing.entry_offset if existing else self._find_free_dir_slot(dir_clus)
        wrt_time, wrt_date = _dos_now()
        first_clus = clusters[0] if clusters else 0
        entry = bytearray(32)
        entry[0:11] = raw_name
        entry[11] = ATTR_ARCHIVE
        struct.pack_into("<HHHI", entry, 22, wrt_time, wrt_date, first_clus, len(data))
        self.img.write_at(slot_off, bytes(entry))

    def remove_file(self, dos_path: str) -> None:
        dir_clus, filename = self._resolve_dir(dos_path)
        raw_name = encode_83_name(filename)
        entries = self._read_dir_entries(dir_clus)
        existing = next((e for e in entries if encode_83_name(e.name) == raw_name), None)
        if existing is None:
            raise FileNotFoundError(f"File not found: {dos_path}")
        if existing.is_dir:
            raise IsADirectoryError(dos_path)
        if existing.first_cluster >= 2:
            fat = self._read_fat()
            self._free_chain(fat, existing.first_cluster)
            self._write_fat(fat)
        self.img.write_at(existing.entry_offset, b"\xe5")

    def make_dir(self, dos_path: str) -> None:
        dir_clus, dirname = self._resolve_dir(dos_path)
        raw_name = encode_83_name(dirname)
        entries = self._read_dir_entries(dir_clus)
        if any(encode_83_name(e.name) == raw_name for e in entries):
            raise FileExistsError(dos_path)

        fat = self._read_fat()
        new_c = self._alloc_clusters(fat, 1)[0]
        self._write_fat(fat)

        wrt_time, wrt_date = _dos_now()
        dir_buf = bytearray(self.cluster_bytes)
        dir_buf[0:11] = b".          "
        dir_buf[11] = ATTR_DIRECTORY
        struct.pack_into("<HHHI", dir_buf, 22, wrt_time, wrt_date, new_c, 0)

        dir_buf[32:43] = b"..         "
        dir_buf[43] = ATTR_DIRECTORY
        struct.pack_into("<HHHI", dir_buf, 54, wrt_time, wrt_date, dir_clus or 0, 0)
        self.img.write_at(self._cluster_offset(new_c), bytes(dir_buf))

        slot_off = self._find_free_dir_slot(dir_clus)
        entry = bytearray(32)
        entry[0:11] = raw_name
        entry[11] = ATTR_DIRECTORY
        struct.pack_into("<HHHI", entry, 22, wrt_time, wrt_date, new_c, 0)
        self.img.write_at(slot_off, bytes(entry))


def format_fat12_fd(geom: Geometry, media_desc: int = 0xFE, sec_per_clus: int = 1, root_entries: int = 192, fat_secs: int = 2) -> bytes:
    """Create a blank FAT12 floppy disk image matching the given geometry."""
    total_secs = geom.cylinders * geom.heads * geom.sectors
    data = bytearray(total_secs * geom.sector_size)

    # Minimal BPB (PC-98 2HD defaults: 1024B/sec, 1 sec/clus, 192 root entries, 2 FATs x 2 secs)
    bpb = bytearray(geom.sector_size)
    bpb[0:3] = b"\xEB\x3C\x90"
    bpb[3:11] = b"PC98DISK"
    struct.pack_into(
        "<HBHBHHBHHH",
        bpb,
        11,
        geom.sector_size,
        sec_per_clus,
        1,          # reserved sectors
        2,          # num FATs
        root_entries,
        total_secs,
        media_desc,
        fat_secs,
        geom.sectors,
        geom.heads,
    )
    bpb[36] = 0x00
    bpb[38] = 0x29
    struct.pack_into("<I", bpb, 39, 0x19980980)
    bpb[43:54] = b"NO NAME    "
    bpb[54:62] = b"FAT12   "
    if geom.sector_size >= 512:
        bpb[510:512] = b"\x55\xAA"
    data[0 : geom.sector_size] = bpb

    # Initialize both FAT tables with media descriptor + 0xFF, 0xFF
    fat_init = bytes([media_desc, 0xFF, 0xFF])
    fat_bytes = fat_secs * geom.sector_size
    fat1_off = geom.sector_size
    fat2_off = fat1_off + fat_bytes
    data[fat1_off : fat1_off + 3] = fat_init
    data[fat2_off : fat2_off + 3] = fat_init

    return bytes(data)
