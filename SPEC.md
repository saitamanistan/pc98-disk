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

- **Partition table**: PC-98 IPL/partition table (`offset`, `size`, `FAT12`/`FAT16` detection).
- **Sector sizes**: `256`, `512`, `1024` bytes per sector.
- **Filesystems**: `FAT12` and `FAT16` (root directory + subdirectories, 8.3 filenames, read/write/delete/mkdir, FAT1/FAT2 synchronization).

## CLI Subcommands

- `analyze <image> [--tracks] [--part N]` — Detailed structural analysis of container, tracks, partitions, and BPB.
- `info <image> [--part N]` — Concise summary of image and partitions.
- `ls <image> [path] [--part N]` — List directory entries.
- `get <image> <src> <dst> [--part N]` — Extract a file from the image to host.
- `put <image> <src> [dst] [--part N]` — Copy a host file into the image.
- `rm <image> <path> [--part N]` — Remove a file from the image.
- `mkdir <image> <path> [--part N]` — Create a directory in the image.
- `mkfd <image> [--type 2hd]` — Create a formatted blank 2HD (1.25MB) floppy image.
