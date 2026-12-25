"""On-the-fly boot sector / IPL and DOS system file installer (local path, zip, or URL)."""

from __future__ import annotations

import hashlib
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from .fat import FatFs
from .image import open_image
from .partition import detect_partitions

DEFAULT_SYSTEM_FILES = (
    "KERNEL.SYS",
    "COMMAND.COM",
    "IO.SYS",
    "MSDOS.SYS",
    "FDCONFIG.SYS",
    "CONFIG.SYS",
    "AUTOEXEC.BAT",
)

_IMAGE_EXTS = (".fdi", ".d88", ".img", ".hdi", ".nhd")


def _default_cache_dir() -> Path:
    return Path.home() / ".cache" / "pc98-disk"


def fetch_boot_source(source: str, cache: bool = True) -> tuple[Path, bool]:
    """Resolve a local path or HTTP(S) URL to a local file path.

    Returns (local_path, is_temp_file).
    """
    if source.startswith("http://") or source.startswith("https://"):
        if cache:
            cache_dir = _default_cache_dir()
            cache_dir.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]
            suffix = Path(source.split("?", 1)[0]).suffix or ".bin"
            cached = cache_dir / f"boot_{digest}{suffix}"
            if cached.is_file():
                return cached, False
            urllib.request.urlretrieve(source, cached)
            return cached, False

        suffix = Path(source.split("?", 1)[0]).suffix or ".bin"
        fd_tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
        tmp_path = Path(fd_tmp.name)
        fd_tmp.close()
        urllib.request.urlretrieve(source, tmp_path)
        return tmp_path, True

    p = Path(source)
    if not p.is_file():
        raise FileNotFoundError(f"Boot source not found: {source}")
    return p, False


def _copy_vbr_boot_code(src_fs: FatFs, dst_fs: FatFs) -> None:
    """Copy VBR jump + boot code while preserving destination BPB."""
    src_len = min(src_fs.bytes_per_sec, dst_fs.bytes_per_sec)
    src_vbr = src_fs.img.read_at(src_fs.base, src_len)
    dst_vbr = bytearray(dst_fs.img.read_at(dst_fs.base, dst_fs.bytes_per_sec))

    # Preserve destination BPB (bytes 0x03..0x3D)
    dst_vbr[0:3] = src_vbr[0:3]
    code_start = 62  # 0x3E
    if len(src_vbr) > code_start and len(dst_vbr) > code_start:
        code_end = min(len(src_vbr), len(dst_vbr))
        dst_vbr[code_start:code_end] = src_vbr[code_start:code_end]
    if dst_fs.bytes_per_sec >= 512:
        dst_vbr[510:512] = b"\x55\xAA"
    dst_fs.img.write_at(dst_fs.base, bytes(dst_vbr))


def _install_from_image(
    dst_path: Path,
    src_path: Path,
    dst_part_idx: int = 0,
    src_part_idx: int = 0,
) -> list[str]:
    installed: list[str] = []
    with open_image(src_path, writable=False) as src_img, open_image(dst_path, writable=True) as dst_img:
        src_parts = detect_partitions(src_img)
        dst_parts = detect_partitions(dst_img)
        if not src_parts:
            raise RuntimeError(f"No valid FAT partition or BPB found in boot source: {src_path}")
        if not dst_parts:
            raise RuntimeError(f"No valid FAT partition or BPB found in target image: {dst_path}")

        src_part = next((p for p in src_parts if p.index == src_part_idx), src_parts[0])
        dst_part = next((p for p in dst_parts if p.index == dst_part_idx), dst_parts[0])

        src_fs = FatFs(src_img, src_part.byte_offset)
        dst_fs = FatFs(dst_img, dst_part.byte_offset)

        # Copy HDD IPL/MBR bootstrap code when both source and destination are partitioned
        if src_part.byte_offset > 0 and dst_part.byte_offset > 0:
            if src_part.scheme == "mbr" or dst_part.scheme == "mbr":
                # Preserve destination MBR partition table (bytes 446..512)
                dst_mbr = bytearray(dst_img.read_at(0, 512))
                dst_mbr[0:446] = src_img.read_at(0, 446)
                dst_mbr[510:512] = b"\x55\xAA"
                dst_img.write_at(0, bytes(dst_mbr))
                installed.append("MBR")
            else:
                ipl_len = min(src_img.size(), dst_img.size(), 512)
                dst_img.write_at(0, src_img.read_at(0, ipl_len))
                installed.append("IPL")

        _copy_vbr_boot_code(src_fs, dst_fs)
        installed.append("VBR")

        src_entries = {e.name.upper(): e for e in src_fs.list_dir("/") if not e.is_dir}
        for name in DEFAULT_SYSTEM_FILES:
            if name in src_entries:
                data = src_fs.read_file("/" + name)
                dst_fs.write_file("/" + name, data)
                installed.append(name)

    return installed


def _install_from_zip(
    dst_path: Path,
    zip_path: Path,
    dst_part_idx: int = 0,
    src_part_idx: int = 0,
) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="pc98disk-boot-") as td:
        tmp = Path(td)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(tmp)

        # Prefer a bootable disk image inside the zip if present
        images = [p for p in tmp.rglob("*") if p.is_file() and p.suffix.lower() in _IMAGE_EXTS]
        if images:
            return _install_from_image(dst_path, sorted(images)[0], dst_part_idx=dst_part_idx, src_part_idx=src_part_idx)

        # Otherwise inject any DOS system files found inside the zip
        installed: list[str] = []
        with open_image(dst_path, writable=True) as dst_img:
            dst_parts = detect_partitions(dst_img)
            if not dst_parts:
                raise RuntimeError(f"No valid FAT partition or BPB found in target image: {dst_path}")
            dst_part = next((p for p in dst_parts if p.index == dst_part_idx), dst_parts[0])
            dst_fs = FatFs(dst_img, dst_part.byte_offset)

            found = {p.name.upper(): p for p in tmp.rglob("*") if p.is_file()}
            for name in DEFAULT_SYSTEM_FILES:
                if name in found:
                    dst_fs.write_file("/" + name, found[name].read_bytes())
                    installed.append(name)

        if not installed:
            raise RuntimeError(f"No boot image or DOS system files found inside zip: {zip_path}")
        return installed


def install_boot_system(
    dst_path: Path,
    source: str,
    dst_part_idx: int = 0,
    src_part_idx: int = 0,
    cache: bool = True,
) -> list[str]:
    """Install boot code and system files on-the-fly from a local image, zip, or URL."""
    local_path, is_temp = fetch_boot_source(source, cache=cache)
    try:
        if local_path.suffix.lower() == ".zip":
            return _install_from_zip(dst_path, local_path, dst_part_idx=dst_part_idx, src_part_idx=src_part_idx)
        return _install_from_image(dst_path, local_path, dst_part_idx=dst_part_idx, src_part_idx=src_part_idx)
    finally:
        if is_temp and local_path.exists():
            local_path.unlink(missing_ok=True)
