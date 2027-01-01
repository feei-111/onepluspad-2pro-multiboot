# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Private, pinned multiboot release inputs. No fallback to an unmodified boot manager."""
import hashlib
import http.client
import json
from pathlib import Path
import runpy
import os
import struct
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import uuid

import media_usb

from layout import ALL_SYSTEMS, CFG, SECTOR, WINDOWS_LAYOUTS, need, parse, validate

ROOT = Path('/opt/erhai/multiboot')
HOOK = Path(__file__).resolve().parents[1] / 'boot-hook.py'
ROLES = {'stage0': 'stage0.bin', 'uefi_esp': 'uefi-esp.img', 'uni_xnu_efi': 'UniXNU.efi',
         'woa_uefi': 'woa.img', 'gpu_zap': 'gen80000_zap.mbn', 'ext4_dxe': 'Ext4Dxe.efi'}
# WoA v3 11_qcom_gpu. The macOS firmware directory has a different file of the same name.
ZAP_SHA256 = 'c67fa4d6c78357a7d04cee8fbc450e88ed351e423a9a679d823c2cbca1af4432'
CHANNEL = 'erhai-windows-v1'


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        while buf := f.read(1 << 20):
            h.update(buf)
    return h.hexdigest()


def boot_inputs(layout, root=None):
    root = root or ROOT
    manifest = root / 'release.json'
    need(manifest.is_file(), 'Missing multiboot boot files. Start the multiboot installer.')
    record = json.loads(manifest.read_text())
    need(record.get('channel') == CHANNEL and record['version'] == (HOOK.parents[1] / 'VERSION').read_text().strip(),
         'Multiboot boot files belong to another release')
    result = {}
    for key, name in ROLES.items():
        if key == 'ext4_dxe' and 'linux' not in ALL_SYSTEMS[layout]:
            continue
        path = root / name
        need(path.is_file() and sha(path) == record['sha256'][name], 'Incorrect boot input ' + name)
        result[key] = path
    need(sha(result['gpu_zap']) == ZAP_SHA256, 'Incorrect OPD2413 WoA GPU ZAP')
    hook = runpy.run_path(str(HOOK))
    stage = result['stage0'].read_bytes()
    hook['validate_stage0_template'](stage)
    need(hook['WOA_MARKER'] in stage and b'ERHAI-WOA-V1-RAMTEST' not in stage,
         'Only the production Windows dispatcher may be persisted')
    hook['read_woa'](result['woa_uefi'].read_bytes())
    hook['read_uefi_input'](result['uefi_esp'].read_bytes())
    need(b'windows\x00' in result['uni_xnu_efi'].read_bytes(), 'Boot menu has no Windows action')
    return result


def windows_kind(kind, android):
    if kind not in ('macos-windows', 'linux-windows', 'windows'):
        return None
    key = ('android-' if android or kind != 'windows' else '') + kind
    need(key in WINDOWS_LAYOUTS, 'Unrecognized Windows system combination')
    return key


def release_api():
    path = ROOT / 'release.json'
    if not path.is_file():
        return None
    return json.loads(path.read_text()).get('feed')


def protect_reinstall(root, tree):
    """A macOS reinstall may only update the two owned directories on a shared ESP."""
    for src in tree.rglob('*'):
        if src.is_file():
            parts = src.relative_to(tree).parts
            need(len(parts) > 2 and parts[0] == 'EFI' and parts[1] in ('DARWIN', 'UniXNU'),
                 'Unexpected shared ESP path ' + str(src))
    for name in ('EFI/Microsoft/Boot/bootmgfw.efi', 'EFI/Microsoft/Boot/BCD'):
        need((root / name).is_file(), 'Missing Windows boot file ' + name)


CHUNK = 8 << 20
TICKET = 'EFI/erhai-installer/deploy.bin'
PE_REQUIRED = {'pe/efi/boot/bootaa64.efi', 'pe/efi/microsoft/boot/bcd',
               'pe/efi/microsoft/boot/bootmgfw.efi', 'pe/boot/boot.sdi', 'pe/sources/boot.wim'}
WINDOWS_IMAGE = 'install.pwm'
UBUNTU_IMAGE = 'ubuntu.squashfs'
UBUNTU_BOOT = 'ubuntu-boot.tar'


def ticket(table):
    """The exact three GPT entries bind.exe must find on the same 4K disk."""
    need('windows' in validate(table), 'No Windows partitions')
    payload = b'ERHWIN1\0' + uuid.UUID(table.guid).bytes_le
    for name in ('macos_esp', 'windows', 'winre'):
        p = table.part(name)
        payload += struct.pack('<16s16sQQ', uuid.UUID(p.guid).bytes_le, uuid.UUID(p.kind).bytes_le,
                               p.first * SECTOR, p.size)
    return payload


def describe(path):
    pieces = []
    with path.open('rb') as source:
        while data := source.read(CHUNK):
            pieces.append(hashlib.sha256(data).hexdigest())
    return dict(size=path.stat().st_size, chunks=pieces)


class MediaError(OSError):
    """A missing or incompatible source before the installer starts writing."""

    def __init__(self, reason, detail):
        super().__init__(detail)
        self.reason = reason


class Media:
    """Private media catalog embedded in installer.img. Verify each chunk before handing it to a writer."""

    def __init__(self, layout, root=None):
        self.layout = layout
        self.linux = 'linux' in WINDOWS_LAYOUTS[layout]
        self.root = root or ROOT
        manifest = json.loads((self.root / 'release.json').read_text())
        if manifest.get('channel') != CHANNEL or manifest.get('edition') != 'ARM64-Pro-3':
            raise MediaError('unbound', 'Expected an ARM64 Windows 11 Pro installation set')
        self.base = manifest['base'].rstrip('/')
        self.files = manifest['media']
        self.wim_sha256 = manifest['wim_sha256']
        self.pe = sorted(name for name in self.files if name.startswith('pe/'))
        self.opener = media_usb.opener()
        self.usb = isinstance(self.opener, media_usb.Opener)
        self.local = urllib.parse.urlsplit(self.base).hostname in ('127.0.0.1', 'localhost', '::1')

    def check(self, table):
        kind = validate(table)
        need(windows_kind(kind, 'android' in WINDOWS_LAYOUTS[self.layout]) == self.layout, 'Media layout mismatch')
        self.bound = ticket(table)
        self.check_source()
        if self.linux:
            subprocess.run(['unsquashfs', '-help'], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for command in (['mkntfs', '--version'], ['ntfscat', '--version'], ['wimlib-imagex', '--version']):
            subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def check_source(self):
        # The layout screen has no partition GUIDs yet. Recheck the same files with the final ticket before writes.
        need(PE_REQUIRED.issubset(self.pe), 'Incomplete deployment PE')
        need(sum(self.files[f]['size'] for f in self.pe) <= (800 << 20), 'Deployment PE exceeds ESP budget')
        for name in self.pe:
            parts = Path(name).parts
            need('..' not in parts and (name.startswith(('pe/efi/microsoft/boot/', 'pe/efi/boot/'))
                 or name in PE_REQUIRED), 'Unowned ESP target ' + name)
        required = [WINDOWS_IMAGE, *self.pe]
        if self.linux:
            required.extend([UBUNTU_IMAGE, UBUNTU_BOOT])
        self.total = self.done = 0
        for name in required:
            spec = self.files.get(name)
            need(spec and spec['size'] > 0 and len(spec['chunks']) == -(-spec['size'] // CHUNK),
                 'Missing media or invalid size: ' + name)
            request = urllib.request.Request(self.base + '/' + name, method='HEAD')
            try:
                with self.opener.open(request, timeout=20) as response:
                    size = response.headers.get('Content-Length')
                    digest = response.headers.get('X-Erhai-Content')
            except (OSError, http.client.HTTPException, ValueError) as error:
                reason = 'usb' if self.usb or self.local else 'lan'
                if ((isinstance(error, FileNotFoundError) and error.errno is None) or
                        (isinstance(error, urllib.error.HTTPError) and error.code == 404)):
                    reason = 'mismatch'
                raise MediaError(reason, str(error)) from error
            if size != str(spec['size']) or digest != spec['chunks'][0]:
                raise MediaError('mismatch', 'Wrong media: ' + name)
            self.total += spec['size']

    def transfer(self, name, dst, events):
        spec = self.files[name]
        with self.opener.open(self.base + '/' + name, timeout=90) as src:
            remaining = spec['size']
            for i, want in enumerate(spec['chunks']):
                length = min(CHUNK, remaining)
                data = src.read(length)
                need(len(data) == length and hashlib.sha256(data).hexdigest() == want,
                     f'{name} chunk {i} mismatch')
                try:
                    need(dst.write(data) == length, f'{name} short write')
                except BrokenPipeError:
                    # The pipable reader exits at the last file, before the trailing WIM index.
                    # Accept only the final chunk. pipe() checks exit status and verify_wim() reads it back.
                    if name != WINDOWS_IMAGE or remaining != length:
                        raise
                remaining -= length
                self.done += length
                events.transferred('assemble', self.done, self.total)
            need(remaining == 0 and not src.read(1), f'{name} length mismatch')

    def pipe(self, name, args, events):
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as proc:
            try:
                self.transfer(name, proc.stdin, events)
                try:
                    proc.stdin.close()
                except BrokenPipeError:
                    if name != WINDOWS_IMAGE:
                        raise
            except BaseException:
                proc.kill()
                raise
            if proc.wait():
                raise RuntimeError(f'{name}: {args[0]} failed ({proc.returncode})')

    def verify_wim(self, device):
        with subprocess.Popen(['ntfscat', device, '/ErhaiInstall.wim'], stdout=subprocess.PIPE) as proc:
            actual = hashlib.file_digest(proc.stdout, 'sha256').hexdigest()
            need(proc.wait() == 0 and actual == self.wim_sha256, 'Windows install.wim failed NTFS readback')

    def install_linux(self, installer, devices):
        for name in ('linux_rootfs', 'linux_data'):
            subprocess.run(['mkfs.ext4', '-q', '-F', '-m', '0', '-L', name, devices[name]], check=True)
        root = installer.work / 'ubuntu'
        root.mkdir(exist_ok=True)
        subprocess.run(['mount', '-t', 'ext4', devices['linux_rootfs'], root], check=True)
        try:
            source = root / '.ubuntu.squashfs'
            with source.open('wb') as target:
                self.transfer(UBUNTU_IMAGE, target, installer.events)
            subprocess.run(['unsquashfs', '-f', '-no-progress', '-processors', '4', '-d', root, source], check=True)
            source.unlink()
            self.pipe(UBUNTU_BOOT, ['/usr/bin/tar', '--numeric-owner', '-xpf', '-', '-C', root], installer.events)
            # Leave legacy boot-image swapping out of the desktop launcher list.
            link = root / 'usr/share/applications/erhai-switch-to-android.desktop'
            if link.is_file():
                subprocess.run(['/bin/busybox', 'chroot', root, '/usr/bin/dpkg-divert', '--package', 'erhai-boot-switch',
                                '--add', '--rename', '--divert', '/usr/share/applications/' + link.name + '.distrib',
                                '/usr/share/applications/' + link.name], check=True)
            for name in ('vmlinuz', 'initrd.img', 'dtb', 'cmdline'):
                need((root / 'boot/erhai' / name).stat().st_size, 'Missing Ubuntu ' + name)
        finally:
            subprocess.run(['umount', root], check=True)

    def apply(self, installer, table):
        need(ticket(table) == self.bound and parse(installer.channel.run('installer-device inspect')) == table,
             'Deployment target changed')
        devices = {}
        for name in ('windows', 'winre', 'win_msr', *(('linux_rootfs', 'linux_data') if self.linux else ())):
            p = table.part(name)
            device = installer.fb.device(name)
            need(os.path.samefile(device, CFG['disk'] + str(p.number)) and
                 int(installer.fb.variable('partition-size:' + name), 16) == p.size, 'Wrong block device ' + name)
            devices[name] = device
        installer.channel.run('blockdev --setrw ' + CFG['disk'])
        for name in ('windows', 'winre', 'win_msr'):
            installer.fb.erase(name)
        for name, label in (('windows', 'Windows'), ('winre', 'Windows RE')):
            subprocess.run(['mkntfs', '-Q', '-s', '4096', '-c', '4096', '-p', str(table.part(name).first),
                            '-H', '255', '-S', '63', '-L', label, devices[name]], check=True)
        self.pipe(WINDOWS_IMAGE, ['wimlib-imagex', 'apply', '-', '1', devices['windows'], '--strict-acls'],
                  installer.events)
        installer.channel.run('sync')
        self.verify_wim(devices['windows'])
        for name in ('windows', 'winre'):
            p = table.part(name)
            with open(devices[name], 'rb') as src:
                check_ntfs(src.read(SECTOR), p)
        if self.linux:
            self.install_linux(installer, devices)
        with installer.esp(write=True, table=table) as esp:
            installer.need_room(esp, [self.files[n]['size'] for n in self.pe])
            for name in self.pe:
                dest = esp / name[3:]
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open('wb') as dst:
                    self.transfer(name, dst, installer.events)
                    dst.flush()
                    os.fsync(dst.fileno())
                need(describe(dest) == self.files[name], 'PE readback mismatch: ' + name)
            installer.put_bytes(esp, TICKET, self.bound)


def check_ntfs(sector, part):
    need(len(sector) == SECTOR and sector[3:11] == b'NTFS    ' and sector[510:512] == b'\x55\xaa' and
         struct.unpack_from('<HB', sector, 11) == (SECTOR, 1) and
         struct.unpack_from('<I', sector, 28)[0] == part.first and
         struct.unpack_from('<Q', sector, 40)[0] == part.size // SECTOR - 1, 'NTFS geometry mismatch: ' + part.name)


def check_environment(staged, version):
    check_cmdline((staged / 'cmdline').read_text(), version)


def check_cmdline(cmdline, version):
    words = cmdline.split()
    need('erhai.multiboot=' + CHANNEL in words and 'erhai.release=' + version in words,
         'This installer lacks the matching Windows support. The boot menu was not changed.')


def adapt_environment(staged, version, root=None):
    """Overlay this port only where the corresponding upstream files are byte-compatible.
    The release is already verified by the installer's normal checksum and self-image checks.
    Preserve the new kernel, board DTB, package pins, release records and all unaffected files.
    """
    import lzma
    base = root or Path('/')
    multi = base / 'opt/erhai/multiboot'
    patch = json.loads((multi / 'overlay.json').read_text())
    ramdisk = staged / 'initramfs.img'
    cmdline = staged / 'cmdline'
    old = sha(ramdisk)
    cmd = cmdline.read_text().strip()
    need('erhai.initrd_sha256=' + old in cmd.split(), 'Incorrect installer initramfs digest')
    new = bytearray()
    offset = 0
    source = lzma.decompress(ramdisk.read_bytes())
    seen = set()
    extra = 'opt/erhai/multiboot'

    def append(name, mode, data):
        encoded = name.encode() + b'\0'
        fields = [len(seen) + 1, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(encoded), 0]
        new.extend(b'070701' + b''.join(f'{value:08x}'.encode() for value in fields) + encoded)
        new.extend(bytes(-len(new) % 4))
        new.extend(data)
        new.extend(bytes(-len(new) % 4))
        seen.add(name)

    while True:
        header = source[offset:offset+110]
        need(len(header) == 110 and header.startswith(b'070701'), 'Unknown installer archive')
        fields = [int(header[i:i+8], 16) for i in range(6, 110, 8)]
        length, namesize = fields[6], fields[11]
        name = source[offset+110:offset+109+namesize].decode()
        offset = (offset + 110 + namesize + 3) & ~3
        body = source[offset:offset+length]
        offset = (offset + length + 3) & ~3
        need(len(body) == length and name not in seen and not name.startswith('/') and '..' not in Path(name).parts,
             'Malformed installer archive')
        if name == 'TRAILER!!!':
            break
        if name in patch:
            need(patch[name] == hashlib.sha256(body).hexdigest(),
                 'Upstream changed ' + name + '. A matching multiboot build is required.')
            body = (base / name).read_bytes()
        elif name == 'etc/erhai-installer.json':
            own = json.loads(body)
            need(own['version'] == version and own['kernel_sha256'] == sha(staged / 'Image') and
                 own['dtb_sha256'] == sha(staged / 'erhai.dtb'), 'Mismatched upstream installer')
            body = json.dumps(dict(own, channel=CHANNEL)).encode()
        elif name == 'opt/erhai/src/VERSION':
            need(body.decode().strip() == version, 'Wrong installer source version')
        need(not name.startswith(extra), 'Unexpected second multiboot environment')
        append(name, fields[1], body)
    need(not source[offset:].strip(b'\0') and
         {'etc/erhai-installer.json', 'opt/erhai/src/VERSION'}.issubset(seen), 'Incomplete upstream installer')
    del source
    for name in sorted(set(patch) - seen):
        need(patch[name] is None, 'New installer dropped ' + name)
        src = base / name
        append(name, src.stat().st_mode, src.read_bytes())
    append(extra, 0o40755, b'')
    for src in sorted(multi.iterdir()):
        body = src.read_bytes()
        if src.name == 'release.json':
            body = json.dumps(dict(json.loads(body), version=version), sort_keys=True).encode()
        append(extra + '/' + src.name, src.stat().st_mode, body)
    append('TRAILER!!!', 0, b'')
    ramdisk.write_bytes(lzma.compress(new, check=lzma.CHECK_CRC32, preset=4))
    cmdline.write_text(cmd.replace(old, sha(ramdisk)) + ' erhai.multiboot=' + CHANNEL +
                       ' erhai.release=' + version + '\n')
    check_environment(staged, version)
