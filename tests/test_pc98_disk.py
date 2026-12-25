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

    def test_mkhd_512_and_256_byte_sectors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "AUTOEXEC.BAT"
            src.write_bytes(b"ECHO HELLO\r\n")

            cases = [
                ("hdd512.hdi", ["--size", "5", "--sector-size", "512"], 512, "FAT16"),
                ("hdd512.nhd", ["--size", "2", "--sector-size", "512", "--fs", "fat12"], 512, "FAT12"),
                ("hdd256.hdi", ["--size", "5", "--sector-size", "256"], 256, "FAT16"),
                ("hdd256.img", ["--size", "2", "--sector-size", "256"], 256, "FAT12"),
            ]
            for name, extra_args, expected_bps, expected_fat in cases:
                img_path = tmp / name
                self.assertEqual(main(["mkhd", str(img_path), *extra_args, "--name", "DOS98"]), 0)
                self.assertEqual(main(["info", str(img_path)]), 0)
                self.assertEqual(main(["analyze", str(img_path)]), 0)
                self.assertEqual(main(["put", str(img_path), str(src), "/AUTOEXEC.BAT"]), 0)
                self.assertEqual(main(["mkdir", str(img_path), "/SYS"]), 0)
                self.assertEqual(main(["put", str(img_path), str(src), "/SYS/COPY.BAT"]), 0)

                out = tmp / f"out_{name}.bat"
                self.assertEqual(main(["get", str(img_path), "/SYS/COPY.BAT", str(out)]), 0)
                self.assertEqual(out.read_bytes(), b"ECHO HELLO\r\n")

                with open_image(img_path) as img:
                    parts = detect_partitions(img)
                    self.assertEqual(len(parts), 1)
                    self.assertEqual(parts[0].name, "DOS98")
                    fs = FatFs(img, parts[0].byte_offset)
                    self.assertEqual(fs.bytes_per_sec, expected_bps)
                    self.assertEqual(fs.fat_type, expected_fat)
                    self.assertEqual(fs.read_file("/AUTOEXEC.BAT"), b"ECHO HELLO\r\n")

                self.assertEqual(main(["rm", str(img_path), "/AUTOEXEC.BAT"]), 0)

    def test_mkfd_256_byte_sectors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "HELLO.BAS"
            src.write_bytes(b"10 PRINT \"HI\"\r\n")

            for fd_type, ext in (("2d256", ".img"), ("2dd256", ".fdi"), ("2hd256", ".d88")):
                img_path = tmp / f"fd_{fd_type}{ext}"
                self.assertEqual(main(["mkfd", str(img_path), "--type", fd_type]), 0)
                self.assertEqual(main(["put", str(img_path), str(src), "/HELLO.BAS"]), 0)
                with open_image(img_path) as img:
                    fs = FatFs(img, 0)
                    self.assertEqual(fs.bytes_per_sec, 256)
                    self.assertEqual(fs.read_file("/HELLO.BAS"), b"10 PRINT \"HI\"\r\n")
                self.assertEqual(main(["rm", str(img_path), "/HELLO.BAS"]), 0)

    def test_n88_basic_fd_formats(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            payload = b"10 PRINT \"N88\"\r\n" + b"20 GOTO 10\r\n" * 40
            src = tmp / "TEST.BAS"
            src.write_bytes(payload)

            for media, ext in (("2d", ".img"), ("2dd", ".fdi"), ("2hd", ".d88")):
                img_path = tmp / f"n88_{media}{ext}"
                self.assertEqual(main(["mkfd", str(img_path), "--type", media, "--fs", "n88"]), 0)
                self.assertEqual(main(["info", str(img_path)]), 0)
                self.assertEqual(main(["analyze", str(img_path)]), 0)
                self.assertEqual(main(["put", str(img_path), str(src), "TEST.BAS"]), 0)
                self.assertEqual(main(["ls", str(img_path)]), 0)

                out = tmp / f"out_n88_{media}.bas"
                self.assertEqual(main(["get", str(img_path), "TEST.BAS", str(out)]), 0)
                # N88-BASIC pads the final sector with zeros
                self.assertTrue(out.read_bytes().startswith(payload))
                self.assertEqual(len(out.read_bytes()) % 256, 0)

                report = analyze_image(img_path)
                self.assertIn(f"N88-BASIC ({media})", report)

                self.assertEqual(main(["rm", str(img_path), "TEST.BAS"]), 0)
                # Confirm file was deleted
                with open_image(img_path) as img:
                    from pc98_disk.n88 import N88Fs, detect_n88_layout

                    layout = detect_n88_layout(img)
                    self.assertIsNotNone(layout)
                    assert layout is not None
                    n88 = N88Fs(img, layout)
                    self.assertEqual(n88.list_dir("/"), [])

    def test_sys_and_boot_from_fd_hdd_and_zip(self) -> None:
        import zipfile

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            kernel = b"FREEDOS98_KERNEL_OK"
            command = b"FREEDOS98_CMD_OK"
            k_file = tmp / "KERNEL.SYS"
            c_file = tmp / "COMMAND.COM"
            k_file.write_bytes(kernel)
            c_file.write_bytes(command)

            # 1) FD -> FD via mkfd --boot-from
            src_fd = tmp / "src_boot.fdi"
            self.assertEqual(main(["mkfd", str(src_fd), "--type", "2hd"]), 0)
            self.assertEqual(main(["put", str(src_fd), str(k_file), "/KERNEL.SYS"]), 0)
            self.assertEqual(main(["put", str(src_fd), str(c_file), "/COMMAND.COM"]), 0)
            with open_image(src_fd, writable=True) as img:
                vbr = bytearray(img.read_at(0, 1024))
                vbr[62:70] = b"BOOTCODE"
                img.write_at(0, bytes(vbr))

            dst_fd = tmp / "dst_boot.d88"
            self.assertEqual(main(["mkfd", str(dst_fd), "--type", "2hd", "--boot-from", str(src_fd)]), 0)
            with open_image(dst_fd) as img:
                vbr = img.read_at(0, 1024)
                self.assertEqual(vbr[3:11], b"PC98DISK")
                self.assertEqual(vbr[62:70], b"BOOTCODE")
                fs = FatFs(img, 0)
                self.assertEqual(fs.read_file("/KERNEL.SYS"), kernel)
                self.assertEqual(fs.read_file("/COMMAND.COM"), command)

            # 2) ZIP -> FD on-the-fly
            boot_zip = tmp / "freedos98.zip"
            with zipfile.ZipFile(boot_zip, "w") as zf:
                zf.write(k_file, arcname="KERNEL.SYS")
                zf.write(c_file, arcname="COMMAND.COM")

            zip_fd = tmp / "zip_boot.fdi"
            self.assertEqual(main(["mkfd", str(zip_fd), "--type", "2hd", "--boot-from", str(boot_zip)]), 0)
            with open_image(zip_fd) as img:
                fs = FatFs(img, 0)
                self.assertEqual(fs.read_file("/KERNEL.SYS"), kernel)
                self.assertEqual(fs.read_file("/COMMAND.COM"), command)

            # 3) HDD -> HDD via sys (copies IPL + VBR boot code + system files, keeps target BPB)
            src_hd = tmp / "src_hd.hdi"
            self.assertEqual(main(["mkhd", str(src_hd), "--size", "2", "--name", "SRC"]), 0)
            self.assertEqual(main(["put", str(src_hd), str(k_file), "/KERNEL.SYS"]), 0)
            with open_image(src_hd, writable=True) as img:
                ipl = bytearray(512)
                ipl[0:8] = b"HD_IPL98"
                img.write_at(0, bytes(ipl))
                p0 = detect_partitions(img)[0]
                vbr = bytearray(img.read_at(p0.byte_offset, 512))
                vbr[62:70] = b"HD_VBR98"
                img.write_at(p0.byte_offset, bytes(vbr))

            dst_hd = tmp / "dst_hd.hdi"
            self.assertEqual(main(["mkhd", str(dst_hd), "--size", "5", "--name", "DST"]), 0)
            self.assertEqual(main(["sys", str(dst_hd), "--from", str(src_hd)]), 0)
            with open_image(dst_hd) as img:
                self.assertEqual(img.read_at(0, 8), b"HD_IPL98")
                p0 = detect_partitions(img)[0]
                vbr = img.read_at(p0.byte_offset, 512)
                self.assertEqual(vbr[62:70], b"HD_VBR98")
                fs = FatFs(img, p0.byte_offset)
                self.assertEqual(fs.fat_type, "FAT16")  # destination BPB preserved
                self.assertEqual(fs.read_file("/KERNEL.SYS"), kernel)

    def test_mbr_dosv_hdd_and_sys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "CONFIG.SYS"
            src.write_bytes(b"DOS=HIGH,UMB\r\n")
            kernel = tmp / "KERNEL.SYS"
            kernel.write_bytes(b"FREEDOS_AT_KERNEL")

            # Create 2MB FAT12 and 5MB FAT16 MBR (PC-AT / DOS/V) raw HDD images
            src_mbr = tmp / "dosv_src.img"
            self.assertEqual(main(["mkhd", str(src_mbr), "--scheme", "mbr", "--size", "2", "--name", "DOSV"]), 0)
            self.assertEqual(main(["put", str(src_mbr), str(kernel), "/KERNEL.SYS"]), 0)
            with open_image(src_mbr, writable=True) as img:
                mbr = bytearray(img.read_at(0, 512))
                mbr[0:8] = b"AT_MBR00"
                img.write_at(0, bytes(mbr))
                p0 = detect_partitions(img)[0]
                self.assertEqual(p0.scheme, "mbr")
                vbr = bytearray(img.read_at(p0.byte_offset, 512))
                vbr[62:70] = b"AT_VBR00"
                img.write_at(p0.byte_offset, bytes(vbr))

            dst_mbr = tmp / "dosv_dst.img"
            self.assertEqual(main(["mkhd", str(dst_mbr), "--scheme", "mbr", "--size", "5", "--name", "DOSV16"]), 0)
            self.assertEqual(main(["put", str(dst_mbr), str(src), "/CONFIG.SYS"]), 0)
            self.assertEqual(main(["sys", str(dst_mbr), "--from", str(src_mbr)]), 0)
            self.assertEqual(main(["info", str(dst_mbr)]), 0)
            report = analyze_image(dst_mbr)
            self.assertIn("MBR Partition Table", report)
            self.assertIn("FAT16", report)

            with open_image(dst_mbr) as img:
                mbr = img.read_at(0, 512)
                self.assertEqual(mbr[0:8], b"AT_MBR00")
                self.assertEqual(mbr[510:512], b"\x55\xAA")
                p0 = detect_partitions(img)[0]
                self.assertEqual(p0.scheme, "mbr")
                self.assertEqual(p0.mid, 0x04)  # FAT16 (<=32MB) preserved from destination MBR
                vbr = img.read_at(p0.byte_offset, 512)
                self.assertEqual(vbr[62:70], b"AT_VBR00")
                fs = FatFs(img, p0.byte_offset)
                self.assertEqual(fs.fat_type, "FAT16")
                self.assertEqual(fs.read_file("/KERNEL.SYS"), b"FREEDOS_AT_KERNEL")
                self.assertEqual(fs.read_file("/CONFIG.SYS"), b"DOS=HIGH,UMB\r\n")

    def test_analyze_ipl(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            hdi = tmp / "ipl_test.hdi"
            self.assertEqual(main(["mkhd", str(hdi), "--size", "2"]), 0)
            empty_report = analyze_image(hdi)
            self.assertIn("Sector 0 IPL: empty", empty_report)

            with open_image(hdi, writable=True) as img:
                ipl = bytearray(512)
                ipl[0] = 0xFA  # CLI
                ipl[16:29] = b"PC98_IPL_TEST"
                ipl[510:512] = b"\x55\xAA"
                img.write_at(0, bytes(ipl))

            report = analyze_image(hdi, show_ipl=True)
            self.assertIn("entry='CLI'", report)
            self.assertIn("sig=0xAA55", report)
            self.assertIn("PC98_IPL_TEST", report)
            self.assertIn("0000: FA 00", report)

    def test_mkhd_size_units(self) -> None:
        from pc98_disk.cli import _parse_size

        self.assertEqual(_parse_size("20"), 20 * 1024 * 1024)
        self.assertEqual(_parse_size("20M"), 20 * 1024 * 1024)
        self.assertEqual(_parse_size("512k"), 512 * 1024)
        self.assertEqual(_parse_size("1G"), 1024 * 1024 * 1024)
        self.assertEqual(_parse_size("1.5M"), int(1.5 * 1024 * 1024))
        self.assertEqual(_parse_size("2048KB"), 2048 * 1024)

        with tempfile.TemporaryDirectory() as td:
            img_path = Path(td) / "small_k.hdi"
            self.assertEqual(main(["mkhd", str(img_path), "--size", "512K"]), 0)
            with open_image(img_path) as img:
                self.assertGreaterEqual(img.size(), 512 * 1024)
                self.assertEqual(len(detect_partitions(img)), 1)

    def test_hdd_presets_and_presets_cmd(self) -> None:
        self.assertEqual(main(["presets"]), 0)
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            sasi = tmp / "sasi10.hdi"
            self.assertEqual(main(["mkhd", str(sasi), "--preset", "sasi10"]), 0)
            with open_image(sasi) as img:
                assert img.geometry is not None
                self.assertEqual(img.geometry.sector_size, 256)
                self.assertEqual(detect_partitions(img)[0].scheme, "pc98")

            dosv = tmp / "dosv20.img"
            self.assertEqual(main(["mkhd", str(dosv), "--preset", "dosv20"]), 0)
            with open_image(dosv) as img:
                self.assertEqual(detect_partitions(img)[0].scheme, "mbr")


if __name__ == "__main__":
    unittest.main()
