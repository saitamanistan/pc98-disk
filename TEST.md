# Testing pc98-disk

Run the unit test suite using Python's built-in `unittest` runner:

```sh
python3 -m unittest discover -s tests -v
```

The test suite (`tests/test_pc98_disk.py`) covers:

- 256-byte sector `.hdi` partition detection and file injection
- `.img`, `.fdi`, and `.d88` 2HD floppy creation, `put`, `mkdir`, `get`, overwrite, and `rm`
- `.hdi` and `.nhd` HDD partition detection and file injection
- Mixed-sector `.d88` track layout (Track 0 = 512B sectors, remaining tracks = 1024B sectors)
