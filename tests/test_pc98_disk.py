import struct
import tempfile
import unittest
from pathlib import Path

from pc98_disk.analyze import analyze_image
from pc98_disk.cli import main
from pc98_disk.fat import FatFs, format_fat12_fd
from pc98_disk.image import Geometry, open_image
from pc98_disk.partition import detect_partitions


def _make_pc98_hdd_raw(cyls: int = 20, heads: int = 4, secs: int = 17, sec_size: int = 512) -> bytes:
    total_secs = cyls * heads * secs
    disk = bytearray(total_secs * sec_size)

    # Partition 0 starts at cylinder 1 (LBA = heads * secs)
    part_start_lba = heads * secs
    part_secs = total_secs - part_start_lba

    # PC-98 partition table at sector 1 (offset = sec_size)
    entry = bytearray(32)
    entry[0] = 0x20  # mid: MS-DOS
    entry[1] = 0x81  # sid: active
    struct.pack_into("<BBH", entry, 8, 0, 0, 1)  # start CHS: C=1, H=0, S=0
    struct.pack_into("<BBH", entry, 12, secs - 1, heads - 1, cyls - 1)
    entry[16:22] = b"MS-DOS"
    disk[sec_size : sec_size + 32] = entry

    # Format partition 0 as FAT12/FAT16
    part_off = part_start_lba * sec_size
    bpb = bytearray(sec_size)
    bpb[0:3] = b"\xEB\x3C\x90"
    bpb[3:11] = b"PC98HDD "
    struct.pack_into(
        "<HBHBHHBHHH",
        bpb,
        11,
        sec_size,
        1,
        1,
        2,
        256,
        part_secs,
        0xF8,
        6,
        secs,
        heads,
    )
    bpb[510:512] = b"\x55\xAA"
    disk[part_off : part_off + sec_size] = bpb

    fat1 = part_off + sec_size
    fat2 = fat1 + 6 * sec_size
    disk[fat1 : fat1 + 3] = b"\xF8\xFF\xFF"
    disk[fat2 : fat2 + 3] = b"\xF8\xFF\xFF"
    return bytes(disk)


class TestPc98Disk(unittest.TestCase):
    def test_fd_formats_put_get_mkdir_rm(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            payload = b"MZ" + bytes(range(256)) * 10
            host_in = tmp / "XFERTSR.EXE"
            host_in.write_bytes(payload)

            for name in ("disk.img", "disk.fdi", "disk.d88"):
                img_path = tmp / name
                self.assertEqual(main(["mkfd", str(img_path), "--type", "2hd"]), 0)
                self.assertEqual(main(["put", str(img_path), str(host_in), "/XFERTSR.EXE"]), 0)
                self.assertEqual(main(["mkdir", str(img_path), "/TOOLS"]), 0)
                self.assertEqual(main(["put", str(img_path), str(host_in), "/TOOLS/COPY.EXE"]), 0)

                host_out = tmp / f"out_{name}.bin"
                self.assertEqual(main(["get", str(img_path), "/TOOLS/COPY.EXE", str(host_out)]), 0)
                self.assertEqual(host_out.read_bytes(), payload)

                # Overwrite with smaller file and then remove
                small_in = tmp / "SMALL.TXT"
                small_in.write_bytes(b"hello")
                self.assertEqual(main(["put", str(img_path), str(small_in), "/XFERTSR.EXE"]), 0)
                with open_image(img_path) as img:
                    fs = FatFs(img, 0)
                    self.assertEqual(fs.read_file("/XFERTSR.EXE"), b"hello")

                self.assertEqual(main(["rm", str(img_path), "/XFERTSR.EXE"]), 0)
                with open_image(img_path) as img:
                    fs = FatFs(img, 0)
                    names = [e.name for e in fs.list_dir("/")]
                    self.assertNotIn("XFERTSR.EXE", names)
                    self.assertIn("TOOLS", names)

    def test_hdi_and_nhd_partition_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            raw_hdd = _make_pc98_hdd_raw()

            # Create .hdi
            hdi_path = tmp / "test.hdi"
            hdi_hdr = bytearray(4096)
            struct.pack_into("<8I", hdi_hdr, 0, 0, 0, 4096, len(raw_hdd), 512, 17, 4, 20)
            hdi_path.write_bytes(bytes(hdi_hdr) + raw_hdd)

            # Create .nhd
            nhd_path = tmp / "test.nhd"
            nhd_hdr = bytearray(512)
            nhd_hdr[0:15] = b"T98HDDIMAGE.R0\x00"
            struct.pack_into("<IIHHH", nhd_hdr, 0x110, 512, 20, 4, 17, 512)
            nhd_path.write_bytes(bytes(nhd_hdr) + raw_hdd)

            src = tmp / "AUTOEXEC.BAT"
            src.write_bytes(b"XFERTSR.EXE\r\n")

            for p in (hdi_path, nhd_path):
                self.assertEqual(main(["info", str(p)]), 0)
                self.assertEqual(main(["put", str(p), str(src), "/AUTOEXEC.BAT"]), 0)
                with open_image(p) as img:
                    parts = detect_partitions(img)
                    self.assertEqual(len(parts), 1)
                    fs = FatFs(img, parts[0].byte_offset)
                    self.assertEqual(fs.read_file("/AUTOEXEC.BAT"), b"XFERTSR.EXE\r\n")

    def test_256_byte_sector_hdi(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            raw_hdd = _make_pc98_hdd_raw(cyls=40, heads=4, secs=33, sec_size=256)
            hdi_path = tmp / "sasi256.hdi"
            hdi_hdr = bytearray(4096)
            struct.pack_into("<8I", hdi_hdr, 0, 0, 0, 4096, len(raw_hdd), 256, 33, 4, 40)
            hdi_path.write_bytes(bytes(hdi_hdr) + raw_hdd)

            src = tmp / "CONFIG.SYS"
            src.write_bytes(b"FILES=20\r\n")
            self.assertEqual(main(["put", str(hdi_path), str(src), "/CONFIG.SYS"]), 0)
            with open_image(hdi_path) as img:
                parts = detect_partitions(img)
                self.assertEqual(len(parts), 1)
                fs = FatFs(img, parts[0].byte_offset)
                self.assertEqual(fs.bytes_per_sec, 256)
                self.assertEqual(fs.read_file("/CONFIG.SYS"), b"FILES=20\r\n")

    def test_mixed_sector_d88(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            geom = Geometry(77, 2, 8, 1024)
            raw = format_fat12_fd(geom, media_desc=0xFE, sec_per_clus=1, root_entries=192, fat_secs=2)

            # Build D88 where Track 0 Head 0 is stored as 16 x 512B sectors (mixed!),
            # and all subsequent tracks are 8 x 1024B sectors.
            d88_path = tmp / "mixed.d88"
            hdr = bytearray(0x2B0)
            hdr[0:5] = b"MIXED"
            hdr[0x1B] = 0x20
            tracks_data = bytearray()
            track_offsets = [0] * 164
            offset = 0x2B0
            raw_pos = 0

            for cyl in range(geom.cylinders):
                for head in range(geom.heads):
                    trk_idx = cyl * geom.heads + head
                    track_offsets[trk_idx] = offset
                    if cyl == 0 and head == 0:
                        spt, sec_sz, n_code = 16, 512, 2
                    else:
                        spt, sec_sz, n_code = 8, 1024, 3
                    for sec in range(1, spt + 1):
                        sec_hdr = struct.pack(
                            "<BBBBHBBB5sH",
                            cyl, head, sec, n_code, spt, 0, 0, 0, b"\x00" * 5, sec_sz,
                        )
                        tracks_data.extend(sec_hdr)
                        tracks_data.extend(raw[raw_pos : raw_pos + sec_sz])
                        raw_pos += sec_sz
                        offset += 16 + sec_sz

            struct.pack_into("<I", hdr, 0x1C, offset)
            struct.pack_into("<164I", hdr, 0x20, *track_offsets)
            d88_path.write_bytes(bytes(hdr) + bytes(tracks_data))

            src = tmp / "XFERTSR.EXE"
            src.write_bytes(b"TESTMIXED" * 200)
            self.assertEqual(main(["put", str(d88_path), str(src), "/XFERTSR.EXE"]), 0)
            self.assertEqual(main(["analyze", str(d88_path)]), 0)
            report = analyze_image(d88_path)
            self.assertIn("16x512B", report)
            self.assertIn("8x1024B", report)
            with open_image(d88_path) as img:
                fs = FatFs(img, 0)
                self.assertEqual(fs.read_file("/XFERTSR.EXE"), b"TESTMIXED" * 200)


if __name__ == "__main__":
    unittest.main()
