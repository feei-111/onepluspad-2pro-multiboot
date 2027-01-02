# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Microsoft range downloads and the separate Erhai WoA driver release channel."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

from layout import need
import woa

# Windows11_Client_arm64_zh-cn_26300_9457.iso, Chinese Simplified on
# microsoft.com/en-us/software-download/windows11arm64. The index supplies a URL only.
ISO = json.loads(Path(__file__).with_name('windows-arm64.json').read_text())
METALINK = 'https://os.uqitong.com/meta4/win11-26h2-arm64.meta4'
CDN = 'software.download.prss.microsoft.com'
FILENAME = 'Windows11_Client_arm64_zh-cn_26300_9457.iso'
DRIVER_REPO = 'feei-111/onepluspad-2pro-woa'
STANDARD = 'Erhai-WoA-Drivers-Standard-225-209.zip'
STANDARD_SHA = 'c734675e1a8728faf2a64ecda443143be678f2af606af9dee99370415d149113'
# The same stable assets shipped with the installer release. The catalog can be
# unreachable even on networks where a user-selected GitHub mirror works.
PINNED_TAG = 'v1.4.0'
T200 = 'T200-Drivers-ARM64-GPU225-Touch209.zip'
T200_SHA = '164d00adce707c70864d9fdca4246fa8ec08a5d3f79864553d3bf4ef2a6df352'
INSTALL_TOOLS = ('T200Pad.exe', 'T200Power.exe', 'LocalPublisher.exe')
DRIVERS = ('drivers-standard', 'drivers-gpu', 'drivers-touch')
SERVICE = ('repair-windows', *DRIVERS)
MAINTENANCE = ('reinstall-windows', *SERVICE)
# One HTTP request covers eight of the existing 8 MiB transport blocks.
PIECE = 8 * woa.CHUNK


def resolve():
    with urllib.request.urlopen(METALINK, timeout=20) as response:
        item = ET.fromstring(response.read(1 << 20)).find('{*}file')
    need(item is not None and item.get('name') == FILENAME and
         item.findtext('{*}hash[@type="sha-256"]', '').lower() == ISO['sha256'] and
         item.findtext('{*}size') == str(ISO['iso_size']), 'Windows release changed. Update the installer.')
    for node in item.findall('{*}url'):
        url = urllib.parse.urlsplit(node.text or '')
        if url.scheme == 'https' and url.netloc == CDN and url.path == '/dbazure/' + FILENAME:
            return node.text
    raise ValueError('No Microsoft ARM64 CDN link')


def blocks(stream, size, activity):
    # Match the existing installer downloader's 256 KiB units so a slow link still marks the session.
    done = 0
    while done < size:
        chunk = stream.read(min(size - done, 256 << 10))
        if not chunk:
            raise OSError('Incomplete download')
        done += len(chunk)
        if activity and activity(done) is False:
            raise InterruptedError('Windows download interrupted')
        yield chunk
    need(not stream.read(1), 'Oversized download')


class Microsoft:
    activity = None

    def __init__(self, activity=None):
        self.activity = activity
        self.url = resolve()

    def read(self, start, size):
        end = start + size - 1
        request = urllib.request.Request(self.url, headers={'Range': f'bytes={start}-{end}'})
        with urllib.request.urlopen(request, timeout=90) as stream:
            target = urllib.parse.urlsplit(stream.geturl())
            need(target.scheme == 'https' and target.netloc == CDN and stream.status == 206 and
                 stream.headers.get('Content-Range') == f'bytes {start}-{end}/{ISO["iso_size"]}',
                 'Unexpected Microsoft ISO range')
            return b''.join(blocks(stream, size, self.activity))

    def block(self, start, size, digest):
        try:
            data = self.read(start, size)
        except urllib.error.HTTPError as exc:
            if exc.code not in (401, 403, 410):
                raise
            exc.close()
            self.url = resolve()
            data = self.read(start, size)
        need(hashlib.sha256(data).hexdigest() == digest, 'Incorrect Windows ISO content')
        return data

    def member(self, name):
        info = ISO[name]
        return self.block(info['offset'], info['size'], info['sha256'])

    def download(self, name, dest, progress):
        """Recheck each persisted piece. A torn or bad one and its suffix are replaced."""
        spec = ISO[name]
        done = 0
        with dest.open('r+b' if dest.exists() else 'w+b') as out:
            for digest in spec['pieces']:
                size = min(PIECE, spec['size'] - done)
                if hashlib.sha256(out.read(size)).hexdigest() != digest:
                    out.seek(done)
                    out.truncate()
                    self.activity = lambda count: progress(done + count, spec['size'])
                    try:
                        data = self.block(spec['offset'] + done, size, digest)
                    finally:
                        self.activity = None
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
                done += size
                if progress(done, spec['size']) is False:
                    raise InterruptedError('Windows download interrupted')
            out.truncate()
        need(done == spec['size'] and woa.sha(dest) == spec['sha256'], f'Incorrect Windows {name}')


def driver_url(tag, name):
    return f'https://github.com/{DRIVER_REPO}/releases/download/{tag}/{name}'


def driver_catalog(pending=None):
    """Only stable Windows driver ZIPs advertised by the WoA repository."""
    stable = r'v[0-9]+[.][0-9]+[.][0-9]+'
    need(pending is None or re.fullmatch(stable, pending), 'Invalid WoA release tag')
    target = 'tags/' + pending if pending else 'latest'
    url = f'https://api.github.com/repos/{DRIVER_REPO}/releases/{target}'
    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            release = json.loads(response.read(1 << 20))
    except (OSError, http.client.HTTPException) as error:
        if pending not in (None, PINNED_TAG) or isinstance(error, urllib.error.HTTPError) and error.code < 500:
            raise
        print(f'WoA release API unavailable. Using the pinned {PINNED_TAG} catalog.', flush=True)
        tag = PINNED_TAG
        assets = ((STANDARD, STANDARD_SHA), (T200, T200_SHA))
    else:
        tag = release['tag_name']
        need(not release['draft'] and not release['prerelease'] and re.fullmatch(stable, tag) and
             (not pending or tag == pending), 'Invalid WoA release')
        assets = []
        for asset in release['assets']:
            name = asset['name']
            if not name.startswith(('T200-Drivers-ARM64-', 'Erhai-WoA-Drivers-Standard-')):
                continue
            need(asset['browser_download_url'] == driver_url(tag, name) and asset['state'] == 'uploaded' and
                 re.fullmatch(r'sha256:[a-f0-9]{64}', asset.get('digest') or ''), 'Unverified WoA driver release')
            assets.append((name, asset['digest'][7:]))
    packages = {}
    for name, digest in assets:
        t200 = re.fullmatch(r'T200-Drivers-ARM64-GPU([0-9]+)-Touch([0-9]+)[.]zip', name)
        if t200:
            options = zip(DRIVERS[1:], t200.groups())
        elif re.fullmatch(r'Erhai-WoA-Drivers-Standard-[0-9-]+[.]zip', name):
            options = [(DRIVERS[0], name.removeprefix('Erhai-WoA-Drivers-Standard-')[:-4])]
        else:
            continue
        url = driver_url(tag, name)
        for mode, version in options:
            need(mode not in packages, 'Ambiguous driver selection')
            packages[mode] = dict(tag=tag, version=version, url=url, sha=digest)
    need(packages, 'No compatible ARM64 drivers in this WoA release')
    return packages


def fetch_zip(folder, package, app):
    dest = folder / 'drivers.zip'

    def check(part):
        need(woa.sha(part) == package['sha'], 'Windows driver checksum mismatch')

    app.fetch_before_write(package['url'], dest, check)
    return dest


def extract_drivers(archive, folder, mode, version=None):
    selected = {'drivers-gpu': '11_qcom_gpu', 'drivers-touch': '03_erhai_touch'}.get(mode)
    prefix = ('T200-Drivers' if selected else 'Erhai-WoA-Drivers-Standard') + '/Drivers/'
    with zipfile.ZipFile(archive) as drivers:
        if mode in ('install', 'reinstall-windows'):
            folder.parent.mkdir(parents=True, exist_ok=True)
            for name in INSTALL_TOOLS:
                member = 'Erhai-WoA-Drivers-Standard/T200Pad/' + name
                need(member in drivers.namelist() and drivers.getinfo(member).file_size, 'Missing T200 component: ' + name)
                (folder.parent / name).write_bytes(drivers.read(member))
        for entry in drivers.infolist():
            if entry.is_dir() or not entry.filename.startswith(prefix):
                continue
            rel = Path(entry.filename[len(prefix):])
            need(rel.parts and not rel.is_absolute() and '..' not in rel.parts and '\\' not in str(rel),
                 'Invalid Windows driver path')
            if selected and rel.parts[0] != selected:
                continue
            target = folder / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as out:
                out.write(drivers.read(entry))
    versions = []
    for inf in sorted(folder.rglob('*.inf')):
        match = re.search(rb'(?im)^\s*DriverVer\s*=[^,\n]+,\s*(\d+(?:\.\d+){3})\s*$', inf.read_bytes().replace(b'\0', b''))
        need(match and re.fullmatch(r'[a-zA-Z0-9_]+[.]inf', inf.name), 'Invalid Windows INF')
        versions.append((inf.name, match[1].decode()))
    need(len(versions) == (1 if selected else 21), 'Wrong driver count')
    if selected:
        expected = 'qcom_gpu.inf' if mode == 'drivers-gpu' else 'erhai_touch.inf'
        need(versions[0][0] == expected and versions[0][1].split('.')[-1] == version, 'Unexpected T200 version')
    elif mode in ('install', 'reinstall-windows'):
        need(('qcom_gpu.inf', '26.12.26.225') in versions and ('erhai_touch.inf', '26.12.26.209') in versions,
             'Unexpected T200 install drivers')
    return versions


def check_source(source):
    # GitHub selection happens after this page. Verify the driver ZIP before erasing anything.
    try:
        source.ms = Microsoft(getattr(source, 'activity', None))
        source.loader = source.ms.member('loader')
    except (OSError, ValueError, ET.ParseError, http.client.HTTPException) as error:
        raise woa.MediaError('online', str(error)) from error
