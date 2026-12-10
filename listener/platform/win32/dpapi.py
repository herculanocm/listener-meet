"""Proteção de segredos no Windows via DPAPI (`CryptProtectData` / `CryptUnprotectData`, F6.18, CP10)."""
from __future__ import annotations

import base64
import ctypes
import sys
from ctypes import wintypes

DPAPI_PREFIX = "dpapi:"
CRYPTPROTECT_UI_FORBIDDEN = 0x1


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def dpapi_available() -> bool:
    return sys.platform == "win32"


def _win32_crypt(fn_name: str, data: bytes) -> bytes:
    if sys.platform != "win32":
        raise OSError("DPAPI só existe no Windows")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel32.LocalFree.restype = ctypes.c_void_p

    fn = getattr(crypt32, fn_name)
    if fn_name == "CryptProtectData":
        fn.argtypes = (
            ctypes.POINTER(_DataBlob), wintypes.LPCWSTR, ctypes.POINTER(_DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
        )
    else:
        fn.argtypes = (
            ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
        )
    fn.restype = wintypes.BOOL

    raw_buf = (ctypes.c_byte * len(data)).from_buffer_copy(data) if data else (ctypes.c_byte * 1)()
    in_blob = _DataBlob(len(data), raw_buf)
    out_blob = _DataBlob()
    ok = fn(ctypes.byref(in_blob), None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob))
    if not ok:
        err = ctypes.get_last_error()
        raise OSError(f"{fn_name} falhou (erro {err})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def protect_text(plaintext: str) -> str:
    """Cifra texto no escopo do usuário Windows atual devolvendo `dpapi:<base64>`."""
    if not plaintext:
        return ""
    cipher = _win32_crypt("CryptProtectData", plaintext.encode("utf-8"))
    return DPAPI_PREFIX + base64.b64encode(cipher).decode("ascii")


def unprotect_text(stored: str) -> str:
    """Decifra valor `dpapi:<base64>` no Windows; rejeita payload inválido ou plataforma sem DPAPI."""
    if not stored:
        return ""
    if not stored.startswith(DPAPI_PREFIX):
        raise ValueError("formato de token protegido inválido")
    if not dpapi_available():
        raise ValueError("token protegido indisponível neste sistema")
    try:
        cipher = base64.b64decode(stored.removeprefix(DPAPI_PREFIX), validate=True)
        plain = _win32_crypt("CryptUnprotectData", cipher)
        return plain.decode("utf-8")
    except Exception as e:
        raise ValueError("não foi possível decifrar o token armazenado") from e
