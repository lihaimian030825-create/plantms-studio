"""Bounded I/O and transparent NTFS compression; never rewrites document bytes."""
from __future__ import annotations

import ctypes
import hashlib
import os
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, Iterator


def digest_stream(handle: BinaryIO) -> str:
    handle.seek(0)
    digest = hashlib.sha256()
    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def _kernel():
    if os.name != "nt":
        raise OSError("此功能需要 Windows NTFS 文件系统")
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    kernel.CreateFileW.restype = w.HANDLE
    kernel.GetFileInformationByHandleEx.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
    kernel.GetFileInformationByHandleEx.restype = w.BOOL
    kernel.DeviceIoControl.argtypes = [w.HANDLE,w.DWORD,w.LPVOID,w.DWORD,w.LPVOID,w.DWORD,ctypes.POINTER(w.DWORD),w.LPVOID]
    kernel.DeviceIoControl.restype = w.BOOL
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.CloseHandle.restype = w.BOOL
    return kernel


@contextmanager
def locked_file(path: Path, *, writable: bool = False, allow_delete: bool = False) -> Iterator[BinaryIO]:
    """Allow other readers, reject concurrent writers, optionally allow rename."""
    if os.name != "nt":
        with path.open("r+b" if writable else "rb") as handle:
            yield handle
        return
    import msvcrt
    kernel = _kernel()
    native = kernel.CreateFileW(str(path), 0xC0000000 if writable else 0x80000000,
        1 | (4 if allow_delete else 0), None, 3, 0x00200000, None)
    if native == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(native, os.O_BINARY | (os.O_RDWR if writable else os.O_RDONLY))
    except BaseException:
        kernel.CloseHandle(native)
        raise
    with os.fdopen(fd, "r+b" if writable else "rb") as handle:
        yield handle


def allocated_stream(handle: BinaryIO) -> int:
    if os.name != "nt":
        value = os.fstat(handle.fileno())
        return getattr(value, "st_blocks", 0) * 512 or value.st_size
    import msvcrt
    class Standard(ctypes.Structure):
        _fields_ = [("allocation",ctypes.c_longlong),("eof",ctypes.c_longlong),
                    ("links",ctypes.c_ulong),("delete_pending",ctypes.c_ubyte),("directory",ctypes.c_ubyte)]
    value = Standard()
    if not _kernel().GetFileInformationByHandleEx(msvcrt.get_osfhandle(handle.fileno()),1,ctypes.byref(value),ctypes.sizeof(value)):
        raise ctypes.WinError(ctypes.get_last_error())
    return value.allocation


def allocated(path: Path) -> int:
    with locked_file(path, allow_delete=True) as handle:
        return allocated_stream(handle)


def allocation_snapshot_reader():
    """Metadata-only allocation reader for non-blocking, read-only inventories.

    Unlike mutation helpers this shares reads/writes/deletes and requests no
    file-data access. An inventory is a snapshot, not a cleanup authorization.
    Keep the native declarations alive once per scan, not once per file.
    """
    if os.name != "nt":
        def read_posix(path: Path) -> int:
            value = path.stat()
            return value.st_blocks * 512
        return read_posix
    kernel = _kernel()
    class Standard(ctypes.Structure):
        _fields_ = [("allocation",ctypes.c_longlong),("eof",ctypes.c_longlong),
                    ("links",ctypes.c_ulong),("delete_pending",ctypes.c_ubyte),("directory",ctypes.c_ubyte)]
    def read_windows(path: Path) -> int:
        native = kernel.CreateFileW(str(path),0,7,None,3,0x00200000,None)
        if native == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            value = Standard()
            if not kernel.GetFileInformationByHandleEx(native,1,ctypes.byref(value),ctypes.sizeof(value)):
                raise ctypes.WinError(ctypes.get_last_error())
            return value.allocation
        finally:
            kernel.CloseHandle(native)
    return read_windows


def replace_document_alias(temporary: Path, target: Path) -> None:
    if os.name != "nt":
        os.replace(temporary,target)
        return
    from ctypes import wintypes as w
    kernel = _kernel()
    kernel.SetFileInformationByHandle.argtypes = [w.HANDLE,ctypes.c_int,w.LPVOID,w.DWORD]
    kernel.SetFileInformationByHandle.restype = w.BOOL
    # POSIX replacement keeps the old, verified target handle alive until it is
    # closed, without granting any concurrent writer access to either document.
    native = kernel.CreateFileW(str(temporary),0x10000,5,None,3,0x00200000,None)
    if native == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    class Rename(ctypes.Structure):
        _fields_ = [("flags",w.DWORD),("root",w.HANDLE),("length",w.DWORD),("name",w.WCHAR*1)]
    encoded = str(target).encode('utf-16-le')
    offset = Rename.name.offset
    # The Win32 path conversion may inspect the terminating WCHAR even though
    # the underlying rename structure carries an explicit byte length.
    buffer = ctypes.create_string_buffer(max(ctypes.sizeof(Rename),offset+len(encoded)+2))
    info = ctypes.cast(buffer,ctypes.POINTER(Rename)).contents
    info.flags,info.root,info.length = 3,None,len(encoded)
    ctypes.memmove(ctypes.addressof(buffer)+offset,encoded,len(encoded))
    try:
        if not kernel.SetFileInformationByHandle(native,22,buffer,len(buffer)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(native)


def set_compression(handle: BinaryIO, enabled: bool) -> None:
    import msvcrt
    from ctypes import wintypes as w
    compression = ctypes.c_ushort(1 if enabled else 0)
    returned = w.DWORD()
    if not _kernel().DeviceIoControl(msvcrt.get_osfhandle(handle.fileno()),0x0009C040,
            ctypes.byref(compression),ctypes.sizeof(compression),None,0,ctypes.byref(returned),None):
        raise ctypes.WinError(ctypes.get_last_error())


def compression_enabled(handle: BinaryIO) -> bool:
    import msvcrt
    from ctypes import wintypes as w
    compression,returned = ctypes.c_ushort(),w.DWORD()
    if not _kernel().DeviceIoControl(msvcrt.get_osfhandle(handle.fileno()),0x0009003C,
            None,0,ctypes.byref(compression),ctypes.sizeof(compression),ctypes.byref(returned),None):
        raise ctypes.WinError(ctypes.get_last_error())
    return compression.value != 0


def compress_verified(path: Path, expected: tuple[int, int, int, int]) -> dict:
    with locked_file(path, writable=True) as handle:
        value = os.fstat(handle.fileno())
        if (value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns) != expected:
            raise ValueError("文件在预览后变化，已跳过")
        before_hash, before = digest_stream(handle), allocated_stream(handle)
        if compression_enabled(handle):
            return dict(sha256=before_hash,before_bytes=before,after_bytes=before,
                        saved_bytes=0,content_unchanged=True,already_compressed=True)
        set_compression(handle, True)
        after_hash = digest_stream(handle)
        if before_hash != after_hash:
            raise RuntimeError("文件内容校验不一致，必须停止存储整理")
        after = allocated_stream(handle)
        # An incompressible file must not consume more space after optimization.
        if after >= before:
            set_compression(handle, False)
            after = allocated_stream(handle)
        return dict(sha256=after_hash, before_bytes=before, after_bytes=after,
                    saved_bytes=max(0,before-after), content_unchanged=True)
