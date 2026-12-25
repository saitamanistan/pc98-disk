"""CLI interface for pc98-disk."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .analyze import analyze_image
from .boot import install_boot_system
from .fat import FatFs, format_fat12_fd, format_mbr_hdd, format_pc98_hdd
from .image import (
    Geometry,
    open_image,
    write_d88_from_raw,
    write_fdi_from_raw,
    write_hdi_from_raw,
    write_nhd_from_raw,
)
from .n88 import N88Fs, detect_n88_layout, format_n88_fd
from .partition import detect_partitions


def _parse_chs(spec: str | None) -> Geometry | None:
    if not spec:
        return None
    parts = [int(x) for x in spec.split(",")]
    if len(parts) == 3:
        return Geometry(0, parts[0], parts[1], parts[2])
    if len(parts) == 4:
        return Geometry(parts[0], parts[1], parts[2], parts[3])
    raise ValueError("--chs must be H,S,B or C,H,S,B")


def _open_fs(image_path: str, part_idx: int, chs: str | None, writable: bool = False):
    geom = _parse_chs(chs)
    img = open_image(image_path, writable=writable)
    parts = detect_partitions(img, geom)
    if not parts:
        n88_layout = detect_n88_layout(img)
        if n88_layout is not None and part_idx == 0:
            return img, N88Fs(img, n88_layout)
        img.close()
        raise RuntimeError("No valid FAT or N88-BASIC filesystem found in image")
    target = next((p for p in parts if p.index == part_idx), None)
    if target is None:
        if part_idx == 0:
            target = parts[0]
        else:
            img.close()
            raise RuntimeError(f"Partition {part_idx} not found")
    return img, FatFs(img, target.byte_offset)


def cmd_analyze(args: argparse.Namespace) -> int:
    geom = _parse_chs(args.chs)
    print(analyze_image(args.image, chs=geom, show_all_tracks=args.tracks, show_ipl=args.ipl))
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    geom = _parse_chs(args.chs)
    with open_image(args.image, writable=False) as img:
        print(f"Format: {img.format_name}")
        print(f"Data size: {img.size()} bytes")
        if img.geometry:
            g = img.geometry
            print(f"Geometry: C={g.cylinders} H={g.heads} S={g.sectors} B={g.sector_size}")
        parts = detect_partitions(img, geom)
        if not parts:
            n88_layout = detect_n88_layout(img)
            if n88_layout is not None:
                n88 = N88Fs(img, n88_layout)
                print(
                    f"Filesystem: N88-BASIC ({n88_layout.name}) "
                    f"sys_track={n88_layout.sys_track} sec_size={n88.bytes_per_sec} "
                    f"clus_size={n88.cluster_bytes} free={n88.free_bytes()} bytes"
                )
                return 0
            print("Partitions: none (no valid FAT BPB or N88-BASIC layout found)")
            return 0
        for p in parts:
            fs = FatFs(img, p.byte_offset)
            print(
                f"Partition {p.index}: name={p.name!r} offset=0x{p.byte_offset:X} "
                f"type={fs.fat_type} sec_size={fs.bytes_per_sec} "
                f"clus_size={fs.cluster_bytes} free={fs.free_bytes()} bytes"
            )
    return 0


def cmd_ls(args: argparse.Namespace) -> int:
    img, fs = _open_fs(args.image, args.partition, args.chs, writable=False)
    with img:
        for e in fs.list_dir(args.path):
            kind = "<DIR>" if e.is_dir else f"{e.size:10d}"
            print(f"{e.name:<12s} {kind}  {e.formatted_mtime()}")
    return 0


def cmd_get(args: argparse.Namespace) -> int:
    img, fs = _open_fs(args.image, args.partition, args.chs, writable=False)
    with img:
        data = fs.read_file(args.dos_path)
    out = Path(args.host_path) if args.host_path else Path(args.dos_path.replace("\\", "/").split("/")[-1])
    out.write_bytes(data)
    print(f"Extracted {args.dos_path} -> {out} ({len(data)} bytes)")
    return 0


def cmd_put(args: argparse.Namespace) -> int:
    src = Path(args.host_path)
    data = src.read_bytes()
    dos_path = args.dos_path or src.name.upper()

    img, fs = _open_fs(args.image, args.partition, args.chs, writable=True)
    with img:
        if dos_path.endswith("/") or dos_path.endswith("\\"):
            dos_path = dos_path.rstrip("/\\") + "/" + src.name.upper()
        fs.write_file(dos_path, data)
    print(f"Injected {src} -> {dos_path} ({len(data)} bytes)")
    return 0


def cmd_rm(args: argparse.Namespace) -> int:
    img, fs = _open_fs(args.image, args.partition, args.chs, writable=True)
    with img:
        fs.remove_file(args.dos_path)
    print(f"Removed {args.dos_path}")
    return 0


def cmd_mkdir(args: argparse.Namespace) -> int:
    img, fs = _open_fs(args.image, args.partition, args.chs, writable=True)
    with img:
        fs.make_dir(args.dos_path)
    print(f"Created directory {args.dos_path}")
    return 0


def cmd_mkfd(args: argparse.Namespace) -> int:
    out = Path(args.output)
    container = args.container
    if container == "auto":
        ext = out.suffix.lower()
        container = "fdi" if ext == ".fdi" else ("d88" if ext == ".d88" else "raw")

    if args.fs == "n88":
        alias = {"2d256": "2d", "2dd256": "2dd", "2hd256": "2hd"}.get(args.type, args.type)
        if alias not in ("2d", "2dd", "2hd"):
            raise ValueError(f"--type {args.type!r} is not supported for --fs n88 (use 2d, 2dd, or 2hd)")
        raw, layout = format_n88_fd(alias)
        geom = layout.geometry
        fdd_type, media_type = layout.fdd_type, layout.media_type
    elif args.type == "2hd":
        geom = Geometry(77, 2, 8, 1024)
        raw = format_fat12_fd(geom, media_desc=0xFE, sec_per_clus=1, root_entries=192, fat_secs=2)
        fdd_type, media_type = 0x90, 0x20
    elif args.type == "2hc":
        geom = Geometry(80, 2, 15, 512)
        raw = format_fat12_fd(geom, media_desc=0xF9, sec_per_clus=1, root_entries=224, fat_secs=7)
        fdd_type, media_type = 0x10, 0x20
    elif args.type in ("2d", "2d256"):
        geom = Geometry(40, 2, 16, 256)
        raw = format_fat12_fd(geom, media_desc=0xFD, sec_per_clus=2, root_entries=112, fat_secs=4)
        fdd_type, media_type = 0x70, 0x00
    elif args.type in ("2dd", "2dd256"):
        geom = Geometry(80, 2, 16, 256)
        raw = format_fat12_fd(geom, media_desc=0xF9, sec_per_clus=2, root_entries=112, fat_secs=7)
        fdd_type, media_type = 0x70, 0x10
    elif args.type == "2hd256":
        geom = Geometry(77, 2, 26, 256)
        raw = format_fat12_fd(geom, media_desc=0xFE, sec_per_clus=4, root_entries=192, fat_secs=6)
        fdd_type, media_type = 0x90, 0x20
    else:
        geom = Geometry(80, 2, 18, 512)
        raw = format_fat12_fd(geom, media_desc=0xF0, sec_per_clus=1, root_entries=224, fat_secs=9)
        fdd_type, media_type = 0x30, 0x20

    if container == "fdi":
        write_fdi_from_raw(out, raw, geom, fdd_type=fdd_type)
    elif container == "d88":
        write_d88_from_raw(out, raw, geom, media_type=media_type)
    else:
        out.write_bytes(raw)

    print(f"Created {container} {args.type} ({args.fs}) FD image: {out} ({out.stat().st_size} bytes)")
    if args.boot_from:
        if args.fs == "n88":
            raise ValueError("--boot-from is only supported for FAT12 FD images")
        items = install_boot_system(out, args.boot_from, cache=not args.no_cache)
        print(f"Installed boot components from {args.boot_from}: {', '.join(items)}")
    return 0


def _parse_size(spec: str) -> int:
    """Parse a human-readable size (e.g. '20', '20M', '512K', '1G', '1.5G') into bytes.

    A bare number without a unit is treated as MiB for backward compatibility.
    """
    s = spec.strip().upper()
    if not s:
        raise ValueError("--size must not be empty")
    units = (
        ("KIB", 1024),
        ("MIB", 1024 * 1024),
        ("GIB", 1024 * 1024 * 1024),
        ("KB", 1024),
        ("MB", 1024 * 1024),
        ("GB", 1024 * 1024 * 1024),
        ("K", 1024),
        ("M", 1024 * 1024),
        ("G", 1024 * 1024 * 1024),
        ("B", 1),
    )
    mult = 1024 * 1024
    num_str = s
    for suffix, factor in units:
        if s.endswith(suffix):
            num_str = s[: -len(suffix)].strip()
            mult = factor
            break
    try:
        value = float(num_str)
    except ValueError as exc:
        raise ValueError(f"Invalid --size value: {spec!r} (examples: 512K, 20M, 1G)") from exc
    total = int(round(value * mult))
    if total <= 0:
        raise ValueError("--size must be positive")
    return total


def _pick_hdd_geometry(target_bytes: int, sector_size: int) -> Geometry:
    if target_bytes <= 0:
        raise ValueError("--size must be positive")
    size_mb = target_bytes / (1024 * 1024)
    if sector_size == 256:
        heads, secs = (4, 33) if size_mb <= 40 else (8, 33)
    elif sector_size == 512:
        if size_mb <= 40:
            heads, secs = 4, 17
        elif size_mb <= 128:
            heads, secs = 8, 17
        elif size_mb <= 512:
            heads, secs = 8, 33
        else:
            heads, secs = 16, 63
    else:
        raise ValueError(f"Unsupported HDD sector size: {sector_size} (expected 256 or 512)")

    cyl_bytes = heads * secs * sector_size
    cyls = max(2, (target_bytes + cyl_bytes - 1) // cyl_bytes)
    if cyls > 65536:
        raise ValueError(
            f"Requested size {target_bytes} bytes exceeds PC-98 CHS limit for H={heads}, S={secs}, B={sector_size}"
        )
    return Geometry(cyls, heads, secs, sector_size)


HDD_PRESETS: dict[str, tuple[Geometry, str, str, str]] = {
    # name: (geometry, scheme, fs_default, description)
    "sasi10": (Geometry(310, 4, 33, 256), "pc98", "auto", "PC-98 SASI 10MB (256B/sec)"),
    "sasi20": (Geometry(615, 4, 33, 256), "pc98", "auto", "PC-98 SASI 20MB (256B/sec)"),
    "sasi40": (Geometry(615, 8, 33, 256), "pc98", "auto", "PC-98 SASI 40MB (256B/sec, SASI typical max)"),
    "ide40": (Geometry(600, 8, 17, 512), "pc98", "auto", "PC-98 IDE 40MB (512B/sec)"),
    "ide128": (Geometry(990, 8, 33, 512), "pc98", "auto", "PC-98 IDE 128MB (512B/sec)"),
    "ide500": (Geometry(992, 16, 63, 512), "pc98", "auto", "PC-98 IDE 500MB (512B/sec, under 504MiB wall)"),
    "dosv20": (Geometry(605, 4, 17, 512), "mbr", "auto", "PC-AT / DOS/V MBR 20MB (512B/sec)"),
    "dosv500": (Geometry(992, 16, 63, 512), "mbr", "auto", "PC-AT / DOS/V MBR 500MB (512B/sec)"),
}

FD_PRESETS_HELP = """\
FD presets (--type):
  2hd      77C x 2H x  8S x 1024B  (~1.25MB)  fat12 (PC-98 standard)
           77C x 2H x 26S x  256B  (~1.0MB)   n88   (N88-DISK-BASIC)
  2hc      80C x 2H x 15S x  512B  (~1.2MB)   fat12
  144      80C x 2H x 18S x  512B  (~1.44MB)  fat12 (IBM PC / DOS/V)
  2d       40C x 2H x 16S x  256B  (~320KB)   fat12 / n88
  2dd      80C x 2H x 16S x  256B  (~640KB)   fat12 / n88
  2d256    40C x 2H x 16S x  256B  (~320KB)   fat12 / n88 (alias)
  2dd256   80C x 2H x 16S x  256B  (~640KB)   fat12 / n88 (alias)
  2hd256   77C x 2H x 26S x  256B  (~1.0MB)   fat12 / n88
"""

HDD_LIMITS_HELP = """\
Typical capacity limits:
  PC-98 SASI (256B): ~40MB (sasi10 / sasi20 / sasi40)
  Old MS-DOS 3.x:    32MB / 128MB per partition
  Old IDE BIOS:      ~504MiB (1024C x 16H x 63S x 512B)
  FAT16 partition:   ~2GB max (PC-9821 IDE BIOS wall: ~4.3GB)
"""


def cmd_presets(_args: argparse.Namespace) -> int:
    print(FD_PRESETS_HELP.rstrip())
    print()
    print("HDD presets (mkhd --preset):")
    for name, (g, scheme, _fs, desc) in HDD_PRESETS.items():
        mb = (g.cylinders * g.heads * g.sectors * g.sector_size) / (1024 * 1024)
        print(
            f"  {name:<8s} {g.cylinders:4d}C x {g.heads:2d}H x {g.sectors:2d}S x {g.sector_size:3d}B  "
            f"({mb:5.1f}MiB)  [{scheme:<4s}]  {desc}"
        )
    print()
    print(HDD_LIMITS_HELP.rstrip())
    return 0


def cmd_mkhd(args: argparse.Namespace) -> int:
    out = Path(args.output)
    container = args.container
    if container == "auto":
        ext = out.suffix.lower()
        container = "hdi" if ext == ".hdi" else ("nhd" if ext == ".nhd" else "raw")

    scheme = args.scheme
    fs_type = args.fs
    if args.preset:
        geom, preset_scheme, preset_fs, _desc = HDD_PRESETS[args.preset]
        if scheme is None:
            scheme = preset_scheme
        if fs_type == "auto":
            fs_type = preset_fs
    else:
        if scheme is None:
            scheme = "pc98"
        if args.chs:
            geom = _parse_chs(args.chs)
            if geom is None or geom.cylinders <= 0:
                raise ValueError("--chs for mkhd must be C,H,S,B")
        else:
            geom = _pick_hdd_geometry(_parse_size(args.size), args.sector_size)

    if scheme == "mbr":
        raw = format_mbr_hdd(geom, label=args.name, fs_type=fs_type)
    else:
        raw = format_pc98_hdd(geom, label=args.name, fs_type=fs_type)

    if container == "hdi":
        write_hdi_from_raw(out, raw, geom)
    elif container == "nhd":
        write_nhd_from_raw(out, raw, geom, comment=args.name)
    else:
        out.write_bytes(raw)

    print(
        f"Created {container} {scheme.upper()} HDD image: {out} "
        f"(C={geom.cylinders} H={geom.heads} S={geom.sectors} B={geom.sector_size}, "
        f"{out.stat().st_size} bytes)"
    )
    if args.boot_from:
        items = install_boot_system(out, args.boot_from, cache=not args.no_cache)
        print(f"Installed boot components from {args.boot_from}: {', '.join(items)}")
    return 0


def cmd_sys(args: argparse.Namespace) -> int:
    target = Path(args.image)
    items = install_boot_system(
        target,
        args.boot_from,
        dst_part_idx=args.partition,
        src_part_idx=args.src_partition,
        cache=not args.no_cache,
    )
    print(f"Installed boot components into {target}: {', '.join(items)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pc98-disk", description="PC-98 disk image tool (.img/.fdi/.hdi/.nhd/.d88)")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser, with_part: bool = True) -> None:
        p.add_argument("image", help="Path to disk image")
        if with_part:
            p.add_argument("-p", "--partition", type=int, default=0, help="Partition index (default: 0)")
        p.add_argument("--chs", help="Override geometry as H,S,B or C,H,S,B")

    p_analyze = sub.add_parser("analyze", help="Detailed structural analysis of HDD/FDD image")
    add_common(p_analyze, with_part=False)
    p_analyze.add_argument("--tracks", action="store_true", help="Show every track in D88 images")
    p_analyze.add_argument("--ipl", action="store_true", help="Hexdump Sector 0 IPL bytes")
    p_analyze.set_defaults(func=cmd_analyze)

    p_info = sub.add_parser("info", help="Show image and partition info")
    add_common(p_info, with_part=False)
    p_info.set_defaults(func=cmd_info)

    p_ls = sub.add_parser("ls", help="List directory")
    add_common(p_ls)
    p_ls.add_argument("path", nargs="?", default="/", help="DOS directory path")
    p_ls.set_defaults(func=cmd_ls)

    p_get = sub.add_parser("get", help="Extract a file from image")
    add_common(p_get)
    p_get.add_argument("dos_path", help="DOS file path")
    p_get.add_argument("host_path", nargs="?", help="Destination host path")
    p_get.set_defaults(func=cmd_get)

    p_put = sub.add_parser("put", help="Copy a host file into image")
    add_common(p_put)
    p_put.add_argument("host_path", help="Source host file")
    p_put.add_argument("dos_path", nargs="?", help="Destination DOS path")
    p_put.set_defaults(func=cmd_put)

    p_rm = sub.add_parser("rm", help="Remove a file from image")
    add_common(p_rm)
    p_rm.add_argument("dos_path", help="DOS file path")
    p_rm.set_defaults(func=cmd_rm)

    p_mkdir = sub.add_parser("mkdir", help="Create a directory in image")
    add_common(p_mkdir)
    p_mkdir.add_argument("dos_path", help="DOS directory path")
    p_mkdir.set_defaults(func=cmd_mkdir)

    p_mkfd = sub.add_parser(
        "mkfd",
        help="Create a formatted blank FD image",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=FD_PRESETS_HELP,
    )
    p_mkfd.add_argument("output", help="Output image path")
    p_mkfd.add_argument(
        "--type",
        choices=("2hd", "2hc", "144", "2d", "2dd", "2d256", "2dd256", "2hd256"),
        default="2hd",
        help="FD preset (default: 2hd; see presets below)",
    )
    p_mkfd.add_argument("--fs", choices=("fat12", "n88"), default="fat12", help="Filesystem: fat12 (default) or n88 (N88-DISK-BASIC)")
    p_mkfd.add_argument("--container", choices=("auto", "raw", "fdi", "d88"), default="auto")
    p_mkfd.add_argument("--boot-from", help="On-the-fly boot source (local image, .zip, or HTTP/HTTPS URL)")
    p_mkfd.add_argument("--no-cache", action="store_true", help="Do not cache downloaded boot sources")
    p_mkfd.set_defaults(func=cmd_mkfd)

    p_mkhd = sub.add_parser(
        "mkhd",
        help="Create a formatted blank PC-98 or PC-AT/DOS/V HDD image",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "HDD presets (--preset):\n"
            + "\n".join(f"  {k:<8s} {v[3]}" for k, v in HDD_PRESETS.items())
            + "\n\n"
            + HDD_LIMITS_HELP
        ),
    )
    p_mkhd.add_argument("output", help="Output image path")
    p_mkhd.add_argument("--preset", choices=tuple(HDD_PRESETS.keys()), help="Use a named HDD geometry preset (e.g. sasi20, ide128, ide500, dosv20)")
    p_mkhd.add_argument("--size", default="20M", help="Target HDD size (e.g. 512K, 20M, 1G; bare number = MB, default: 20M)")
    p_mkhd.add_argument("--sector-size", type=int, choices=(256, 512), default=512, help="Sector size in bytes (default: 512)")
    p_mkhd.add_argument("--chs", help="Explicit geometry as C,H,S,B (B must be 256 or 512)")
    p_mkhd.add_argument("--container", choices=("auto", "raw", "hdi", "nhd"), default="auto")
    p_mkhd.add_argument("--fs", choices=("auto", "fat12", "fat16"), default="auto", help="Filesystem type (default: auto)")
    p_mkhd.add_argument("--name", default="MS-DOS", help="Partition name / volume label (default: MS-DOS)")
    p_mkhd.add_argument("--scheme", choices=("pc98", "mbr"), default=None, help="Partition scheme: pc98 (default) or mbr (PC-AT/DOS/V)")
    p_mkhd.add_argument("--boot-from", help="On-the-fly boot source (local image, .zip, or HTTP/HTTPS URL)")
    p_mkhd.add_argument("--no-cache", action="store_true", help="Do not cache downloaded boot sources")
    p_mkhd.set_defaults(func=cmd_mkhd)

    p_presets = sub.add_parser("presets", help="List FD/HDD format presets and typical capacity limits")
    p_presets.set_defaults(func=cmd_presets)

    p_sys = sub.add_parser("sys", help="Install boot code and DOS system files on-the-fly")
    p_sys.add_argument("image", help="Target disk image")
    p_sys.add_argument("--from", dest="boot_from", required=True, help="Local image, .zip, or HTTP/HTTPS URL")
    p_sys.add_argument("-p", "--partition", type=int, default=0, help="Target partition index (default: 0)")
    p_sys.add_argument("--src-partition", type=int, default=0, help="Source partition index (default: 0)")
    p_sys.add_argument("--no-cache", action="store_true", help="Do not cache downloaded boot sources")
    p_sys.set_defaults(func=cmd_sys)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
