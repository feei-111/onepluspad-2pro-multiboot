#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""ARM64 ISO transport, GPT transaction boundaries and Windows boot handoff."""
from contextlib import nullcontext
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
import urllib.error
import zipfile

from test_woa import planned
import windows_deploy as deploy
import windows_source as source
import woa


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Online(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ms = object.__new__(source.Microsoft)
        self.ms.url = 'https://' + source.CDN + '/dbazure/' + source.FILENAME + '?temporary'

    def test_link_is_dynamic_but_cannot_redirect_the_install_to_a_mirror_or_a_new_iso(self):
        def response(url, checksum):
            return io.BytesIO(f"""<metalink xmlns="urn:ietf:params:xml:ns:metalink"><file name="{source.FILENAME}">
                <hash type="sha-256">{checksum}</hash><size>{source.ISO['iso_size']}</size>
                <url>{url}</url></file></metalink>""".encode())
        with mock.patch.object(source.urllib.request, 'urlopen') as ask:
            ask.return_value = response(self.ms.url, source.ISO['sha256'])
            self.assertEqual(source.resolve(), self.ms.url)
            for url, sha in [(self.ms.url.replace(source.CDN, 'example.com'), source.ISO['sha256']),
                             (self.ms.url, '0'*64)]:
                ask.return_value = response(url, sha)
                with self.assertRaises(ValueError):
                    source.resolve()

    def test_expiration_and_range_mismatch(self):
        def response(start):
            r = io.BytesIO(b'xyz')
            r.status = 206
            r.geturl = lambda: self.ms.url
            r.headers = {'Content-Range': f'bytes {start}-5/{source.ISO["iso_size"]}'}
            return r
        denied = urllib.error.HTTPError(self.ms.url, 403, 'expired', {}, None)
        with mock.patch.object(source, 'resolve', return_value=self.ms.url+'1') as renew, \
                mock.patch.object(source.urllib.request, 'urlopen', side_effect=[denied, response(3), response(0)]):
            self.assertEqual(self.ms.block(3, 3, digest(b'xyz')), b'xyz')
            renew.assert_called_once()
            with self.assertRaisesRegex(ValueError, 'range'):
                self.ms.block(3, 3, digest(b'xyz'))

    def test_resume_at_first_bad_piece_even_after_the_url_changes(self):
        data = b'abcdefghijklmn'
        spec = dict(offset=100, size=len(data), sha256=digest(data),
                    pieces=[digest(data[n:n+4]) for n in range(0, len(data), 4)])
        calls = []

        def fetch(start, size):
            calls.append(start)
            return data[start-100:start-100+size]

        dest = self.root / deploy.WIM_FILE
        self.ms.read = fetch
        with mock.patch.object(source, 'PIECE', 4), mock.patch.dict(source.ISO, wim=spec):
            with self.assertRaises(InterruptedError):
                self.ms.download('wim', dest, lambda done, total: done < 8)
            self.assertEqual(dest.read_bytes(), data[:8])
            calls.clear()
            self.ms.url += '-new'
            self.ms.download('wim', dest, lambda *_: None)
            self.assertEqual(calls, [108, 112])
            dest.write_bytes(data[:4]+b'BAD!'+data[8:])
            calls.clear()
            self.ms.download('wim', dest, lambda *_: None)
            self.assertEqual(calls, [104, 108, 112])
            self.assertEqual(dest.read_bytes(), data)
            self.ms.read = lambda start, size: b'!'*size
            dest.write_bytes(data[:6])
            with self.assertRaisesRegex(ValueError, 'Incorrect Windows'):
                self.ms.download('wim', dest, lambda *_: None)
            self.assertEqual(dest.read_bytes(), data[:4])

    def test_check_media_does_not_require_direct_github_before_mirror_selection(self):
        media = deploy.Online('android-macos-windows', 'reinstall-windows')
        with mock.patch.object(source, 'Microsoft') as microsoft, \
                mock.patch.object(source.urllib.request, 'urlopen', side_effect=AssertionError('early GitHub request')):
            media.check_source()
        microsoft.return_value.member.assert_called_once_with('loader')

    def test_offline_catalog_keeps_the_pinned_driver_channel_and_never_trusts_a_broken_response(self):
        with mock.patch.object(source.urllib.request, 'urlopen', side_effect=TimeoutError):
            packages = source.driver_catalog()
            self.assertEqual(packages['drivers-standard']['sha'], source.STANDARD_SHA)
            self.assertEqual(packages['drivers-touch']['tag'], 'v1.4.1')
            self.assertEqual(packages['drivers-touch']['version'], '209')
            self.assertEqual(packages['drivers-gpu']['version'], '225')
            self.assertEqual(packages, source.driver_catalog('v1.4.1'))
            with self.assertRaises(TimeoutError):
                source.driver_catalog('v1.4.0')
        with mock.patch.object(source.urllib.request, 'urlopen', return_value=io.BytesIO(b'not a release')):
            with self.assertRaises(ValueError):
                source.driver_catalog()

    def test_windows_driver_uses_the_selected_zip_route_and_checks_each_source(self):
        import tablet
        app = object.__new__(tablet.TabletInstaller)
        app.events = mock.Mock()
        app.routes = None
        app.relays = ('https://relay.example/',)
        app.first_relay = app.relays[0]
        app.assembly_module = None
        module = app.assembly()
        url = source.driver_url(source.PINNED_TAG, source.STANDARD)
        good = b'driver contents'
        package = dict(url=url, sha=digest(good))
        attempts = []

        def transfer(link, destination, progress, check, tries, timeout):
            attempts.append(link)
            destination = Path(destination)
            part = destination.with_suffix('.part')
            part.write_bytes(good if link == url else b'bad')
            check(part)
            part.replace(destination)
            return destination

        routes = mock.Mock(return_value=[app.first_relay])
        app.assembly_module = dict(module, routes=routes)
        with mock.patch.dict(module['download'].__globals__, _download=transfer):
            dest = source.fetch_zip(self.root, package, app)
            self.assertEqual(dest.read_bytes(), good)
            routes.assert_called_once_with(url, app.relays, app.first_relay)
            self.assertEqual(attempts, [app.first_relay + url, url])
            self.assertIsNone(app.routes)  # No cross-repository reuse for macOS.
            app.relays = ()
            attempts.clear()
            source.fetch_zip(self.root, package, app)
            self.assertEqual(attempts, [url])
            routes.assert_called_once()
            with self.assertRaisesRegex(ValueError, 'checksum'):
                source.fetch_zip(self.root, dict(package, sha='0'*64), app)

    def test_driver_versions_and_filter(self):
        name = 'T200-Drivers-ARM64-GPU215-Touch209.zip'
        path = self.root / name
        with zipfile.ZipFile(path, 'w') as z:
            for file, version in [('03_erhai_touch/erhai_touch.inf', '209'), ('11_qcom_gpu/qcom_gpu.inf', '215')]:
                z.writestr('T200-Drivers/Drivers/' + file, 'DriverVer=12/26/2026,26.12.26.' + version + '\r\n')
        item = dict(name=name, state='uploaded', digest='sha256:'+woa.sha(path),
                    browser_download_url=source.driver_url('v1.2.0', name))
        release = dict(tag_name='v1.2.0', draft=False, prerelease=False, assets=[item, dict(name='Other.zip')])
        with mock.patch.object(source.urllib.request, 'urlopen', return_value=io.BytesIO(json.dumps(release).encode())):
            options = source.driver_catalog()
        self.assertEqual(set(options), {'drivers-gpu', 'drivers-touch'})
        bad = dict(release, assets=[dict(item, digest=None)])
        with mock.patch.object(source.urllib.request, 'urlopen', return_value=io.BytesIO(json.dumps(bad).encode())):
            with self.assertRaisesRegex(ValueError, 'Unverified'):
                source.driver_catalog()
        with mock.patch.object(source.urllib.request, 'urlopen', return_value=io.BytesIO(json.dumps(release).encode())) as fetch:
            self.assertEqual(source.driver_catalog('v1.2.0'), options)
            self.assertTrue(fetch.call_args.args[0].endswith('/releases/tags/v1.2.0'))
        with self.assertRaisesRegex(ValueError, 'release tag'):
            source.driver_catalog('../latest')
        folder = self.root / 'Drivers'
        selected = source.extract_drivers(path, folder, 'drivers-touch', options['drivers-touch']['version'])
        self.assertEqual(selected, [('erhai_touch.inf', '26.12.26.209')])
        self.assertFalse((folder / '11_qcom_gpu').exists())
        with self.assertRaisesRegex(ValueError, 'version'):
            source.extract_drivers(path, self.root / 'bad', 'drivers-gpu', '225')

    def test_t200_defaults_are_required_only_for_new_windows_systems(self):
        archive = self.root / 'drivers.zip'
        tools = ('T200Pad.exe', 'T200Power.exe', 'LocalPublisher.exe')

        def bundle(gpu='225', touch='209', include=tools):
            with zipfile.ZipFile(archive, 'w') as z:
                base = 'Erhai-WoA-Drivers-Standard/'
                for name, ver in [('11_qcom_gpu/qcom_gpu', gpu), ('03_erhai_touch/erhai_touch', touch)] + [
                        (f'other{i}', '101') for i in range(19)]:
                    z.writestr(base + 'Drivers/' + name + '.inf', 'DriverVer=12/26/2026,26.12.26.' + ver)
                for name in include:
                    z.writestr(base + 'T200Pad/' + name, b'MZ' + name.encode())

        for mode in ('install', 'reinstall-windows'):
            media = deploy.Online('android-windows', mode)
            self.assertEqual(media.package['url'], source.driver_url('v1.4.1', 'Erhai-WoA-Drivers-Standard-225-209.zip'))
            self.assertEqual(media.package['sha'], source.STANDARD_SHA)
            bundle()
            folder = self.root / mode
            versions = source.extract_drivers(archive, folder / 'Drivers', mode)
            self.assertEqual(len(versions), 21)
            for name in tools:
                self.assertEqual((folder / name).read_bytes(), b'MZ' + name.encode())
            for i, bad in enumerate((dict(gpu='211'), dict(touch='207'), dict(include=tools[:2]))):
                bundle(**bad)
                with self.assertRaisesRegex(ValueError, 'T200'):
                    source.extract_drivers(archive, folder / str(i) / 'Drivers', mode)
        bundle(gpu='211', touch='207', include=())
        folder = self.root / 'service'
        versions = source.extract_drivers(archive, folder / 'Drivers', 'drivers-standard')
        self.assertEqual(len(versions), 21)
        self.assertEqual(list(folder.iterdir()), [folder / 'Drivers'])

    def test_winre_only_changes_power_on_install_and_reinstall(self):
        binder = self.root / 'binder'
        binder.touch()
        for mode in ('install', *source.MAINTENANCE):
            folder = self.root / mode
            folder.mkdir()
            if mode in ('install', 'reinstall-windows'):
                for name in source.INSTALL_TOOLS:
                    (folder / name).touch()

            def output(command):
                if command[1] == 'info':
                    return b'Windows Recovery Environment (arm64)'
                return (folder / Path(command[-2]).name).read_bytes()

            with mock.patch.object(subprocess, 'run'), mock.patch.object(subprocess, 'check_output', output):
                deploy.build_wim(folder, folder / 'boot.wim', mode, [('example.inf', '1')], binder)
            batch = (folder / 'startnet.cmd').read_text()
            task = batch.split('set "task=')[1].split('"')[0]
            expected = {'install': 'install', 'reinstall-windows': 'install', 'repair-windows': 'repair'}
            self.assertEqual(task, expected.get(mode, 'drivers'))
            self.assertLess(batch.index('if "%task%"=="repair" goto repair'), batch.index('goto drivers'))
            start = batch.index('if "%task%"=="drivers" goto complete')
            end = batch.index('\n:repair')
            install = batch[start:end]
            self.assertIn(r'reg load HKLM\ErhaiSystem W:\Windows\System32\config\SYSTEM', install)
            self.assertIn('call :disable_hibernation', install)
            self.assertIn('set "rc=%errorlevel%"\nreg unload HKLM\\ErhaiSystem || goto fail\n'
                          'if not "%rc%"=="0" goto fail', install)

    @unittest.skipUnless(shutil.which('wine'), 'needs Wine to run the WinRE batch subroutine')
    def test_hibernate_uses_default_control_set_and_refuses_a_missing_target(self):
        batch = (deploy.ROOT / 'finish.cmd').read_text()
        routine = batch[batch.index('\n:disable_hibernation'):].split('\n\n')[0]
        commands = r"""@echo off
reg add HKLM\ErhaiSystem\Select /v Current /t REG_DWORD /d 1 /f || exit /b 1
reg add HKLM\ErhaiSystem\Select /v Default /t REG_DWORD /d 2 /f || exit /b 1
set "old=HKLM\ErhaiSystem\ControlSet001\Control\Power"
set "new=HKLM\ErhaiSystem\ControlSet002\Control\Power"
reg add "%old%" /v HibernateEnabled /t REG_DWORD /d 1 /f || exit /b 1
call :disable_hibernation
if not errorlevel 1 exit /b 2
reg add "%new%" /f || exit /b 1
call :disable_hibernation || exit /b 3
call :disable_hibernation || exit /b 4
reg query "%new%" /v HibernateEnabled | find "0x0" || exit /b 5
reg query "%old%" /v HibernateEnabled | find "0x1" || exit /b 6
exit /b 0
"""
        (self.root / 'check.cmd').write_bytes((commands + routine + '\n').replace('\n', '\r\n').encode())
        env = dict(os.environ, WINEPREFIX=str(self.root / 'wine'), WINEDEBUG='-all', WINEDLLOVERRIDES='mscoree,mshtml=')
        result = subprocess.run(['wine', 'cmd', '/d', '/c', 'check.cmd'], cwd=self.root, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_maintenance_never_runs_the_clean_install_transaction(self):
        app = mock.Mock()
        app.args.layout = 'android-macos-windows'
        app.installed_layout.return_value = app.args.layout
        app.table = app.confirmed_table = planned()
        app.windows_bit = 1 << 7
        app.installed_os_mask.return_value = 0x86
        app.esp.side_effect = lambda: nullcontext(self.root)
        for mode in source.MAINTENANCE:
            app.mode = mode
            app.media = mock.Mock(layout=app.args.layout, mode=mode)
            deploy.maintain(app, 'state.json')
            app.media.apply.assert_called_once_with(app, app.table)
            app.channel.run.assert_called_with('installer-device set-next-boot windows')
        for unsafe in (app.install, app.finish, app.write_boot, app.repartition, app.fb.erase):
            unsafe.assert_not_called()
        app.confirmed_table = planned()
        with self.assertRaisesRegex(ValueError, 'changed'):
            deploy.maintain(app, 'state.json')
        app.confirmed_table = app.table
        (self.root / 'state.json').touch()
        with self.assertRaisesRegex(ValueError, 'pending'):
            deploy.maintain(app, 'state.json')

    def test_only_pre_handoff_matching_windows_volume_can_resume_dirty(self):
        app = mock.Mock()
        app.table = planned()
        app.esp.side_effect = lambda **_: nullcontext(self.root)
        job = deploy.job_for(app, 'reinstall-windows', {'sha': 'abc'})
        marker = self.root / deploy.JOB
        marker.parent.mkdir(parents=True)
        marker.write_text(json.dumps(dict(job, staging_volume='volume-1')))
        devices = {'windows': self.root / 'windows'}
        with mock.patch.object(deploy, 'volume_id', return_value='volume-1'):
            self.assertTrue(deploy.format_windows(app, devices, job))
            (self.root / woa.TICKET).touch()
            self.assertFalse(deploy.format_windows(app, devices, job))
            with self.assertRaisesRegex(ValueError, 'unfinished'):
                deploy.format_windows(app, devices, dict(job, target='different'))
        with mock.patch.object(deploy, 'volume_id', return_value='new-volume'):
            with self.assertRaisesRegex(ValueError, 'volume changed'):
                deploy.format_windows(app, devices, job)
        app.fb.erase.assert_not_called()

    def test_incomplete_repair_allows_separately_confirmed_reinstall(self):
        app = mock.Mock()
        app.args.layout = 'android-macos-windows'
        app.installed_layout.return_value = app.args.layout
        app.table = app.confirmed_table = planned()
        app.windows_bit = 1 << 7
        app.installed_os_mask.return_value = 0x86
        app.esp.side_effect = lambda **_: nullcontext(self.root)
        marker = self.root / deploy.JOB
        marker.parent.mkdir(parents=True)
        marker.write_text(json.dumps(deploy.job_for(app, 'repair-windows', {})))
        app.mode = 'reinstall-windows'
        app.media = mock.Mock(layout=app.args.layout, mode=app.mode, package={})
        app.media.check.side_effect = ValueError('network')
        with self.assertRaisesRegex(ValueError, 'network'):
            deploy.maintain(app, 'state.json')
        self.assertTrue(marker.exists())
        app.media.check.side_effect = None
        deploy.maintain(app, 'state.json')
        self.assertFalse(marker.exists())
        app.media.apply.assert_called_once_with(app, app.table)

    def test_network_change_stops_reading_before_piece_boundary(self):
        stream = io.BytesIO(bytes(1 << 20))
        with self.assertRaises(InterruptedError):
            list(source.blocks(stream, 1 << 20, lambda _: False))
        self.assertLess(stream.tell(), 1 << 20)

    def test_reinstall_fits_777_mib_and_reuses_identical_files(self):
        from tablet import TabletInstaller
        app = object.__new__(TabletInstaller)
        app.table = planned()
        job = deploy.job_for(app, 'reinstall-windows', dict(sha=source.STANDARD_SHA))
        image = self.root / 'image'
        # Compressed ARM64 boot.wim from the online installer that reported 786 MiB required.
        with image.open('wb') as stream:
            stream.truncate(795626495)
        efi = bytearray(source.ISO['efi']['size'])
        sizes = {key: source.ISO[key]['size'] for key in ('loader', 'sdi')}
        files = source.ISO['efi']['files']
        wanted = {}
        for key, (offset, size) in files.items():
            if not key.endswith('/bcd'):
                wanted['EFI/Microsoft/Boot/' + key.split('/', 3)[3]] = efi[offset:offset+size]
        root = self.root / 'esp'
        app.put_bytes(root, deploy.JOB, json.dumps(dict(job, staging_volume='old')).encode())
        app.put_bytes(root, deploy.BCD, b'Windows')
        app.put_bytes(root, 'EFI/DARWIN/BOOT.BIN', b'macOS')
        for rel, data in wanted.items():
            app.put_bytes(root, rel, data)
        # Boot Manager can replace both loaders, and the previous setup removes the SDI.
        loaders = ('EFI/Microsoft/Boot/bootmgfw.efi', 'EFI/Boot/bootaa64.efi')
        for rel in loaders:
            app.put_bytes(root, rel, b'x'*sizes['loader'])
        damaged = 'EFI/Microsoft/Boot/fonts/chs_boot.ttf'
        (root / damaged).write_bytes(b'!'*len(wanted[damaged]))
        disk = mock.Mock(f_frsize=4096, f_bavail=777*256)
        with mock.patch('os.statvfs', return_value=disk), mock.patch.object(app, 'put') as put, \
                mock.patch.object(app, 'put_bytes', wraps=app.put_bytes) as write:
            deploy.publish(app, root, image, job, bytes(sizes['loader']), efi, bytes(sizes['sdi']))
        put.assert_called_once_with(root, deploy.WIM, image)
        self.assertEqual([call.args[1] for call in write.call_args_list],
                         [deploy.JOB, 'boot/boot.sdi', loaders[1], loaders[0], damaged, woa.TICKET, deploy.BCD])
        self.assertEqual((root / damaged).read_bytes(), wanted[damaged])
        self.assertEqual((root / 'EFI/DARWIN/BOOT.BIN').read_bytes(), b'macOS')

    def test_failed_space_check_preserves_job_and_wim_scratch(self):
        from tablet import TabletInstaller
        app = object.__new__(TabletInstaller)
        app.table = planned()
        job = deploy.job_for(app, 'reinstall-windows', dict(sha=source.STANDARD_SHA))
        record = json.dumps(dict(job, staging_volume='old')).encode()
        app.put_bytes(self.root, deploy.JOB, record)
        app.put_bytes(self.root, deploy.WIM, b'old')
        app.put_bytes(self.root, deploy.WIM + '.NEW', b'partial')
        app.put_bytes(self.root, deploy.BCD, b'Windows')
        image = self.root / 'new.wim'
        image.write_bytes(bytes(1 << 20))
        disk = mock.Mock(f_frsize=4096, f_bavail=1)
        with mock.patch('os.statvfs', return_value=disk), self.assertRaisesRegex(ValueError, 'macos_esp'):
            deploy.publish(app, self.root, image, job, b'loader', b'winre', b'sdi')
        self.assertEqual((self.root / deploy.JOB).read_bytes(), record)
        self.assertEqual((self.root / deploy.WIM).read_bytes(), b'old')
        self.assertEqual((self.root / (deploy.WIM + '.NEW')).read_bytes(), b'partial')
        self.assertEqual((self.root / deploy.BCD).read_bytes(), b'Windows')
        self.assertFalse((self.root / woa.TICKET).exists())

    def test_esp_peak_includes_temporary_file_before_replacing_then_releasing_clusters(self):
        # An early replacement still needs its full temporary file, even if a later file shrinks.
        cluster = 4096
        (self.root / 'large').write_bytes(bytes(5*cluster))
        (self.root / 'small').write_bytes(bytes(1))
        with mock.patch('os.statvfs', return_value=mock.Mock(f_frsize=cluster)):
            peak = deploy.esp_peak(self.root, {'large': bytes(4*cluster+1), 'small': bytes(2*cluster)}, [])
            self.assertEqual(peak, 6*cluster)  # 5 temporary clusters plus room for directory entries
            peak = deploy.esp_peak(self.root, {'large': b'x', 'small': bytes(6*cluster)}, [])
            self.assertEqual(peak, 3*cluster)  # 4 released before the second replacement
            peak = deploy.esp_peak(self.root, {'large': bytes(6*cluster), 'new/file': bytes(2*cluster)},
                                   [self.root / 'large'])
            self.assertEqual(peak, 5*cluster)  # 5 reclaimed once, 8 written, 2 directories

    def test_driver_boot_preserves_original_store_and_blocks_a_conflicting_job(self):
        def put(root, rel, data):
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        app = mock.Mock()
        app.table = planned()
        app.put_bytes.side_effect = put
        app.put.side_effect = lambda root, rel, path: put(root, rel, path.read_bytes())
        image = self.root / 'test.wim'
        image.write_bytes(b'test')
        loader = 'EFI/Microsoft/Boot/bootmgfw.efi'
        for key in [deploy.BCD, loader, 'EFI/DARWIN/BOOT.BIN', 'EFI/UniXNU/unixnu.toml']:
            put(self.root, key, b'original')
        job = deploy.job_for(app, 'drivers-touch', {'sha':'a'*64})
        publish = lambda: deploy.publish(app, self.root, image, job, b'loader', b'winre', b'sdi')
        publish()
        publish()
        self.assertEqual((self.root / deploy.ORIGINAL).read_bytes(), b'original')
        self.assertEqual((self.root / deploy.BCD).read_bytes(), b'winre')
        self.assertEqual((self.root / woa.TICKET).read_bytes(), woa.ticket(app.table))
        for key in (loader, 'EFI/DARWIN/BOOT.BIN', 'EFI/UniXNU/unixnu.toml'):
            self.assertEqual((self.root / key).read_bytes(), b'original')
        # An interrupted DISM job restores the original BCD before touching the driver store.
        (self.root / deploy.ORIGINAL).replace(self.root / deploy.BCD)
        publish()
        self.assertEqual((self.root / deploy.ORIGINAL).read_bytes(), b'original')
        job['mode'] = 'reinstall-windows'
        with self.assertRaisesRegex(ValueError, 'different'):
            publish()


if __name__ == '__main__':
    unittest.main()
