"""Detailed HDD/FDD image structure analyzer for PC-98 disk images."""

from __future__ import annotations

import struct
from pathlib import Path

from .fat import FatFs
from .image import DiskImage, Geometry, open_image
from .partition import is_valid_bpb

_D88_MEDIA_NAMES = {
    0x00: "2D",
    0x10: "2DD",
    0x20: "2HD",
    0x30: "1.44MB",
}

_MID_HINTS = {
    0x00: "Free/Unused",
    0x10: "N88-BASIC",
    0x11: "N88-BASIC",
    0x14: "MS-DOS (16-bit)",
    0x20: "MS-DOS",
    0x21: "MS-DOS",
    0x24: "MS-DOS (FAT16 >32MB)",
    0x80: "MINIX",
    0x81: "Linux",
    0xA5: "FreeBSD(98)",
    0xC4: "FreeBSD(98)",
}


def _analyze_d88(path: Path, show_all_tracks: bool = False) -> list[str]:
    lines: list[str] = []
    with path.open("rb") as fp:
        hdr = fp.read(0x2B0)
        if len(hdr) < 0x2B0:
            return ["D88: invalid header (too short)"]

        name = hdr[0:17].split(b"\x00", 1)[0].decode("ascii", errors="replace")
        wp = bool(hdr[0x1A] & 0x10)
        media = hdr[0x1B]
        disk_size = struct.unpack_from("<I", hdr, 0x1C)[0]
        track_offsets = struct.unpack_from("<164I", hdr, 0x20)

        lines.append(
            f"D88 Header: name={name!r} media=0x{media:02X}({_D88_MEDIA_NAMES.get(media, 'unknown')}) "
            f"write_protect={wp} declared_size={disk_size} file_size={path.stat().st_size}"
        )

        track_summaries: list[tuple[int, str]] = []
        for idx, trk_off in enumerate(track_offsets):
            if trk_off == 0:
                continue
            fp.seek(trk_off)
            first = fp.read(16)
            if len(first) < 16:
                continue
            num_secs = struct.unpack_from("<H", first, 4)[0]
            fp.seek(trk_off)
            sec_sizes: set[int] = set()
            r_list: list[int] = []
            c_val, h_val = first[0], first[1]
            err_count = 0
            for _ in range(num_secs):
                sh = fp.read(16)
                if len(sh) < 16:
                    break
                r_list.append(sh[2])
                if sh[8] != 0:
                    err_count += 1
                sz = struct.unpack_from("<H", sh, 14)[0]
                sec_sizes.add(sz)
                fp.seek(sz, 1)

            sizes_str = "/".join(str(s) for s in sorted(sec_sizes)) + "B"
            r_range = f"R={min(r_list)}..{max(r_list)}" if r_list else "R=none"
            err_str = f" errors={err_count}" if err_count else ""
            summary = f"C={c_val} H={h_val}: {num_secs}x{sizes_str} ({r_range}){err_str}"
            track_summaries.append((idx, summary))

        lines.append(f"Formatted tracks: {len(track_summaries)}")
        if show_all_tracks:
            for idx, s in track_summaries:
                lines.append(f"  Track {idx:3d}: {s}")
        elif track_summaries:
            # Group consecutive tracks with identical sector layout (ignoring C/H)
            prev_pattern = None
            group_start = None
            for idx, s in track_summaries:
                pattern = s.split(": ", 1)[1]
                if pattern != prev_pattern:
                    if prev_pattern is not None:
                        lines.append(f"  Tracks {group_start}..{prev_idx}: {prev_pattern}")
                    prev_pattern = pattern
                    group_start = idx
                prev_idx = idx
            if prev_pattern is not None:
                lines.append(f"  Tracks {group_start}..{prev_idx}: {prev_pattern}")
    return lines


def _analyze_container_header(path: Path, img: DiskImage, show_all_tracks: bool) -> list[str]:
    lines = [f"File: {path}", f"Container: {img.format_name} (data_size={img.size()} bytes)"]
    if img.format_name == "d88":
        lines.extend(_analyze_d88(path, show_all_tracks=show_all_tracks))
        return lines

    with path.open("rb") as fp:
        head = fp.read(512)

    if img.format_name in ("fdi", "hdi") and len(head) >= 32:
        dummy, fdd_type, hdr_size, data_size, sec_size, secs, heads, cyls = struct.unpack_from("<8I", head, 0)
        lines.append(
            f"{img.format_name.upper()} Header: type=0x{fdd_type:X} hdr_size={hdr_size} "
            f"data_size={data_size} C={cyls} H={heads} S={secs} B={sec_size}"
        )
    elif img.format_name == "nhd" and len(head) >= 0x11E:
        comment = head[0x10:0x110].split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()
        hdr_size, cyls, heads, secs, sec_size = struct.unpack_from("<IIHHH", head, 0x110)
        lines.append(
            f"NHD Header: hdr_size={hdr_size} C={cyls} H={heads} S={secs} B={sec_size} "
            f"comment={comment!r}"
        )
    return lines


def _analyze_bpb(img: DiskImage, offset: int, label: str) -> list[str]:
    if offset + 64 > img.size():
        return []
    bpb = img.read_at(offset, min(512, img.size() - offset))
    if not is_valid_bpb(bpb):
        return []
    oem = bpb[3:11].decode("ascii", errors="replace").rstrip()
    bps = struct.unpack_from("<H", bpb, 11)[0]
    spc = bpb[13]
    rsvd = struct.unpack_from("<H", bpb, 14)[0]
    nfats = bpb[16]
    root_ent = struct.unpack_from("<H", bpb, 17)[0]
    tot16 = struct.unpack_from("<H", bpb, 19)[0]
    media = bpb[21]
    fat_secs = struct.unpack_from("<H", bpb, 22)[0]
    spt = struct.unpack_from("<H", bpb, 24)[0]
    heads = struct.unpack_from("<H", bpb, 26)[0]
    tot32 = struct.unpack_from("<I", bpb, 32)[0]
    tot = tot16 if tot16 != 0 else tot32
    fs = FatFs(img, offset)
    return [
        f"{label} BPB ({fs.fat_type}): OEM={oem!r} bps={bps} spc={spc} rsvd={rsvd} "
        f"fats={nfats} root={root_ent} tot_secs={tot} media=0x{media:02X} "
        f"fat_secs={fat_secs} spt={spt} heads={heads} free={fs.free_bytes()}B"
    ]


def _analyze_pc98_partitions(img: DiskImage, geom: Geometry | None) -> list[str]:
    g = geom or img.geometry
    if g is None:
        # Try common PC-98 sector sizes to inspect raw partition table
        for sec_sz in (512, 256):
            for heads, spt in ((8, 17), (8, 33), (4, 17), (16, 63), (8, 32)):
                cand = Geometry(0, heads, spt, sec_sz)
                for toff in (sec_sz, 512, 256):
                    if toff + 512 <= img.size():
                        buf = img.read_at(toff, 512)
                        # Check if first entry looks plausible
                        mid, sid = buf[0], buf[1]
                        if mid != 0 and (sid & 0x80 or mid in _MID_HINTS):
                            s_sec, s_head, s_cyl = struct.unpack_from("<BBH", buf, 8)
                            off = ((s_cyl * cand.heads + s_head) * cand.sectors + s_sec) * cand.sector_size
                            if off + 64 <= img.size() and is_valid_bpb(img.read_at(off, 64)):
                                g = cand
                                break
                if g is not None:
                    break
            if g is not None:
                break

    if g is None:
        return ["Partition Table: unknown geometry (pass --chs H,S,B for raw HDDs)"]

    table_off = g.sector_size if g.sector_size in (256, 512) else 512
    if table_off + 512 > img.size():
        return []

    buf = img.read_at(table_off, 512)
    lines = [f"Partition Table at offset 0x{table_off:X} (using H={g.heads} S={g.sectors} B={g.sector_size}):"]
    found_any = False
    for idx in range(16):
        entry = buf[idx * 32 : (idx + 1) * 32]
        mid, sid = entry[0], entry[1]
        if mid == 0 and sid == 0:
            continue
        found_any = True
        ipl_s, ipl_h, ipl_c = struct.unpack_from("<BBH", entry, 4)
        s_s, s_h, s_c = struct.unpack_from("<BBH", entry, 8)
        e_s, e_h, e_c = struct.unpack_from("<BBH", entry, 12)
        name = entry[16:32].split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()

        start_lba = (s_c * g.heads + s_h) * g.sectors + s_s
        end_lba = (e_c * g.heads + e_h) * g.sectors + e_s
        byte_off = start_lba * g.sector_size
        byte_sz = (end_lba - start_lba + 1) * g.sector_size if end_lba >= start_lba else 0
        hint = _MID_HINTS.get(mid & 0x7F, _MID_HINTS.get(mid, "Unknown"))
        boot = "BOOT" if (sid & 0x80) else "----"

        lines.append(
            f"  [{idx:2d}] {boot} mid=0x{mid:02X}({hint}) sid=0x{sid:02X} name={name!r} "
            f"CHS=({s_c},{s_h},{s_s})..({e_c},{e_h},{e_s}) "
            f"IPL=({ipl_c},{ipl_h},{ipl_s}) off=0x{byte_off:X} size={byte_sz // 1024}KB"
        )
        lines.extend("       " + b for b in _analyze_bpb(img, byte_off, f"Part {idx}"))

    if not found_any:
        lines.append("  (no active partition entries)")
    return lines


def analyze_image(path: str | Path, chs: Geometry | None = None, show_all_tracks: bool = False) -> str:
    """Return a human-readable structural analysis report for a PC-98 disk image."""
    p = Path(path)
    with open_image(p, writable=False) as img:
        lines = _analyze_container_header(p, img, show_all_tracks=show_all_tracks)
        bpb_lines = _analyze_bpb(img, 0, "Sector 0")
        if bpb_lines:
            lines.extend(bpb_lines)
        else:
            lines.extend(_analyze_pc98_partitions(img, chs))
    return "\n".join(lines)
