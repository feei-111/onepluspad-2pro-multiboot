#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Multiboot planner, WinPE handoff and installer media checks. No physical disk accesses."""
from dataclasses import replace
import hashlib
import io
import json
import lzma
import runpy
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_install as host
import layout
import main
import woa


def planned(key='android-macos-windows', nominal=512, **sizes):
    sectors = layout.DISK_PRESETS[nominal]
    table = layout.stock(replace(host.stock_table(), sectors=sectors, last=sectors-6))
    result = layout.plan(table, key, 0, **sizes)
    result.parts = [p if p.guid else replace(p, guid=str(uuid.uuid4())) for p in result.parts]
    return result


class Layouts(unittest.TestCase):
    def test_all_layouts_on_both_capacities(self):
        self.assertEqual(8, len(layout.ALL_SYSTEMS))
        for size in (256, 512):
            for key, systems in layout.ALL_SYSTEMS.items():
                with self.subTest(size=size, layout=key):
                    t = planned(key, size)
                    kind = layout.validate(t)
                    sizes = layout.shares(t, key)
                    self.assertEqual(set(systems), set(sizes))
                    self.assertTrue(all(sizes[s] >= layout.LEAST_GIB[s] for s in systems))
                    if 'windows' in systems:
                        self.assertEqual(key, woa.windows_kind(kind, 'android' in systems))
                        self.assertEqual(t.parts[-1].last, t.last)
                        self.assertEqual(layout.WINRE_FLAGS, t.part('winre').flags)
                    menu = main.menu_config.generate_unixnu_toml(systems, title='Pad')
                    menu = main.menu_config.set_installer(menu, 'EFI/erhai-installer/1.0.1-12345678')
                    self.assertEqual(main.menu_config.parse_unixnu_toml(menu)['systems'], systems)
                    self.assertIn('id = "installer"', menu)
                    self.assertEqual('windows' in systems, 'action = "windows"' in menu)
                    if key == 'windows':
                        self.assertGreater(main.menu_config.parse_unixnu_toml(menu)['timeout'], 0)

    def test_t200(self):
        t = planned()
        self.assertEqual([(p.name, p.first, p.last) for p in t.parts[14:]], [
            ('userdata', 3617586, 56046385), ('macos_esp', 56047616, 56440831),
            ('macos_nvram', 56440832, 56442879), ('win_msr', 56442880, 56446975),
            ('windows', 56446976, 90001407), ('winre', 90001408, 90394623),
            ('macos', 90394624, 124196858)])
        self.assertEqual(128 << 30, t.part('windows').size)
        self.assertEqual(200 << 30, t.part('userdata').size)
        self.assertEqual(96 << 30, planned(windows_gib=96).part('windows').size)
        self.assertEqual(2 << 30, planned('android-linux-windows', linux_gib=62).part('linux_data').size)

    def test_ticket(self):
        t = planned()
        raw = woa.ticket(t)
        self.assertEqual(168, len(raw))
        self.assertEqual(b'ERHWIN1\0', raw[:8])
        self.assertEqual(raw[8:24], uuid.UUID(t.guid).bytes_le)
        for i, name in enumerate(('macos_esp', 'windows', 'winre')):
            p = t.part(name)
            self.assertEqual(struct.unpack_from('<16s16sQQ', raw, 24+48*i),
                             (uuid.UUID(p.guid).bytes_le, uuid.UUID(p.kind).bytes_le, p.first*4096, p.size))

    def test_reject_wrong_geometry(self):
        for name, edit in [('windows', dict(kind=layout.APFS)), ('winre', dict(flags='0'*16)),
                           ('windows', dict(first=56446977)), ('macos_esp', dict(last=56440830))]:
            t = planned()
            p = t.part(name)
            t.parts[p.number-1] = replace(p, **edit)
            with self.assertRaises(ValueError):
                woa.ticket(t)
        for gib in (True, 64, 500):
            with self.assertRaises(ValueError):
                planned(windows_gib=gib)

    def test_ntfs(self):
        p = planned().part('windows')
        sector = bytearray(4096)
        sector[3:11] = b'NTFS    '
        sector[510:512] = b'\x55\xaa'
        struct.pack_into('<HB', sector, 11, 4096, 1)
        struct.pack_into('<I', sector, 28, p.first)
        struct.pack_into('<Q', sector, 40, p.size//4096-1)
        woa.check_ntfs(sector, p)
        for pos in (3, 11, 13, 28, 40, 510):
            invalid = sector.copy()
            invalid[pos] ^= 1
            with self.assertRaises(ValueError):
                woa.check_ntfs(invalid, p)


class Release(unittest.TestCase):
    def test_fork_version_and_update_urls(self):
        pack = runpy.run_path(str(woa.HOOK.parent / 'woa/package.py'))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            release = root / 'opt/erhai/release.json'
            own = root / 'etc/erhai-installer.json'
            src = root / 'opt/erhai/src/VERSION'
            for path in (release, own, src):
                path.parent.mkdir(parents=True, exist_ok=True)
            upstream = pack['UPSTREAM_VERSION']
            release.write_text(json.dumps(dict(version=upstream, macos='test')))
            own.write_text(json.dumps(dict(version=upstream, kernel_sha256='test')))
            src.write_text('wrong')
            with self.assertRaisesRegex(ValueError, 'upstream installer version'):
                pack['configure_release'](root, '9.8.7')
            src.write_text(upstream)
            pack['configure_release'](root, '9.8.7')
            base = 'https://github.com/feei-111/onepluspad-2pro-multiboot/releases/download/v9.8.7'
            self.assertEqual(src.read_text().strip(), '9.8.7')
            self.assertEqual(json.loads(release.read_text()), dict(version='9.8.7', macos='test', assets=base))
            self.assertEqual(json.loads(own.read_text()), dict(version='9.8.7', kernel_sha256='test',
                             url=base + '/installer.img', channel=woa.CHANNEL))


class ErhaiFirmware(unittest.TestCase):
    @staticmethod
    def fixture():
        # Synthetic Erhai DSDT with the GPU0 declaration inside a GUID-defined LZMA section.
        dsdt = bytearray(0xa1c)
        header = b'DSDT\x1c\x0a\x00\x00\x02\xd5ONEPLSERHAI   '
        aml = b'GPU0\x08_HID\rHMRG0830\x00\x08ZPRD\x00\x14\x0f_STA\x00\xa4\x77ZPRD\x0a\x0f\x00'
        dsdt[:len(header)] = header
        dsdt[36:36 + len(aml)] = aml
        dsdt[-1] = -sum(dsdt) % 256
        raw = b'prefix' + dsdt + b'suffix'
        compressed = bytearray(lzma.compress(raw, format=lzma.FORMAT_ALONE, preset=7))
        struct.pack_into('<Q', compressed, 5, len(raw))
        hdr = bytearray(48)
        hdr[17:20] = b'\xaa\x0b\x00'
        hdr[20:23] = (len(compressed) + 48).to_bytes(3, 'little')
        hdr[24:27] = (len(compressed) + 24).to_bytes(3, 'little')
        hdr[27:44] = bytes.fromhex('0298584eee143959429d6edc7bd79403cf')
        return bytes(0xf080) + hdr + compressed + b'\xff' * 4096, raw

    def test_gpu_enumeration(self):
        firmware, original = self.fixture()
        patched = runpy.run_path(str(woa.HOOK))['woa_gpu_present'](firmware)
        self.assertEqual(len(patched), len(firmware))
        file = patched[0xf080:]
        end = int.from_bytes(file[20:23], 'little')
        self.assertEqual(end, 24 + int.from_bytes(file[24:27], 'little'))
        self.assertEqual((sum(file[:23]) - file[17]) % 256, 0)
        self.assertEqual(set(file[end:]), {255})
        data = lzma.decompress(file[48:end], format=lzma.FORMAT_ALONE)
        self.assertEqual(sum(data[6:-6]) % 256, 0)
        expected = original.replace(b'\x08ZPRD\x00', b'\x08ZPRD\x01').replace(b'\xd5ONEPLS', b'\xd4ONEPLS')
        self.assertEqual(data, expected)

    def test_no_overwrite_after_firmware_file(self):
        firmware, _ = self.fixture()
        with self.assertRaisesRegex(ValueError, 'firmware volume'):
            runpy.run_path(str(woa.HOOK))['woa_gpu_present'](firmware[:-1] + b'\x00')


class Inputs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.key = 'android-macos-windows'
        self.data = b'example'
        spec = dict(size=len(self.data), chunks=[hashlib.sha256(self.data).hexdigest()])
        manifest = dict(channel=woa.CHANNEL, edition='ARM64-Pro-3', wim_sha256='a'*64, base='http://localhost:18213',
                        media={k: spec for k in [*woa.PE_REQUIRED, woa.WINDOWS_IMAGE]})
        (self.root / 'release.json').write_text(json.dumps(manifest))
        self.media = woa.Media(self.key, self.root)

    def test_missing_pe(self):
        self.media.pe.remove('pe/sources/boot.wim')
        with self.assertRaisesRegex(ValueError, 'Incomplete deployment'):
            self.media.check(planned())

    def test_missing_media_before_writes(self):
        self.media.opener.open = mock.Mock(side_effect=OSError('unavailable'))
        with self.assertRaisesRegex(OSError, 'unavailable'):
            self.media.check(planned())

    def test_changed_content_does_not_reach_writer(self):
        self.media.opener.open = mock.Mock(return_value=io.BytesIO(b'changed'))
        dst = io.BytesIO()
        with self.assertRaisesRegex(ValueError, 'mismatch'):
            self.media.transfer(woa.WINDOWS_IMAGE, dst, mock.Mock())
        self.assertEqual(dst.getvalue(), b'')

    def test_unexpected_esp_path(self):
        self.media.pe.append('pe/efi/boot/../../DARWIN/BOOT.BIN')
        self.media.files[self.media.pe[-1]] = self.media.files[woa.WINDOWS_IMAGE]
        with self.assertRaisesRegex(ValueError, 'Unowned ESP'):
            self.media.check(planned())

    def test_reinstall_protects_microsoft(self):
        esp = self.root / 'esp'
        tree = self.root / 'new'
        for base, rel in ((esp, 'EFI/Microsoft/Boot/BCD'), (esp, 'EFI/Microsoft/Boot/bootmgfw.efi'),
                          (tree, 'EFI/DARWIN/BOOT.BIN')):
            path = base / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.data)
        woa.protect_reinstall(esp, tree)
        (tree / 'EFI/BOOT').mkdir()
        (tree / 'EFI/BOOT/BOOTAA64.EFI').write_bytes(self.data)
        with self.assertRaisesRegex(ValueError, 'Unexpected shared'):
            woa.protect_reinstall(esp, tree)

    def test_no_vanilla_update(self):
        line = self.root / 'cmdline'
        line.write_text('rdinit=/init')
        with self.assertRaisesRegex(ValueError, 'Windows support'):
            woa.check_environment(self.root, '1.0.1')
        line.write_text('erhai.multiboot=' + woa.CHANNEL + ' erhai.release=1.0.1')
        woa.check_environment(self.root, '1.0.1')
        with self.assertRaisesRegex(ValueError, 'Windows support'):
            woa.check_environment(self.root, '1.0.2')


if __name__ == '__main__':
    unittest.main()
