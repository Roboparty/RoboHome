from __future__ import annotations


def is_sha256_fingerprint(value: object) -> bool:
    text = str(value or "").strip().lower()
    if len(text) != 64:
        return False
    return all(ch in "0123456789abcdef" for ch in text)


def sha256_matches_or_unverifiable(expected: object, actual_sha256: str) -> bool:
    expected_text = str(expected or "").strip().lower()
    if not is_sha256_fingerprint(expected_text):
        return True
    return expected_text == str(actual_sha256 or "").strip().lower()
