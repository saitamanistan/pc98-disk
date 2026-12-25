# pc98-disk

## Problem

NEC PC-98 disk images (`.hdi`, `.nhd`, `.fdi`, `.d88`, and raw `.img`) commonly use 256- or 1024-byte sectors, mixed-sector tracks, PC-98 partition tables, and N88-DISK-BASIC(86) layouts. Standard Linux tools (`mtools`, `mount -o loop`) often fail or corrupt these images.

## Solution

`pc98-disk` is a zero-dependency Python 3 CLI tool for inspecting, creating, and manipulating PC-98 and IBM PC/AT (DOS/V) HDD/FDD images directly on Linux, macOS, or Windows.

## Features

- Containers: `.img` (raw), `.fdi`, `.hdi`, `.nhd`, `.d88` (including mixed-sector tracks)
- Filesystems: `FAT12`, `FAT16` (8.3 filenames, subdirectories), `N88-DISK-BASIC(86)` FDD (`2d`/`2dd`/`2hd`)
- Partition tables: PC-98 IPL/partition table (`256`/`512` B sectors) and IBM PC/AT (DOS/V) MBR (`512` B sectors)
- On-the-fly boot installer (`sys` / `--boot-from`): installs IPL/MBR/VBR boot code (preserving destination BPB and partition table) and DOS system files from a local image, `.zip`, or HTTP(S) URL

## Usage

```sh
# Analyze container, Sector 0 IPL, track layout, partitions, filesystem, and BPB
./pc98-disk analyze disk.hdi
./pc98-disk analyze disk.hdi --ipl
./pc98-disk analyze disk.d88 --tracks

# Show image and partition/filesystem summary
./pc98-disk info disk.hdi

# List FD/HDD presets and typical capacity limits
./pc98-disk presets

# List / extract / inject / remove files, or create a directory
./pc98-disk ls disk.hdi /
./pc98-disk put disk.hdi XFERHELP.SYS /XFERHELP.SYS
./pc98-disk get disk.hdi /AUTOEXEC.BAT ./AUTOEXEC.BAT
./pc98-disk rm disk.hdi /XFERHELP.SYS
./pc98-disk mkdir disk.hdi /TOOLS

# Create a blank FAT12 floppy image (.img / .fdi / .d88, 256B/512B/1024B sectors)
./pc98-disk mkfd work.fdi --type 2hd
./pc98-disk mkfd work256.fdi --type 2hd256

# Create a blank PC-98 or PC-AT/DOS/V HDD image (.img / .hdi / .nhd)
./pc98-disk mkhd sasi20.hdi --preset sasi20
./pc98-disk mkhd ide500.nhd --preset ide500
./pc98-disk mkhd dosv20.img --preset dosv20
./pc98-disk mkhd small.hdi --size 512K
./pc98-disk mkhd sasi.hdi --size 20M --sector-size 256

# Create a blank N88-DISK-BASIC(86) floppy image (2d / 2dd / 2hd)
./pc98-disk mkfd basic.d88 --type 2hd --fs n88

# Install FreeDOS(98) / DOS boot code and system files on-the-fly (local image, .zip, or URL)
./pc98-disk sys work.hdi --from https://example.com/freedos98.zip
./pc98-disk mkfd boot.fdi --type 2hd --boot-from src_boot.fdi
```

## Supported Formats & Presets

### Containers

| Format | Type | Notes |
| --- | --- | --- |
| `.img` / raw | Raw sector image | FDD or HDD (auto-detects MBR or PC-98 partition table) |
| `.fdi` | Anex86 FDD | 4096-byte header + raw track data |
| `.hdi` | Anex86 HDD | 4096-byte header + raw HDD data |
| `.nhd` | T98-Next HDD | Variable-size header (`T98HDDIMAGE.R0`) + raw HDD data |
| `.d88` | D88 FDD | Track table + per-sector headers; supports mixed sector sizes |

### Filesystems & Partition Tables

- **Filesystems**: `FAT12`, `FAT16` (8.3 filenames, subdirectories), `N88-DISK-BASIC(86)` FDD (`2d` / `2dd` / `2hd`, flat 6.3 filenames)
- **Sector sizes**: `256`, `512`, `1024` bytes per sector
- **Partition tables**: PC-98 IPL/partition table (`256` / `512` B sectors) and IBM PC/AT (DOS/V) MBR (`512` B sectors)

### FD Presets (`mkfd --type`)

| `--type` | Geometry (C / H / S) | Sector Size | Capacity | Filesystems |
| --- | --- | --- | --- | --- |
| `2hd` (default) | 77 / 2 / 8 (`fat12`) / 77 / 2 / 26 (`n88`) | `1024` B / `256` B | ~1.25 MB / ~1.0 MB | `fat12`, `n88` |
| `2hc` | 80 / 2 / 15 | `512` B | ~1.2 MB | `fat12` |
| `144` | 80 / 2 / 18 | `512` B | ~1.44 MB | `fat12` |
| `2d` / `2d256` | 40 / 2 / 16 | `256` B | ~320 KB | `fat12`, `n88` |
| `2dd` / `2dd256` | 80 / 2 / 16 | `256` B | ~640 KB | `fat12`, `n88` |
| `2hd256` | 77 / 2 / 26 | `256` B | ~1.0 MB | `fat12`, `n88` |

### HDD Presets (`mkhd --preset`)

| `--preset` | Geometry (C / H / S / B) | Size | Scheme | Notes |
| --- | --- | --- | --- | --- |
| `sasi10` | 310 / 4 / 33 / 256 | 10.0 MiB | `pc98` | PC-98 SASI 10MB (256B/sec) |
| `sasi20` | 615 / 4 / 33 / 256 | 19.8 MiB | `pc98` | PC-98 SASI 20MB (256B/sec) |
| `sasi40` | 615 / 8 / 33 / 256 | 39.6 MiB | `pc98` | PC-98 SASI 40MB (256B/sec, SASI typical max) |
| `ide40` | 600 / 8 / 17 / 512 | 39.8 MiB | `pc98` | PC-98 IDE 40MB (512B/sec) |
| `ide128` | 990 / 8 / 33 / 512 | 127.6 MiB | `pc98` | PC-98 IDE 128MB (512B/sec) |
| `ide500` | 992 / 16 / 63 / 512 | 488.2 MiB | `pc98` | PC-98 IDE 500MB (under 504MiB wall) |
| `dosv20` | 605 / 4 / 17 / 512 | 20.1 MiB | `mbr` | PC-AT / DOS/V MBR 20MB (512B/sec) |
| `dosv500` | 992 / 16 / 63 / 512 | 488.2 MiB | `mbr` | PC-AT / DOS/V MBR 500MB (512B/sec) |

### Typical Capacity Limits

- **PC-98 SASI (256B)**: ~40 MB (`sasi10` / `sasi20` / `sasi40`)
- **Old MS-DOS 3.x**: 32 MB / 128 MB per partition
- **Old IDE BIOS**: ~504 MiB (1024C × 16H × 63S × 512B)
- **FAT16 partition**: ~2 GB max (PC-9821 IDE BIOS wall: ~4.3 GB)

## Documentation

- [SPEC.md](SPEC.md) — Supported formats, filesystems, and CLI specification
- [BUILD.md](BUILD.md) — Installation and packaging
- [TEST.md](TEST.md) — Running the test suite
