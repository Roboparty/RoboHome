"""Scan release files and compressed contents without printing sensitive matches."""
from __future__ import annotations

import argparse
import gzip
import io
import ipaddress
import json
from pathlib import Path
import re
import struct
import subprocess
import tokenize
import zipfile
import zlib


PATTERNS = {
    'machine_path': re.compile(r'''(?<![\w./:])/(?:Users|home|mnt|data|opt|var|tmp|path/to)/[^\s"'`<>),;\]}]+'''),
    'private_infrastructure': re.compile(r'(?i)\b(?:[a-z0-9-]+\.)*(?:sslip|nip)\.io\b'),
    'credential': re.compile(r'-----BEGIN (?:OPENSSH |RSA |EC )?PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{30,}\b|\bsk-[A-Za-z0-9_-]{20,}\b'),
    'release_process': re.compile(r'(?i)private' + r'\s+branch|before[^\n]{0,40}public' + r'\s+release|rejected' + r'\s+by\s+user|内部' + r'服务器|未' + r'推送|已合入\s*live'),
}
EMAIL = re.compile(r'\b[A-Za-z0-9_.+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b')
IPV4 = re.compile(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])')
EXAMPLE_DOMAINS = {'example.com', 'example.org', 'example.net', 'test.invalid'}
# Python 3.12+ tokenizes f-strings (and 3.14+ t-strings) into separate parts; check their text too.
TEXT_TOKENS = {tokenize.STRING, tokenize.COMMENT} | {
    getattr(tokenize, name) for name in ('FSTRING_MIDDLE', 'TSTRING_MIDDLE') if hasattr(tokenize, name)}


def _inspect_text(name: str, text: str) -> list[dict]:
    findings = []
    for number, line in enumerate(text.splitlines(), 1):
        categories = set()
        for category, pattern in PATTERNS.items():
            # URL paths belong to their public host, not the deployment machine.
            candidate = re.sub(r'https?://[^\s<>"\']+', '', line) if category == 'machine_path' else line
            if pattern.search(candidate):
                categories.add(category)
        for match in EMAIL.finditer(line):
            domain = match.group(1).lower()
            if domain not in EXAMPLE_DOMAINS and not domain.endswith('.noreply.github.com'):
                categories.add('email')
        for match in IPV4.finditer(line):
            try:
                address = ipaddress.ip_address(match.group())
            except ValueError:
                continue
            if not address.is_loopback and not address.is_unspecified:
                categories.add('network_address')
        findings.extend({'file': name, 'line': number, 'category': category}
                        for category in sorted(categories))
    return findings


def inspect_bytes(name: str, data: bytes, _depth: int = 0) -> list[dict]:
    """Inspect nested archives, with a depth limit for malformed input."""
    if _depth > 8:
        return [{'file': name, 'line': 0, 'category': 'archive_depth'}]
    try:
        if data.startswith(b'\x1f\x8b'):
            return inspect_bytes(name + '::gzip', gzip.decompress(data), _depth + 1)
        if data.startswith(b'PK\x03\x04'):
            rows = []
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for member in archive.infolist():
                    if not member.is_dir():
                        rows.extend(inspect_bytes(name + '::' + member.filename,
                                                  archive.read(member), _depth + 1))
            return rows
    except (OSError, EOFError, zipfile.BadZipFile):
        return [{'file': name, 'line': 0, 'category': 'unreadable_archive'}]
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return _inspect_png(name, data)
    if data.startswith(b'\xff\xd8'):
        return _inspect_jpeg(name, data)
    text = data.decode('utf-8', errors='ignore')
    if name.endswith('.py'):
        rows = []
        try:
            for token in tokenize.generate_tokens(io.StringIO(text).readline):
                if token.type in TEXT_TOKENS:
                    for row in _inspect_text(name, token.string):
                        row['line'] += token.start[0] - 1
                        rows.append(row)
        except (tokenize.TokenError, IndentationError):
            return _inspect_text(name, text)
        return rows
    return _inspect_text(name, text)


def _inspect_png(name: str, data: bytes) -> list[dict]:
    rows, offset = [], 8
    while offset + 12 <= len(data):
        length = struct.unpack_from('>I', data, offset)[0]
        kind = data[offset + 4:offset + 8]
        payload = data[offset + 8:offset + 8 + length]
        offset += length + 12
        try:
            if kind == b'zTXt':
                keyword, compressed = payload.split(b'\0', 1)
                payload = keyword + b'\n' + zlib.decompress(compressed[1:])
            elif kind == b'iTXt':
                keyword, content = payload.split(b'\0', 1)
                compressed, method, rest = content[0], content[1], content[2:]
                language, translated, content = rest.split(b'\0', 2)
                payload = b'\n'.join((keyword, language, translated,
                            zlib.decompress(content) if compressed else content))
            elif kind not in (b'tEXt', b'eXIf'):
                continue
        except (ValueError, IndexError, zlib.error):
            rows.append({'file': name, 'line': 0, 'category': 'unreadable_metadata'})
            continue
        rows.extend(_inspect_text(name, payload.decode('utf-8', errors='ignore')))
    return rows


def _inspect_jpeg(name: str, data: bytes) -> list[dict]:
    rows, offset = [], 2
    while offset + 4 <= len(data) and data[offset] == 255:
        marker = data[offset + 1]
        if marker in (0xDA, 0xD9):
            break
        if marker == 0xFF:
            offset += 1
            continue
        length = struct.unpack_from('>H', data, offset + 2)[0]
        if length < 2:
            break
        if marker in (0xE1, 0xED, 0xFE):
            payload = data[offset + 4:offset + 2 + length]
            rows.extend(_inspect_text(name, payload.decode('utf-8', errors='ignore')))
        offset += length + 2
    return rows


def scan(root: Path) -> dict:
    files = subprocess.check_output(
        ['git', '-C', str(root), 'ls-files', '-z', '--cached', '--others', '--exclude-standard'])
    findings = []
    count = 0
    for name in sorted(set(files.decode().split('\0')) - {''}):
        path = root / name
        if path.is_file():
            count += 1
            findings.extend(inspect_bytes(name, path.read_bytes()))
    return {'passed': not findings, 'checked_files': count, 'findings': findings}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args(argv)
    result = scan(args.root.resolve())
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
