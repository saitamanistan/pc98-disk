#!/usr/bin/env python3
"""Optional Unicorn + pc98-clean-bios integration test for pc98-disk (.fdi/.d88)."""

import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest

from pc98_disk.cli import main as cli_main

ROOT = Path(__file__).resolve().parent.parent


def _read_sector_int1b(bh, m, cyl, head, sec, size_code=3, buf_seg=0x2000):
    from unicorn.x86_const import (  # type: ignore
        UC_X86_REG_AH,
        UC_X86_REG_AX,
        UC_X86_REG_BP,
        UC_X86_REG_BX,
        UC_X86_REG_CX,
        UC_X86_REG_DX,
        UC_X86_REG_EFLAGS,
        UC_X86_REG_ES,
        UC_X86_REG_SP,
        UC_X86_REG_SS,
    )

    uc = m.uc
    sec_bytes = 128 << size_code
    uc.mem_write(buf_seg * 16, b"\x00" * sec_bytes)
    uc.mem_write(0x30000, b"\xcd\x1b\xf4")  # int 1bh; hlt
    uc.reg_write(UC_X86_REG_AX, 0x0690)
    uc.reg_write(UC_X86_REG_BX, sec_bytes)
    uc.reg_write(UC_X86_REG_CX, (size_code << 8) | (cyl & 0xFF))
    uc.reg_write(UC_X86_REG_DX, ((head & 0xFF) << 8) | (sec & 0xFF))
    uc.reg_write(UC_X86_REG_ES, buf_seg)
    uc.reg_write(UC_X86_REG_BP, 0)
    uc.reg_write(UC_X86_REG_SS, 0x4000)
    uc.reg_write(UC_X86_REG_SP, 0x1000)
    m.run(0x3000, 0x0000, budget=50000)
    cf = uc.reg_read(UC_X86_REG_EFLAGS) & 1
    ah = uc.reg_read(UC_X86_REG_AH)
    return cf, ah, bytes(uc.mem_read(buf_seg * 16, sec_bytes))


class TestUnicornBiosDisk(unittest.TestCase):
    def test_fdi_and_d88_readable_via_clean_bios_int1b(self):
        clean_bios = Path(
            os.environ.get("PC98_CLEAN_BIOS", str(ROOT.parent / "pc98-clean-bios"))
        )
        harness_dir = clean_bios / "unicorn-harness" / "bios"
        if not harness_dir.is_dir():
            self.skipTest(f"pc98-clean-bios harness not found at {harness_dir}")

        sys.path.insert(0, str(harness_dir))
        try:
            import bios_harness as bh  # type: ignore
        except ImportError as exc:
            self.skipTest(f"unicorn/bios_harness unavailable: {exc}")

        banks = bh.load_banks()
        err = bh.need_banks(banks)
        if err:
            self.skipTest(err)

        with tempfile.TemporaryDirectory(prefix="pc98disk-uc-") as tmpdir:
            tmp = Path(tmpdir)
            payload = b"UNICORN_PC98_DISK_OK"
            src = tmp / "HELLO.TXT"
            src.write_bytes(payload)

            for ext, loader in [("fdi", bh.load_fdi), ("d88", bh.load_d88)]:
                img = tmp / f"test.{ext}"
                self.assertEqual(cli_main(["mkfd", str(img), "--type", "2hd"]), 0)
                self.assertEqual(cli_main(["put", str(img), str(src), "/HELLO.TXT"]), 0)

                media = loader(str(img))
                m = bh.Machine(banks, media=media)
                bh.run_post(m)

                # Sector 1 (C=0, H=0, R=1): BPB
                cf, ah, sec0 = _read_sector_int1b(bh, m, 0, 0, 1)
                self.assertEqual((cf, ah), (0, 0))
                self.assertEqual(sec0[3:11], b"PC98DISK")

                # Root dir starts at LBA 5 (rsvd=1 + 2*fat_secs=4 -> C=0, H=0, R=6)
                cf, ah, root0 = _read_sector_int1b(bh, m, 0, 0, 6)
                self.assertEqual((cf, ah), (0, 0))
                self.assertEqual(root0[0:11], b"HELLO   TXT")

                # First data cluster (cluster 2) at LBA 11 -> C=0, H=1, R=4 (8 sectors/track)
                cf, ah, data0 = _read_sector_int1b(bh, m, 0, 1, 4)
                self.assertEqual((cf, ah), (0, 0))
                self.assertEqual(data0[: len(payload)], payload)


if __name__ == "__main__":
    unittest.main()
