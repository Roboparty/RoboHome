"""Publication checks include compressed fixtures and redact matched values."""
import gzip
import importlib.util
import os
from pathlib import Path
import struct
import zlib


def checker():
    path = Path(__file__).resolve().parents[1] / 'tools/release/check_public_release.py'
    spec = importlib.util.spec_from_file_location('release_check', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_compressed_fixture_cannot_hide_machine_locations():
    location = os.sep + os.sep.join(('mnt', 'storage', 'scene.json'))
    rows = checker().inspect_bytes('fixture.json.gz', gzip.compress(location.encode()))
    assert any(row['category'] == 'machine_path' for row in rows)
    assert all(location not in str(row) for row in rows)


def test_formatted_string_text_is_checked():
    location = '/'.join(('', 'home', 'someone', 'data'))
    text = "path = f'" + location + "/{name}.json'\n"
    rows = checker().inspect_bytes('tool.py', text.encode())
    assert any(row['category'] == 'machine_path' for row in rows)
    assert all(location not in str(row) for row in rows)


def test_public_urls_and_configured_roots_are_accepted():
    text = 'https://example.org/data/catalog.json ${RHG_LIBRARY_ROOT}/models/item.glb'
    assert checker().inspect_bytes('example.md', text.encode()) == []


def test_private_network_alias_and_credential_are_rejected():
    host = '.'.join(('192-0-2-8', 'sslip', 'io'))
    secret = 'gh' + 'p_' + 'a' * 36
    rows = checker().inspect_bytes('settings.json', (host + '\n' + secret).encode())
    assert {row['category'] for row in rows} >= {'private_infrastructure', 'credential'}
    assert all(secret not in str(row) for row in rows)


def test_archived_development_narrative_is_rejected():
    text = 'This private' + ' branch is ready.'
    assert any(row['category'] == 'release_process' for row in
               checker().inspect_bytes('guide.md', text.encode()))


def test_matrix_multiplication_and_compressed_pixels_are_not_metadata():
    text = 'result = matrix' + '@' + 'point.co\n'
    assert checker().inspect_bytes('geometry.py', text.encode()) == []
    noise = b'a' * 16 + b'@' + b'example.bad'
    chunk = struct.pack('>I', len(noise)) + b'IDAT' + noise + b'\0' * 4
    assert checker().inspect_bytes('image.png', b'\x89PNG\r\n\x1a\n' + chunk) == []


def test_image_metadata_is_checked_even_when_compressed():
    data = b'Comment\0\0' + zlib.compress(b'person' + b'@' + b'private.example')
    chunk = struct.pack('>I', len(data)) + b'zTXt' + data + b'\0' * 4
    rows = checker().inspect_bytes('image.png', b'\x89PNG\r\n\x1a\n' + chunk)
    assert any(row['category'] == 'email' for row in rows)
    # A normal uncompressed textual metadata entry must also be checked.
    text = b'Author\0' + b'person' + b'@' + b'private.example'
    chunk2 = struct.pack('>I', len(text)) + b'tEXt' + text + b'\0' * 4
    rows = checker().inspect_bytes('image.png', b'\x89PNG\r\n\x1a\n' + chunk2)
    assert any(row['category'] == 'email' for row in rows)
