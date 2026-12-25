"""N88-DISK-BASIC(86) floppy disk filesystem reader/writer/formatter (2D, 2DD, 2HD)."""

from __future__ import annotations

from dataclasses import dataclass

from .image import DiskImage, Geometry

ATTR_BINARY = 0x01
ATTR_ASCII = 0x00
ATTR_BASIC_TOKEN = 0x80


@dataclass(frozen=True)
class N88Layout:
    name: str
    geometry: Geometry
    secs_per_clus: int
    total_clusters: int
    sys_track: int
    dir_secs: tuple[int, int]  # (start_1based, count)
    id_sec: int                # 1-based sector on sys_track
    fat_secs: tuple[int, ...]  # 1-based sector numbers on sys_track (3 copies)
    reserved_clusters: tuple[int, ...]
    fdd_type: int
    media_type: int


# Standard N88-DISK-BASIC(86) FDD layouts (256 bytes/sector)
N88_LAYOUTS: dict[str, N88Layout] = {
    "2d": N88Layout(
        name="2d",
        geometry=Geometry(40, 2, 16, 256),
        secs_per_clus=8,
        total_clusters=160,
        sys_track=37,  # C=18, H=1
        dir_secs=(1, 12),
        id_sec=13,
        fat_secs=(14, 15, 16),
        reserved_clusters=(74, 75),
        fdd_type=0x70,
        media_type=0x00,
    ),
    "2dd": N88Layout(
        name="2dd",
        geometry=Geometry(80, 2, 16, 256),
        secs_per_clus=16,
        total_clusters=160,
        sys_track=74,  # C=37, H=0 (also check track 80 on detect)
        dir_secs=(1, 12),
        id_sec=13,
        fat_secs=(14, 15, 16),
        reserved_clusters=(74,),
        fdd_type=0x70,
        media_type=0x10,
    ),
    "2hd": N88Layout(
        name="2hd",
        geometry=Geometry(77, 2, 26, 256),
        secs_per_clus=26,
        total_clusters=154,
        sys_track=70,  # C=35, H=0
        dir_secs=(1, 22),
        id_sec=23,
        fat_secs=(24, 25, 26),
        reserved_clusters=(70,),
        fdd_type=0x90,
        media_type=0x20,
    ),
}

# Alternate 2DD layout used by some PC-88/PC-98 tools (system track at track 80 = C=40, H=0)
_N88_2DD_ALT = N88Layout(
    name="2dd",
    geometry=Geometry(80, 2, 16, 256),
    secs_per_clus=16,
    total_clusters=160,
    sys_track=80,
    dir_secs=(1, 12),
    id_sec=13,
    fat_secs=(14, 15, 16),
    reserved_clusters=(80,),
    fdd_type=0x70,
    media_type=0x10,
)


@dataclass
class N88DirEntry:
    name: str
    attr: int
    first_cluster: int
    size: int
    entry_offset: int

    @property
    def is_dir(self) -> bool:
        return False

    def formatted_mtime(self) -> str:
        return f"attr=0x{self.attr:02X}"


def encode_n88_name(filename: str) -> bytes:
    """Encode an N88-BASIC 6.3 filename into 9 space-padded uppercase ASCII bytes."""
    clean = filename.replace("\\", "/").split("/")[-1].strip().upper()
    if "." in clean:
        base, ext = clean.rsplit(".", 1)
    else:
        base, ext = clean, ""
    if not base or len(base) > 6 or len(ext) > 3:
        raise ValueError(f"Invalid N88-BASIC 6.3 filename: {filename!r} (max 6 chars + 3 ext)")
    return (base.ljust(6, " ") + ext.ljust(3, " ")).encode("ascii")


def decode_n88_name(raw9: bytes) -> str:
    base = raw9[:6].decode("ascii", errors="replace").rstrip(" ")
    ext = raw9[6:9].decode("ascii", errors="replace").rstrip(" ")
    return f"{base}.{ext}" if ext else base


def _track_sector_offset(layout: N88Layout, track: int, sec_1based: int) -> int:
    g = layout.geometry
    return (track * g.sectors + (sec_1based - 1)) * g.sector_size


def _cluster_offset(layout: N88Layout, cluster: int) -> int:
    return cluster * layout.secs_per_clus * layout.geometry.sector_size


def format_n88_fd(media: str = "2hd") -> tuple[bytes, N88Layout]:
    """Create a blank formatted N88-DISK-BASIC(86) floppy image (2d, 2dd, or 2hd)."""
    key = media.lower()
    if key not in N88_LAYOUTS:
        raise ValueError(f"Unsupported N88-BASIC media type: {media!r} (expected 2d, 2dd, or 2hd)")
    layout = N88_LAYOUTS[key]
    g = layout.geometry
    data = bytearray(g.cylinders * g.heads * g.sectors * g.sector_size)

    # Directory area filled with 0xFF (empty entries)
    dir_start, dir_count = layout.dir_secs
    dir_off = _track_sector_offset(layout, layout.sys_track, dir_start)
    dir_bytes = dir_count * g.sector_size
    data[dir_off : dir_off + dir_bytes] = b"\xFF" * dir_bytes

    # ID sector initialized to 0x00
    id_off = _track_sector_offset(layout, layout.sys_track, layout.id_sec)
    data[id_off : id_off + g.sector_size] = b"\x00" * g.sector_size

    # FAT sector initialized: 0xFF=free, 0xFE=system reserved (3 redundant copies)
    fat = bytearray([0xFF] * g.sector_size)
    for c in layout.reserved_clusters:
        fat[c] = 0xFE
    for sec in layout.fat_secs:
        off = _track_sector_offset(layout, layout.sys_track, sec)
        data[off : off + g.sector_size] = fat

    return bytes(data), layout


def detect_n88_layout(img: DiskImage) -> N88Layout | None:
    """Detect whether an image looks like an N88-DISK-BASIC(86) FDD."""
    sz = img.size()
    candidates = [N88_LAYOUTS["2d"], N88_LAYOUTS["2dd"], _N88_2DD_ALT, N88_LAYOUTS["2hd"]]
    for layout in candidates:
        g = layout.geometry
        expected = g.cylinders * g.heads * g.sectors * g.sector_size
        if sz != expected:
            continue
        fats = [
            img.read_at(_track_sector_offset(layout, layout.sys_track, sec), g.sector_size)
            for sec in layout.fat_secs
        ]
        # Require redundant FAT copies to match and system clusters marked reserved (0xFE)
        if fats[0] == fats[1] == fats[2] and all(fats[0][c] == 0xFE for c in layout.reserved_clusters):
            return layout
    return None


class N88Fs:
    """N88-DISK-BASIC(86) floppy filesystem mounted on a DiskImage."""

    fat_type = "N88-BASIC"

    def __init__(self, img: DiskImage, layout: N88Layout) -> None:
        self.img = img
        self.layout = layout
        self.bytes_per_sec = layout.geometry.sector_size
        self.cluster_bytes = layout.secs_per_clus * self.bytes_per_sec

    def _read_fat(self) -> bytearray:
        sec = self.layout.fat_secs[0]
        return bytearray(self.img.read_at(_track_sector_offset(self.layout, self.layout.sys_track, sec), self.bytes_per_sec))

    def _write_fat(self, fat: bytes) -> None:
        for sec in self.layout.fat_secs:
            self.img.write_at(_track_sector_offset(self.layout, self.layout.sys_track, sec), fat)

    def _chain_and_sectors(self, fat: bytes, start: int) -> tuple[list[int], int]:
        """Return (cluster_chain, last_cluster_used_sectors)."""
        chain: list[int] = []
        cur = start
        seen: set[int] = set()
        max_c = self.layout.total_clusters
        while 0 <= cur < max_c:
            if cur in seen:
                raise ValueError(f"Circular N88 FAT chain at cluster {cur}")
            seen.add(cur)
            chain.append(cur)
            val = fat[cur]
            if 0xC0 <= val <= 0xDF:
                used_secs = val - 0xC0
                if used_secs == 0:
                    used_secs = self.layout.secs_per_clus
                return chain, min(used_secs, self.layout.secs_per_clus)
            if val >= 0xFE:
                return chain, self.layout.secs_per_clus
            cur = val
        return chain, self.layout.secs_per_clus

    def free_bytes(self) -> int:
        fat = self._read_fat()
        free = sum(1 for c in range(self.layout.total_clusters) if fat[c] == 0xFF)
        return free * self.cluster_bytes

    def list_dir(self, _path: str = "/") -> list[N88DirEntry]:
        fat = self._read_fat()
        dir_start, dir_count = self.layout.dir_secs
        dir_off = _track_sector_offset(self.layout, self.layout.sys_track, dir_start)
        dir_len = dir_count * self.bytes_per_sec
        buf = self.img.read_at(dir_off, dir_len)

        entries: list[N88DirEntry] = []
        for off in range(0, dir_len, 16):
            raw = buf[off : off + 16]
            first = raw[0]
            if first == 0xFF:
                break
            if first == 0x00:
                continue
            name = decode_n88_name(raw[:9])
            attr = raw[9]
            clus = raw[10]
            chain, last_secs = self._chain_and_sectors(fat, clus)
            if chain:
                total_secs = (len(chain) - 1) * self.layout.secs_per_clus + last_secs
                size = total_secs * self.bytes_per_sec
            else:
                size = 0
            entries.append(N88DirEntry(name, attr, clus, size, dir_off + off))
        return entries

    def _find_entry(self, dos_path: str) -> N88DirEntry | None:
        target = encode_n88_name(dos_path)
        for e in self.list_dir("/"):
            if encode_n88_name(e.name) == target:
                return e
        return None

    def read_file(self, dos_path: str) -> bytes:
        entry = self._find_entry(dos_path)
        if entry is None:
            raise FileNotFoundError(f"File not found: {dos_path}")
        fat = self._read_fat()
        chain, last_secs = self._chain_and_sectors(fat, entry.first_cluster)
        out = bytearray()
        for i, clus in enumerate(chain):
            n_secs = last_secs if i == len(chain) - 1 else self.layout.secs_per_clus
            out.extend(self.img.read_at(_cluster_offset(self.layout, clus), n_secs * self.bytes_per_sec))
        return bytes(out)

    def _alloc_clusters(self, fat: bytearray, count: int, last_used_secs: int) -> list[int]:
        allocated: list[int] = []
        for c in range(self.layout.total_clusters):
            if fat[c] == 0xFF:
                allocated.append(c)
                if len(allocated) == count:
                    break
        if len(allocated) < count:
            raise OSError("No space left on N88-BASIC disk image")
        for i, c in enumerate(allocated):
            if i + 1 < len(allocated):
                fat[c] = allocated[i + 1]
            else:
                fat[c] = 0xC0 + last_used_secs
        return allocated

    def _find_free_dir_slot(self) -> int:
        dir_start, dir_count = self.layout.dir_secs
        dir_off = _track_sector_offset(self.layout, self.layout.sys_track, dir_start)
        dir_len = dir_count * self.bytes_per_sec
        buf = self.img.read_at(dir_off, dir_len)
        for off in range(0, dir_len, 16):
            if buf[off] in (0xFF, 0x00):
                return dir_off + off
        raise OSError("N88-BASIC directory is full")

    def write_file(self, dos_path: str, data: bytes, attr: int = ATTR_BINARY) -> None:
        raw_name = encode_n88_name(dos_path)
        existing = self._find_entry(dos_path)
        fat = self._read_fat()
        if existing is not None:
            chain, _ = self._chain_and_sectors(fat, existing.first_cluster)
            for c in chain:
                fat[c] = 0xFF

        total_secs = max(1, (len(data) + self.bytes_per_sec - 1) // self.bytes_per_sec)
        spc = self.layout.secs_per_clus
        needed_clus = (total_secs + spc - 1) // spc
        last_used_secs = total_secs - (needed_clus - 1) * spc

        clusters = self._alloc_clusters(fat, needed_clus, last_used_secs)
        self._write_fat(fat)

        for i, clus in enumerate(clusters):
            chunk = data[i * self.cluster_bytes : (i + 1) * self.cluster_bytes]
            if len(chunk) < self.cluster_bytes:
                chunk = chunk + b"\x00" * (self.cluster_bytes - len(chunk))
            self.img.write_at(_cluster_offset(self.layout, clus), chunk)

        slot_off = existing.entry_offset if existing is not None else self._find_free_dir_slot()
        entry = bytearray(16)
        entry[0:9] = raw_name
        entry[9] = attr
        entry[10] = clusters[0]
        self.img.write_at(slot_off, bytes(entry))

    def remove_file(self, dos_path: str) -> None:
        existing = self._find_entry(dos_path)
        if existing is None:
            raise FileNotFoundError(f"File not found: {dos_path}")
        fat = self._read_fat()
        chain, _ = self._chain_and_sectors(fat, existing.first_cluster)
        for c in chain:
            fat[c] = 0xFF
        self._write_fat(fat)
        self.img.write_at(existing.entry_offset, b"\x00")

    def make_dir(self, _dos_path: str) -> None:
        raise NotImplementedError("N88-DISK-BASIC does not support subdirectories")
