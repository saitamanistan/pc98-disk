# Testing pc98-disk

Run the unit test suite using Python's built-in `unittest` runner:

```sh
python3 -m unittest discover -s tests -v
```

The test suite (`tests/test_pc98_disk.py`) covers:

- 256-byte sector `.hdi` partition detection and file injection
- `.img`, `.fdi`, and `.d88` 2HD floppy creation, `put`, `mkdir`, `get`, overwrite, and `rm`
- 256-byte sector FAT12 floppy creation (`2d256`, `2dd256`, `2hd256`) across `.img`, `.fdi`, and `.d88`
- `.hdi` and `.nhd` HDD partition detection and file injection
- `mkhd` HDD formatting for `.hdi`, `.nhd`, and raw `.img` (`512` B and `256` B sectors, `FAT12` / `FAT16`)
- `mkhd --scheme mbr` IBM PC/AT (DOS/V) MBR partition table creation, detection, analysis, and MBR-safe `sys`
- N88-DISK-BASIC(86) FDD formatting, auto-detection, `info`, `analyze`, `put`, `ls`, `get`, and `rm` (`2d`, `2dd`, `2hd`)
- On-the-fly boot installation via `sys` and `mkfd --boot-from` (local image and `.zip`), verifying destination BPB preservation
- Sector 0 IPL inspection (`analyze` / `--ipl` hexdump, empty vs. active IPL, entry hint, signature, strings)
- Mixed-sector `.d88` track layout (Track 0 = 512B sectors, remaining tracks = 1024B sectors)
- Optional Unicorn + `pc98-clean-bios` integration test (`tests/test_unicorn_bios.py`), verifying `.fdi` and `.d88` images created/modified by `pc98-disk` via real PC-98 BIOS `INT 1Bh` sector reads (skipped automatically when `PC98_CLEAN_BIOS` / `unicorn` is unavailable)
