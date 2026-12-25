# pc98-disk Specification

## Supported Image Containers

| Format | Type | Notes |
| --- | --- | --- |
| `.img` / raw | Raw sector image | FDD or HDD (auto-detects PC-98 partition table) |
| `.fdi` | Anex86 FDD | 4096-byte header + raw track data |
| `.hdi` | Anex86 HDD | 4096-byte header + raw HDD data |
| `.nhd` | T98-Next HDD | Variable-size header (`T98HDDIMAGE.R0`) + raw HDD data |
| `.d88` | D88 FDD | Track table + per-sector headers; supports mixed sector sizes (e.g., Track 0 = 16x512B, Tracks 1..153 = 8x1024B) |

## Filesystems & Partitioning

- **Partition table**: PC-98 IPL/partition table (`offset`, `size`, `FAT12`/`FAT16` detection) and IBM PC/AT (DOS/V) MBR partition table (`0x01`, `0x04`, `0x06`, `0x0E`).
- **Sector sizes**: `256`, `512`, `1024` bytes per sector.
- **Filesystems**: `FAT12` and `FAT16` (root directory + subdirectories, 8.3 filenames, read/write/delete/mkdir, FAT1/FAT2 synchronization), plus `N88-DISK-BASIC(86)` FDD (`2d`/`2dd`/`2hd`, 256B sectors, flat 6.3 filenames, read/write/delete/list).

## Supported Floppy Presets (`mkfd`)

| `--type` | Geometry (C / H / S) | Sector Size | Capacity | Filesystems |
| --- | --- | --- | --- | --- |
| `2hd` (default) | 77 / 2 / 8 (FAT12) or 77 / 2 / 26 (N88) | `1024` B (FAT12) / `256` B (N88) | 1.25 MB / 1.0 MB | `fat12`, `n88` |
| `2hc` | 80 / 2 / 15 | `512` B | 1.2 MB | `fat12` |
| `144` | 80 / 2 / 18 | `512` B | 1.44 MB | `fat12` |
| `2d` / `2d256` | 40 / 2 / 16 | `256` B | 320 KB | `fat12`, `n88` |
| `2dd` / `2dd256` | 80 / 2 / 16 | `256` B | 640 KB | `fat12`, `n88` |
| `2hd256` | 77 / 2 / 26 | `256` B | 1.0 MB | `fat12`, `n88` |

## Supported N88-DISK-BASIC(86) FDD Layouts

- `2d`: `40C x 2H x 16S x 256B`, 8 sectors/cluster, `sys_track=37` (Dir R1..12, ID R13, FAT R14..16)
- `2dd`: `80C x 2H x 16S x 256B`, 16 sectors/cluster, `sys_track=74` (also detects `sys_track=80`)
- `2hd`: `77C x 2H x 26S x 256B`, 26 sectors/cluster, `sys_track=70` (Dir R1..22, ID R23, FAT R24..26)

## CLI Subcommands

- `analyze <image> [--tracks] [--ipl] [--part N]` — Detailed structural analysis of container, Sector 0 IPL (entry hint, signature, strings, SHA-256, optional hexdump), tracks, partitions, and BPB.
- `info <image> [--part N]` — Concise summary of image and partitions.
- `ls <image> [path] [--part N]` — List directory entries.
- `get <image> <src> <dst> [--part N]` — Extract a file from the image to host.
- `put <image> <src> [dst] [--part N]` — Copy a host file into the image.
- `rm <image> <path> [--part N]` — Remove a file from the image.
- `mkdir <image> <path> [--part N]` — Create a directory in the image.
- `mkfd <image> [--type 2hd|2hc|144|2d|2dd|2d256|2dd256|2hd256] [--fs fat12|n88] [--container auto|raw|fdi|d88] [--boot-from SRC] [--no-cache]` — Create a formatted blank FAT12 or N88-DISK-BASIC floppy image (256B/512B/1024B sectors).
- `presets` — List FD/HDD format presets (`2hd`, `2d`, `2dd`, `sasi10`/`sasi20`/`sasi40`, `ide40`/`ide128`/`ide500`, `dosv20`/`dosv500`) and typical capacity limits.
- `mkhd <image> [--preset NAME | --size SIZE | --chs C,H,S,B] [--sector-size 256|512] [--container auto|raw|hdi|nhd] [--scheme pc98|mbr] [--fs auto|fat12|fat16] [--name LABEL] [--boot-from SRC] [--no-cache]` — Create a formatted blank PC-98 or IBM PC/AT (DOS/V) HDD image (`--size` accepts `K`/`M`/`G` suffixes, e.g. `512K`, `20M`, `1G`; bare number = MB).
- `sys <image> --from SRC [-p N] [--src-partition M] [--no-cache]` — Install boot code (IPL/VBR preserving target BPB) and DOS system files (`KERNEL.SYS`, `COMMAND.COM`, etc.) on-the-fly from a local image, `.zip`, or HTTP(S) URL.
