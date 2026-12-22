"""DPAPI do usuário atual. Sem alternativa de gravação em texto aberto."""
import ctypes as c
from ctypes import wintypes as w


class Blob(c.Structure):
    _fields_ = [("size", w.DWORD), ("data", c.c_void_p)]


def _transformar(dados: bytes, proteger: bool) -> bytes:
    dll = c.WinDLL("crypt32", use_last_error=True)
    fn = dll.CryptProtectData if proteger else dll.CryptUnprotectData
    fn.argtypes = [c.POINTER(Blob), c.c_void_p, c.POINTER(Blob), c.c_void_p,
                   c.c_void_p, w.DWORD, c.POINTER(Blob)]
    fn.restype = w.BOOL
    liberar = c.WinDLL("kernel32").LocalFree
    liberar.argtypes = [c.c_void_p]
    liberar.restype = c.c_void_p
    buffer = c.create_string_buffer(dados)
    entrada = Blob(len(dados), c.addressof(buffer))
    saida = Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN, sem CRYPTPROTECT_LOCAL_MACHINE
        if not fn(c.byref(entrada), None, None, None, None, 1, c.byref(saida)):
            raise OSError("Falha no DPAPI. Reconecte usando a conta Windows de origem.")
        return c.string_at(saida.data, saida.size)
    finally:
        c.memset(entrada.data, 0, entrada.size)
        if saida.data:
            c.memset(saida.data, 0, saida.size)
            liberar(saida.data)


def proteger(texto: str) -> bytes:
    return _transformar(texto.encode("utf-8"), True)


def revelar(blob: bytes) -> str:
    return _transformar(blob, False).decode("utf-8")
