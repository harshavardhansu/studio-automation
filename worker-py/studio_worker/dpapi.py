"""Protects the worker secret at rest (ADR-0007): encrypted by Windows (DPAPI) for the current
Windows account, so a copied settings file is useless elsewhere. Other systems have nothing like it that works
without somebody signed in; there only the worker's own user may read the file (``config``)."""

import base64
import sys

PROTECTION = "dpapi-current-user" if sys.platform == "win32" else "file-rights"

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _UI_FORBIDDEN = 1

    def _call(function: str, data: bytes) -> bytes:
        source = _Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)),
                                              ctypes.POINTER(ctypes.c_char)))
        target = _Blob()
        if not getattr(_crypt32, function)(ctypes.byref(source), None, None, None, None, _UI_FORBIDDEN,
                                           ctypes.byref(target)):
            raise OSError(f"Windows could not protect or read the worker secret (error {ctypes.get_last_error()}). "
                          "It can only be read by the Windows account that registered the worker.")
        try:
            return ctypes.string_at(target.data, target.size)
        finally:
            _kernel32.LocalFree(ctypes.cast(target.data, ctypes.c_void_p))
else:
    def _call(function: str, data: bytes) -> bytes:
        return data


def protect(secret: str) -> str:
    return base64.b64encode(_call("CryptProtectData", secret.encode())).decode()


def unprotect(protected: str) -> str:
    return _call("CryptUnprotectData", base64.b64decode(protected)).decode()
