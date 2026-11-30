from __future__ import annotations

import os
from typing import TextIO

if os.name == "nt":
    import msvcrt
else:
    import fcntl


def _prepare_windows_byte(handle: TextIO) -> None:
    handle.seek(0)
    if not handle.read(1):
        handle.seek(0)
        handle.write("\0")
        handle.flush()
    handle.seek(0)


def lock_file(handle: TextIO, *, blocking: bool = True) -> bool:
    """Lock the first byte of a file; return false for a busy non-blocking lock."""
    if os.name == "nt":
        try:
            _prepare_windows_byte(handle)
        except OSError:
            if not blocking:
                return False
            raise
        mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
        try:
            msvcrt.locking(handle.fileno(), mode, 1)
        except OSError:
            if not blocking:
                return False
            raise
        return True
    flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)  # type: ignore[attr-defined]
    try:
        fcntl.flock(handle.fileno(), flags)  # type: ignore[attr-defined]
    except BlockingIOError:
        return False
    return True


def unlock_file(handle: TextIO) -> None:
    if os.name == "nt":
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)  # type: ignore[attr-defined]
