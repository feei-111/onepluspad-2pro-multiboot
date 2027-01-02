# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Prepare the same ARM64 deployment environment on the tablet as on the USB host."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

from layout import ALL_SYSTEMS, CFG, SECTOR, WINDOWS_LAYOUTS, need, validate
import windows_source as source
import woa

JOB = 'EFI/erhai-installer/windows.json'
BCD = 'EFI/Microsoft/Boot/BCD'
ORIGINAL = BCD + '.erhai'
WIM = 'sources/boot.wim'
WIM_FILE = 'ErhaiInstall.wim'
ROOT = Path(__file__).resolve().parents[1] / 'woa'


def media(layout):
    """Only an explicitly online public image may use the network in place of a bound companion."""
    try:
        return woa.Media(layout)
    except woa.MediaError as error:
        record = json.loads((woa.ROOT / 'release.json').read_text())
        if error.reason != 'unbound' or record.get('channel') != woa.CHANNEL or not record.get('online') or 'edition' in record:
            raise
        return Online(layout)


def build_wim(folder, image, mode, versions, binder):
    """A driver job carries only its selected INF directories inside WinRE."""
    additions = ['bind.exe', 'winpeshl.ini', 'startnet.cmd']
    shutil.copyfile(binder, folder / 'bind.exe')
    (folder / 'winpeshl.ini').write_bytes(
        b'[LaunchApps]\r\n%SYSTEMROOT%\\System32\\cmd.exe, /d /k %SYSTEMROOT%\\System32\\startnet.cmd\r\n')
    task = 'drivers' if mode in source.DRIVERS else 'repair' if mode == 'repair-windows' else 'install'
    if task == 'install':
        additions.extend(source.INSTALL_TOOLS)
    script = (ROOT / 'finish.cmd').read_text().replace('set "task=install"', f'set "task={task}"')
    (folder / 'startnet.cmd').write_bytes(script.replace('\n', '\r\n').encode('ascii'))
    commands = [f'add {name} /Windows/System32/{name}' for name in additions]
    if task != 'repair':
        need(versions, 'Empty driver selection')
        commands.append('add versions.txt /Windows/System32/erhai-versions.txt')
        (folder / 'versions.txt').write_bytes(''.join(f'{name} {v}\r\n' for name, v in versions).encode())
    if task == 'drivers':
        commands.append('add Drivers /ErhaiDrivers')
    tool = ['wimlib-imagex']
    info = subprocess.check_output(tool + ['info', image, '1'])
    need(b'Windows Recovery Environment (arm64)' in info, 'Unexpected recovery image')
    subprocess.run(tool + ['update', image, '1'], input=('\n'.join(commands) + '\n').encode(),
                   cwd=folder, check=True, stdout=subprocess.DEVNULL)
    subprocess.run(tool + ['optimize', image, '--recompress', '--compress=LZX:100', '--threads=4'],
                   check=True, stdout=subprocess.DEVNULL)
    subprocess.run(tool + ['verify', image], check=True, stdout=subprocess.DEVNULL)
    for name in additions:
        data = subprocess.check_output(tool + ['extract', image, '1', 'Windows/System32/' + name, '--to-stdout'])
        need(data == (folder / name).read_bytes(), 'WinRE readback failed: ' + name)


@contextmanager
def mounted(dev, path, kind, resume=False):
    path.mkdir(exist_ok=True)
    options = 'nodev,nosuid,noexec'
    # Only a matching, freshly formatted pre-WinRE staging volume can be dirty after a power cut.
    if resume:
        need(kind == 'ntfs3', 'Unexpected staging volume')
        options += ',force'
    subprocess.run(['mount', '-t', kind, '-o', options, dev, path], check=True)
    try:
        yield path
    finally:
        subprocess.run(['umount', path], check=True)


def current_job(root):
    path = root / JOB
    return json.loads(path.read_text()) if path.exists() else None


def job_for(app, mode, package):
    return dict(target=hashlib.sha256(woa.ticket(app.table)).hexdigest(), mode=mode, iso=source.ISO['sha256'],
                drivers=package.get('sha'), tag=package.get('tag'))


def check_target(app, table, names):
    app.unchanged(table)
    devices = {}
    for name in names:
        part = table.part(name)
        dev = app.fb.device(name)
        need(os.path.samefile(dev, CFG['disk'] + str(part.number)) and
             int(app.fb.variable('partition-size:' + name), 16) == part.size, 'Wrong Windows partition: ' + name)
        devices[name] = dev
    return devices


def volume_id(device, table):
    with open(device, 'rb') as disk:
        sector = disk.read(SECTOR)
    woa.check_ntfs(sector, table.part('windows'))
    return sector[72:80].hex()   # NTFS volume serial in the boot sector.


def format_windows(app, devices, job):
    with app.esp() as root:
        previous = current_job(root)
        handed_off = (root / woa.TICKET).exists()
    if previous:
        serial = previous.pop('staging_volume', None)
        need(previous == job, 'Another Windows operation is unfinished')
        if serial:
            need(volume_id(devices['windows'], app.table) == serial, 'The Windows staging volume changed')
        return bool(serial and not handed_off)
    for name, label in (('windows', 'Windows'), ('winre', 'Windows RE')):
        part = app.table.part(name)
        app.fb.erase(name)
        subprocess.run(['mkntfs', '-Q', '-s', str(SECTOR), '-c', str(SECTOR), '-p', str(part.first),
                        '-H', '255', '-S', '63', '-L', label, devices[name]], check=True)
        with open(devices[name], 'rb') as disk:
            woa.check_ntfs(disk.read(SECTOR), part)
    with app.esp(write=True) as root:
        staging = dict(job, staging_volume=volume_id(devices['windows'], app.table))
        app.put_bytes(root, JOB, json.dumps(staging).encode())
    return False


def esp_peak(root, writes, discard):
    """Additional bytes needed by TabletInstaller._stage_put on this FAT volume."""
    cluster = os.statvfs(root).f_frsize

    def allocated(size):
        return -(-size // cluster) * cluster

    # Only the matching job's temporary WIM files will be unlinked before writing.
    delta = -sum(allocated(path.stat().st_size) for path in discard)
    peak = 0
    directories = set()
    for rel, data in writes.items():
        path = root / rel
        length = data.stat().st_size if isinstance(data, Path) else len(data)
        delta += allocated(length)
        # .NEW coexists with the previous file until the readback and atomic rename.
        peak = max(peak, delta)
        if path not in discard and path.is_file():
            delta -= allocated(path.stat().st_size)
        directories.update(parent for parent in path.parents if parent.is_relative_to(root))
    # One cluster per directory for creation or growth while staging these short paths.
    return peak + len(directories) * cluster


def publish(app, root, image, job, loader, efi, sdi):
    """Commit the WinRE boot choice last. Driver-only jobs leave the original loader and restore its store."""
    driver = job['mode'] in source.DRIVERS
    bcd = root / BCD
    saved = root / ORIGINAL
    existing = current_job(root)
    if existing:
        existing.pop('staging_volume', None)
    need(existing in (None, job), 'A different Windows transaction is in progress')
    need(not saved.exists() or (driver and existing == job), 'Pending Windows driver operation')
    if driver:
        need((saved.is_file() or bcd.is_file()) and (bcd.parent / 'bootmgfw.efi').is_file(),
             'Repair Windows boot before updating drivers')
    files = source.ISO['efi']['files']
    start, size = files['efi/microsoft/boot/bcd']
    inputs = {'boot/boot.sdi': sdi}
    if not driver:
        inputs.update({'EFI/Boot/bootaa64.efi': loader, 'EFI/Microsoft/Boot/bootmgfw.efi': loader})
        for rel, (at, length) in files.items():
            if rel != 'efi/microsoft/boot/bcd':
                inputs['EFI/Microsoft/Boot/' + rel.split('/', 3)[3]] = efi[at:at+length]
    writes = {JOB: json.dumps(job).encode(), WIM: image}
    for rel, data in inputs.items():
        path = root / rel
        if not path.is_file() or path.stat().st_size != len(data) or path.read_bytes() != data:
            writes[rel] = data
    writes[woa.TICKET] = woa.ticket(app.table)
    if driver and not saved.exists():
        writes[ORIGINAL] = bcd
    writes[BCD] = efi[start:start+size]
    discard = [path for path in (root / WIM, root / (WIM + '.NEW')) if existing == job and path.is_file()]
    app.need_room(root, [esp_peak(root, writes, discard)])
    for path in discard:
        path.unlink()
    for rel, data in writes.items():
        if isinstance(data, Path):
            app.put(root, rel, data)
        else:
            app.put_bytes(root, rel, data)


class Online:
    usb = local = False

    def __init__(self, layout, mode='install', package=None):
        self.layout = layout
        self.mode = mode
        need(mode not in source.DRIVERS or package, 'Select a WoA package first')
        self.package = package if mode in source.DRIVERS else dict(
            url=source.driver_url(source.PINNED_TAG, source.STANDARD), sha=source.STANDARD_SHA)

    def check_source(self):
        source.check_source(self)

    def check(self, table, app):
        need(self.layout in WINDOWS_LAYOUTS and woa.windows_kind(validate(table), 'android' in ALL_SYSTEMS[self.layout])
             == self.layout, 'Wrong Windows target layout')
        self.bound = woa.ticket(table)
        if self.mode not in source.SERVICE and not Path('/sys/module/ntfs3').exists():
            subprocess.run(['insmod', '/lib/modules/ntfs3.ko'], check=True)
        if not hasattr(self, 'ms'):
            self.check_source()
        self.ms.activity = lambda n: app.events.transferred('check', 0, None)
        self.sdi = self.ms.member('sdi')
        self.efi = self.ms.member('efi')
        need((woa.ROOT / 'bind.exe').is_file(), 'Missing bind.exe')
        self.folder = app.work / 'winpe'
        self.folder.mkdir(exist_ok=True)
        self.versions = []
        if self.mode != 'repair-windows':
            zip_path = source.fetch_zip(self.folder, self.package, app)
            self.versions = source.extract_drivers(zip_path, self.folder / 'Drivers', self.mode, self.package.get('version'))

    def apply(self, app, table):
        need(self.bound == woa.ticket(table), 'Windows target changed')
        fresh = self.mode not in source.SERVICE
        ubuntu = self.mode == 'install' and 'linux' in WINDOWS_LAYOUTS[self.layout]
        names = ['windows', 'winre']
        if ubuntu:
            names.extend(('linux_rootfs', 'linux_data'))
        devices = check_target(app, table, names)
        folder = self.folder
        image = folder / 'boot.wim'
        job = job_for(app, self.mode, self.package)
        if fresh:
            app.channel.run('blockdev --setrw ' + CFG['disk'])
            resume = format_windows(app, devices, job)
            with mounted(devices['windows'], app.work / 'windows', 'ntfs3', resume) as root:
                self.ms.download('wim', root / WIM_FILE, lambda n, total: app.transferred('download', n, total))
                app.env_bytes += source.ISO['wim']['size']
                staging = root / 'Erhai'
                staging.mkdir(exist_ok=True)
                shutil.copytree(folder / 'Drivers', staging / 'Drivers', dirs_exist_ok=True)
                shutil.copyfile(ROOT / 'repair-devices.cmd', staging / 'RepairDevices.cmd')
                if ubuntu:
                    install_ubuntu(app, root, devices)
            with subprocess.Popen(['ntfscat', devices['windows'], '/' + WIM_FILE], stdout=subprocess.PIPE) as proc:
                digest = hashlib.file_digest(proc.stdout, 'sha256').hexdigest()
                need(proc.wait() == 0 and digest == source.ISO['wim']['sha256'], 'NTFS readback mismatch')
            # WinRE is an uncompressed member of this exact install.wim, already verified above.
            with mounted(devices['windows'], app.work / 'windows', 'ntfs3') as root:
                with (root / WIM_FILE).open('rb') as src:
                    spec = source.ISO['winre']
                    src.seek(spec['offset'] - source.ISO['wim']['offset'])
                    with image.open('wb') as dst:
                        left = spec['size']
                        while left:
                            chunk = src.read(min(left, woa.CHUNK))
                            need(chunk, 'Incomplete WinRE')
                            dst.write(chunk)
                            left -= len(chunk)
            need(woa.sha(image) == spec['sha256'], 'WinRE readback mismatch')
        else:
            self.ms.download('winre', image, lambda n, total: app.events.transferred('download', n, total))
        if self.mode != 'install' or 'macos' not in WINDOWS_LAYOUTS[self.layout]:
            app.events.step('assemble')
        build_wim(folder, image, self.mode, self.versions, woa.ROOT / 'bind.exe')
        app.unchanged(table)
        if self.mode != 'install':
            app.events.step('boot')
        with app.esp(write=True) as root:
            publish(app, root, image, job, self.loader, self.efi, self.sdi)


def maintain(app, state_path):
    app.events.step('check')
    app.check_power()
    need(app.mode in source.MAINTENANCE and app.table == app.confirmed_table and
         app.args.layout in WINDOWS_LAYOUTS and app.installed_layout() == app.args.layout,
         'Windows layout changed since confirmation')
    with app.esp() as root:
        need(app.media.mode == app.mode and app.media.layout == app.args.layout, 'Windows action changed')
        need(not (root / state_path).exists(), 'Complete the pending system installation first')
        previous = current_job(root)
        need(not (root / woa.TICKET).exists() or previous, 'Another Windows deployment is pending')
        expected = job_for(app, app.mode, app.media.package)
        replace = previous and previous['mode'] in source.SERVICE and previous['target'] == expected['target'] and (
            app.mode == 'reinstall-windows' or app.mode == 'repair-windows' and previous['mode'] in source.DRIVERS)
        if previous and not replace:
            previous.pop('staging_volume', None)
            need(previous == expected, 'Resume the pending Windows job')
    app.media.check(app.table, app)
    if replace:
        # A separately confirmed repair or reinstall can supersede a failed service operation on this same disk.
        app.unchanged(app.table)
        with app.esp(write=True) as root:
            need(current_job(root) == previous, 'Windows job changed')
            if (root / ORIGINAL).is_file():
                (root / ORIGINAL).replace(root / BCD)
            for rel in (WIM, woa.TICKET, JOB):
                (root / rel).unlink(missing_ok=True)
    app.events.step('download')
    app.media.apply(app, app.table)
    app.boot_unmarked = False
    # Older menus use value 6 for Windows. Let their user choose the entry.
    if app.installed_os_mask() & app.windows_bit:
        app.channel.run('installer-device set-next-boot windows')
    else:
        app.channel.run('installer-device set-next-boot menu')


# v1.0.2 splits the pinned Ubuntu rootfs at 1900 MiB for GitHub assets.
UBUNTU = 'https://github.com/yzddmr6/onepluspad-2pro-mainline/releases/download/v1.0.2/ubuntu-pad2pro-v1.0.2-rootfs.squashfs'
UBUNTU_SIZE = 4454993920
PARTS = ('eb65751633fb0caa40cb93b5e315f735dd5bc239ad291d0376c1c29c58d9e8dd',
         '3726f9b8d627b46a66ddd1e776031c007a22e9fe1cd5cc67938750976ec84f91',
         'edd6f096db44de8846898506591baf47a705c9006e9691822b37fc8870ccc7bd')


def install_ubuntu(app, storage, devices):
    """Only during the full Android + Ubuntu + Windows installation."""
    assembly = app.assembly()
    cache = storage / 'ErhaiUbuntu'
    cache.mkdir(exist_ok=True)
    progress = assembly['Progress'](app.transferred, 'download', UBUNTU_SIZE)
    image = cache / 'ubuntu.squashfs'
    with image.open('wb') as out:
        for i, digest in enumerate(PARTS):
            part = cache / f'part{i}'
            if not part.is_file() or woa.sha(part) != digest:
                assembly['download'](app.routed(f'{UBUNTU}.part{i}'), part, progress,
                                     lambda p: need(woa.sha(p) == digest, 'Wrong Ubuntu part'))
            else:
                progress.add(part.stat().st_size)
            with part.open('rb') as src:
                shutil.copyfileobj(src, out, woa.CHUNK)
    need(woa.sha(image) == '161317c82f76e303eb10fe606e1aac55b8ec8d7670a9488c0bc93d35a58300d7', 'Wrong Ubuntu image')
    for name in ('linux_rootfs', 'linux_data'):
        subprocess.run(['mkfs.ext4', '-q', '-F', '-m', '0', '-L', name, devices[name]], check=True)
    with mounted(devices['linux_rootfs'], app.work / 'ubuntu', 'ext4') as root:
        subprocess.run(['unsquashfs', '-f', '-no-progress', '-processors', '4', '-d', root, image], check=True)
        subprocess.run(['tar', '--numeric-owner', '-xpf', woa.ROOT / 'ubuntu-tools.tar', '-C', root], check=True)
        subprocess.run(['python3', root / 'usr/lib/erhai/boot-switch/stage-uefi-linux',
                        '--root', root, root / 'var/lib/erhai/switch/ubuntu'], check=True)
        if (root / 'usr/share/applications/erhai-switch-to-android.desktop').is_file():
            subprocess.run(['mount', '-o', 'remount,exec,nodev,nosuid', devices['linux_rootfs'], root], check=True)
            subprocess.run(['busybox', 'chroot', root, '/usr/bin/dpkg-divert', '--package', 'erhai-boot-switch',
                            '--add', '--rename', '--divert', '/usr/share/applications/erhai-switch-to-android.desktop.distrib',
                            '/usr/share/applications/erhai-switch-to-android.desktop'], check=True)
        for name in ('vmlinuz', 'initrd.img', 'dtb', 'cmdline'):
            need((root / 'boot/erhai' / name).stat().st_size, 'Missing Ubuntu boot component ' + name)
    shutil.rmtree(cache)
