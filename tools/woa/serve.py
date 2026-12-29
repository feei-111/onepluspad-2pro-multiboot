#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Serve the installer and catalogued media over direct USB or a trusted LAN."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import runpy
from pathlib import Path
import sys
import time
import urllib.parse

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
import woa
import media_usb
from transport import Serial
from layout import need

PREBUILT = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'build-support/prebuilt.py'))


def files(private):
    release = private / 'release'
    manifest = json.loads((release / 'release.json').read_text())
    paths = {}
    for name, expected in manifest['media'].items():
        source = private / 'media' / name
        need(woa.describe(source) == expected, 'Media does not match installer: ' + name)
        paths['/' + name] = source, expected['chunks'][0]
    sums = (release / PREBUILT['SUMS_NAME']).read_text().splitlines()
    checksums = {line.split()[1]: line.split()[0] for line in sums if line.strip()}
    for name in ('installer.img', *PREBUILT['ARCHIVE_NAMES'].values()):
        path = release / name
        digest = woa.sha(path)
        need(digest == checksums.get(name), 'Release checksum mismatch: ' + name)
        paths['/' + name] = path, digest
    return paths


class Handler(BaseHTTPRequestHandler):
    def send_file(self, headers_only):
        if self.path not in self.server.files:
            self.send_error(404)
            return
        path, digest = self.server.files[self.path]
        with path.open('rb') as src:
            size = path.stat().st_size
            first, end = 0, size
            value = self.headers.get('Range')
            if value:
                unit, _, limits = value.partition('=')
                start, _, stop = limits.partition('-')
                if unit != 'bytes' or not start.isdecimal() or (stop and not stop.isdecimal()):
                    self.send_error(416)
                    return
                first, end = int(start), min(size, int(stop)+1 if stop else size)
                if first >= end:
                    self.send_error(416)
                    return
            self.send_response(206 if value else 200)
            self.send_header('X-Erhai-Content', digest)
            self.send_header('Content-Type', 'application/octet-stream')
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Content-Length', str(end-first))
            if value:
                self.send_header('Content-Range', f'bytes {first}-{end-1}/{size}')
            self.end_headers()
            if not headers_only:
                self.connection.sendfile(src, first, end-first)

    def do_GET(self):
        self.send_file(False)

    def do_HEAD(self):
        self.send_file(True)


def send_usb(port, paths):
    port.write(media_usb.HELLO + b'\n', time.monotonic() + 10)
    deadline = time.monotonic() + 15
    while port.line(deadline) != media_usb.HELLO + b' READY':
        pass
    print('USB media ready. Keep the cable connected until restart.', flush=True)
    while True:
        request = port.line(time.monotonic() + 7200).decode('ascii')
        method, name = request.split(' ', 1)
        if method not in ('HEAD', 'GET') or name not in paths:
            port.write(b'-1 missing\n', time.monotonic() + 15)
            continue
        path, digest = paths[name]
        with path.open('rb') as source:
            size = path.stat().st_size
            port.write(f'{size} {digest}\n'.encode(), time.monotonic() + 15)
            if method == 'GET':
                print('USB', name, size, flush=True)
                while data := source.read(1 << 20):
                    port.write(data, time.monotonic() + 120)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('private', type=Path)
    parser.add_argument('--serial', help='Use the named installer ACM device instead of a LAN listener')
    args = parser.parse_args()
    paths = files(args.private)
    if args.serial:
        port = Serial(serial=args.serial, timeout=300)
        try:
            send_usb(port, paths)
        finally:
            port.close()
        return
    address = urllib.parse.urlparse(json.loads((args.private / 'release/release.json').read_text())['base'])
    need(address.scheme == 'http' and not address.path and address.hostname and address.port, 'Expected LAN host and port')
    with ThreadingHTTPServer((address.hostname, address.port), Handler) as server:
        server.files = paths
        print('Serving', len(paths), 'verified files at', address.netloc, flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
