"""CLI interface for pc98-disk."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .analyze import analyze_image
from .fat import FatFs, format_fat12_fd
from .image import Geometry, open_image, write_d88_from_raw, write_fdi_from_raw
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
        img.close()
        raise RuntimeError("No valid FAT partition or BPB found in image")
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
    print(analyze_image(args.image, chs=geom, show_all_tracks=args.tracks))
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
            print("Partitions: none (no valid FAT BPB found)")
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

    if args.type == "2hd":
        geom = Geometry(77, 2, 8, 1024)
        raw = format_fat12_fd(geom, media_desc=0xFE, sec_per_clus=1, root_entries=192, fat_secs=2)
        fdd_type, media_type = 0x90, 0x20
    elif args.type == "2hc":
        geom = Geometry(80, 2, 15, 512)
        raw = format_fat12_fd(geom, media_desc=0xF9, sec_per_clus=1, root_entries=224, fat_secs=7)
        fdd_type, media_type = 0x10, 0x20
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

    print(f"Created {container} {args.type} FD image: {out} ({out.stat().st_size} bytes)")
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

    p_mkfd = sub.add_parser("mkfd", help="Create a formatted blank FD image")
    p_mkfd.add_argument("output", help="Output image path")
    p_mkfd.add_argument("--type", choices=("2hd", "2hc", "144"), default="2hd", help="2hd (1.25MB PC-98), 2hc (1.2MB), or 144 (1.44MB)")
    p_mkfd.add_argument("--container", choices=("auto", "raw", "fdi", "d88"), default="auto")
    p_mkfd.set_defaults(func=cmd_mkfd)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
