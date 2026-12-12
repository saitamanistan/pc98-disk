# pc98-disk

## Problem

NEC PC-98 disk images (`.hdi`, `.nhd`, `.fdi`, `.d88`, and raw `.img`) commonly use 256- or 1024-byte sectors, mixed-sector tracks, and PC-98 partition tables. Standard Linux tools (`mtools`, `mount -o loop`) often fail or corrupt these images.

## Solution

`pc98-disk` is a zero-dependency Python 3 CLI tool for inspecting and manipulating PC-98 HDD/FDD images directly on Linux, macOS, or Windows.

## Usage

```sh
# Analyze container, track layout, partitions, and BPB
./pc98-disk analyze disk.hdi
./pc98-disk analyze disk.d88 --tracks

# Show image and partition summary
./pc98-disk info disk.hdi

# List files
./pc98-disk ls disk.hdi /

# Put / get / remove files, or create a directory
./pc98-disk put disk.hdi XFERHELP.SYS /XFERHELP.SYS
./pc98-disk get disk.hdi /AUTOEXEC.BAT ./AUTOEXEC.BAT
./pc98-disk rm disk.hdi /XFERHELP.SYS
./pc98-disk mkdir disk.hdi /TOOLS

# Create a blank 2HD (1.25MB) floppy image (.img / .fdi / .d88)
./pc98-disk mkfd work.fdi --type 2hd
```

## Documentation

- [SPEC.md](SPEC.md) — Supported formats, filesystems, and CLI specification
- [BUILD.md](BUILD.md) — Installation and packaging
- [TEST.md](TEST.md) — Running the test suite
