# Building & Installing pc98-disk

## Prerequisites

- Python 3.10 or newer (standard library only; no runtime dependencies)

## Run Directly

```sh
./pc98-disk --help
```

## Install via pip

```sh
pip install -e .
pc98-disk --help
```

## Build Wheel & Source Distribution

```sh
pip install build
python3 -m build
```

Artifacts are written to `dist/`.
