"""The keys of the connected systems. They stay on this computer, beside the database connection, and are never in the database, in a backup, in the history or in an answer.
On Windows only the person who runs the program can open them. Elsewhere the file belongs to that person alone."""
import json, os
from uuid import UUID

from . import config


class NoKey(ValueError):
    pass


def _place(i):
    return config.FILE.parent / "keys" / str(UUID(str(i)))


def _windows(data, name):
    """The protection of Windows itself, tied to the person who is signed in."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("n", wintypes.DWORD), ("p", ctypes.POINTER(ctypes.c_char))]
    keep = ctypes.create_string_buffer(data, len(data))
    given, made = Blob(len(data), ctypes.cast(keep, ctypes.POINTER(ctypes.c_char))), Blob()
    if not getattr(ctypes.windll.crypt32, name)(ctypes.byref(given), None, None, None, None, 1, ctypes.byref(made)):
        raise NoKey("The key of this connection cannot be opened here. Write it again.")
    try:
        return ctypes.string_at(made.p, made.n)
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(ctypes.cast(made.p, ctypes.c_void_p))


def save(i, key):
    """key: a small dictionary of texts."""
    path, data = _place(i), json.dumps(key).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        data = _windows(data, "CryptProtectData")
    part = path.with_suffix(".part")
    part.unlink(missing_ok=True)
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as f:
        f.write(data)
    os.replace(part, path)


def load(i):
    try:
        data = _place(i).read_bytes()
    except FileNotFoundError:
        raise NoKey("The key of this connection is not on this computer. Write it again.") from None
    return json.loads(_windows(data, "CryptUnprotectData") if os.name == "nt" else data)


def there(i):
    return _place(i).exists()


def remove(i):
    _place(i).unlink(missing_ok=True)
