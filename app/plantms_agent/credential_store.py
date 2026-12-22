from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from dataclasses import dataclass


CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168
OPENAI_CREDENTIAL_TARGET = "PlantMS Studio/OpenAI API Key"


class CredentialStoreError(RuntimeError):
    pass


class _CREDENTIAL_ATTRIBUTEW(ctypes.Structure):
    _fields_ = [
        ("Keyword", wintypes.LPWSTR),
        ("Flags", wintypes.DWORD),
        ("ValueSize", wintypes.DWORD),
        ("Value", ctypes.POINTER(wintypes.BYTE)),
    ]


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(wintypes.BYTE)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.POINTER(_CREDENTIAL_ATTRIBUTEW)),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


_PCREDENTIALW = ctypes.POINTER(_CREDENTIALW)


@dataclass(frozen=True)
class CredentialStatus:
    configured: bool
    source: str


class OpenAICredentialStore:
    """Read OpenAI credentials without ever placing them in PlantMS config files."""

    def get(self) -> tuple[str, str]:
        for env_name in ("PLANTMS_OPENAI_API_KEY", "OPENAI_API_KEY"):
            value = os.environ.get(env_name, "").strip()
            if value:
                return value, env_name
        value = self._read_windows_credential()
        return (value, "Windows Credential Manager") if value else ("", "not configured")

    def status(self) -> CredentialStatus:
        value, source = self.get()
        return CredentialStatus(bool(value), source)

    def save(self, secret: str) -> None:
        value = secret.strip()
        if not value:
            raise ValueError("OpenAI API key cannot be empty")
        if any(character.isspace() for character in value):
            raise ValueError("OpenAI API key cannot contain spaces or line breaks")
        if not value.startswith("sk-") or len(value) < 20:
            raise ValueError("OpenAI API key format is invalid")
        advapi32 = self._advapi32()
        blob = value.encode("utf-8")
        blob_buffer = (wintypes.BYTE * len(blob)).from_buffer_copy(blob)
        credential = _CREDENTIALW()
        credential.Type = CRED_TYPE_GENERIC
        credential.TargetName = OPENAI_CREDENTIAL_TARGET
        credential.CredentialBlobSize = len(blob)
        credential.CredentialBlob = ctypes.cast(blob_buffer, ctypes.POINTER(wintypes.BYTE))
        credential.Persist = CRED_PERSIST_LOCAL_MACHINE
        credential.UserName = "PlantMS Studio"
        if not advapi32.CredWriteW(ctypes.byref(credential), 0):
            raise CredentialStoreError(f"CredWriteW failed with Windows error {ctypes.get_last_error()}")

    def delete(self) -> None:
        advapi32 = self._advapi32()
        if advapi32.CredDeleteW(OPENAI_CREDENTIAL_TARGET, CRED_TYPE_GENERIC, 0):
            return
        error = ctypes.get_last_error()
        if error != ERROR_NOT_FOUND:
            raise CredentialStoreError(f"CredDeleteW failed with Windows error {error}")

    def _read_windows_credential(self) -> str:
        if os.name != "nt":
            return ""
        advapi32 = self._advapi32()
        pointer = _PCREDENTIALW()
        if not advapi32.CredReadW(OPENAI_CREDENTIAL_TARGET, CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
            error = ctypes.get_last_error()
            if error == ERROR_NOT_FOUND:
                return ""
            raise CredentialStoreError(f"CredReadW failed with Windows error {error}")
        try:
            credential = pointer.contents
            raw = ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize)
            return raw.decode("utf-8")
        finally:
            advapi32.CredFree(pointer)

    @staticmethod
    def _advapi32() -> ctypes.WinDLL:
        if os.name != "nt":
            raise CredentialStoreError("Windows Credential Manager is only available on Windows")
        library = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
        library.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wintypes.DWORD]
        library.CredWriteW.restype = wintypes.BOOL
        library.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_PCREDENTIALW)]
        library.CredReadW.restype = wintypes.BOOL
        library.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        library.CredDeleteW.restype = wintypes.BOOL
        library.CredFree.argtypes = [ctypes.c_void_p]
        library.CredFree.restype = None
        return library
