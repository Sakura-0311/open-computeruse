"""Minimal native macOS generic-password Keychain adapter.

Security.framework is called in-process. Password bytes never become command
arguments, shell strings, IPC stdout or diagnostics. No new Python dependency.
The native adapter distinguishes item absence from lock/permission/API failure.
"""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
import sys
from functools import lru_cache


class KeychainUnavailable(RuntimeError):
    """Fixed-message failure; never includes secret/account or native buffers."""


class NativeKeychain:
    _NOT_FOUND = -25300
    _DUPLICATE = -25299
    _UTF8 = 0x08000100
    _MAX_BYTES = 65536

    def __init__(self) -> None:
        if sys.platform != "darwin":
            raise KeychainUnavailable("keychain_unavailable")
        try:
            self.cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
            self.sec = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
            ptr = ctypes.c_void_p
            index = ctypes.c_long
            self.cf.CFStringCreateWithBytes.argtypes = [ptr, ptr, index, ctypes.c_uint32, ctypes.c_ubyte]
            self.cf.CFStringCreateWithBytes.restype = ptr
            self.cf.CFDataCreate.argtypes = [ptr, ptr, index]
            self.cf.CFDataCreate.restype = ptr
            self.cf.CFDictionaryCreateMutable.argtypes = [ptr, index, ptr, ptr]
            self.cf.CFDictionaryCreateMutable.restype = ptr
            self.cf.CFDictionarySetValue.argtypes = [ptr, ptr, ptr]
            self.cf.CFDictionarySetValue.restype = None
            self.cf.CFRelease.argtypes = [ptr]
            self.cf.CFRelease.restype = None
            self.cf.CFGetTypeID.argtypes = [ptr]
            self.cf.CFGetTypeID.restype = ctypes.c_ulong
            self.cf.CFDataGetTypeID.argtypes = []
            self.cf.CFDataGetTypeID.restype = ctypes.c_ulong
            self.cf.CFDataGetLength.argtypes = [ptr]
            self.cf.CFDataGetLength.restype = index
            self.cf.CFDataGetBytePtr.argtypes = [ptr]
            self.cf.CFDataGetBytePtr.restype = ptr
            self.sec.SecItemCopyMatching.argtypes = [ptr, ctypes.POINTER(ptr)]
            self.sec.SecItemCopyMatching.restype = ctypes.c_int32
            self.sec.SecItemAdd.argtypes = [ptr, ctypes.POINTER(ptr)]
            self.sec.SecItemAdd.restype = ctypes.c_int32
            self.sec.SecItemUpdate.argtypes = [ptr, ptr]
            self.sec.SecItemUpdate.restype = ctypes.c_int32
            self.keys = {name: ctypes.c_void_p.in_dll(self.sec, name).value for name in (
                "kSecClass", "kSecClassGenericPassword", "kSecAttrService", "kSecAttrAccount",
                "kSecValueData", "kSecReturnData", "kSecMatchLimit", "kSecMatchLimitOne",
                "kSecUseAuthenticationUI", "kSecUseAuthenticationUIFail",
            )}
            self.true = ctypes.c_void_p.in_dll(self.cf, "kCFBooleanTrue").value
            self.key_callbacks = ctypes.addressof(ctypes.c_byte.in_dll(self.cf, "kCFTypeDictionaryKeyCallBacks"))
            self.value_callbacks = ctypes.addressof(ctypes.c_byte.in_dll(self.cf, "kCFTypeDictionaryValueCallBacks"))
            if not all(self.keys.values()) or not self.true:
                raise KeychainUnavailable("keychain_unavailable")
        except (OSError, ValueError, AttributeError):
            raise KeychainUnavailable("keychain_unavailable") from None

    @contextmanager
    def _dictionary(self):
        result = self.cf.CFDictionaryCreateMutable(None, 0, self.key_callbacks, self.value_callbacks)
        if not result:
            raise KeychainUnavailable("keychain_unavailable")
        try:
            yield result
        finally:
            self.cf.CFRelease(result)

    @contextmanager
    def _string(self, value: str):
        data = value.encode("utf-8")
        result = self.cf.CFStringCreateWithBytes(None, data, len(data), self._UTF8, 0)
        if not result:
            raise KeychainUnavailable("keychain_unavailable")
        try:
            yield result
        finally:
            self.cf.CFRelease(result)

    @contextmanager
    def _data(self, payload: bytes):
        if not 0 < len(payload) <= self._MAX_BYTES:
            raise KeychainUnavailable("keychain_unavailable")
        # CFData copies its input; zero this owned scratch buffer immediately.
        buffer = (ctypes.c_ubyte * len(payload)).from_buffer_copy(payload)
        try:
            result = self.cf.CFDataCreate(None, ctypes.cast(buffer, ctypes.c_void_p), len(payload))
        finally:
            ctypes.memset(ctypes.addressof(buffer), 0, len(payload))
        if not result:
            raise KeychainUnavailable("keychain_unavailable")
        try:
            yield result
        finally:
            self.cf.CFRelease(result)

    def _set(self, dictionary, key, value):
        self.cf.CFDictionarySetValue(dictionary, self.keys[key], value)

    @contextmanager
    def _query(self, service: str, account: str):
        with self._dictionary() as query, self._string(service) as svc, self._string(account) as acc:
            self._set(query, "kSecClass", self.keys["kSecClassGenericPassword"])
            self._set(query, "kSecAttrService", svc)
            self._set(query, "kSecAttrAccount", acc)
            # Never prompt/unlock as a side effect of reading an authorization
            # header or mutating a token. A locked/unavailable item fails closed.
            self._set(query, "kSecUseAuthenticationUI", self.keys["kSecUseAuthenticationUIFail"])
            yield query

    def read(self, service: str, account: str) -> bytes | None:
        with self._query(service, account) as query:
            self._set(query, "kSecReturnData", self.true)
            self._set(query, "kSecMatchLimit", self.keys["kSecMatchLimitOne"])
            result = ctypes.c_void_p()
            status = self.sec.SecItemCopyMatching(query, ctypes.byref(result))
            try:
                if status == self._NOT_FOUND:
                    return None
                if status != 0 or not result.value or self.cf.CFGetTypeID(result) != self.cf.CFDataGetTypeID():
                    raise KeychainUnavailable("keychain_unavailable")
                length = self.cf.CFDataGetLength(result)
                pointer = self.cf.CFDataGetBytePtr(result)
                if not 0 < length <= self._MAX_BYTES or not pointer:
                    raise KeychainUnavailable("keychain_unavailable")
                return ctypes.string_at(pointer, length)
            finally:
                if result.value:
                    self.cf.CFRelease(result)

    def write(self, service: str, account: str, payload: bytes) -> None:
        with self._query(service, account) as query, self._dictionary() as changes, self._data(payload) as data:
            self._set(changes, "kSecValueData", data)
            status = self.sec.SecItemUpdate(query, changes)
            if status == self._NOT_FOUND:
                # Add an exact account; if a concurrent issuer created it,
                # retry the same update once. The caller independently locks
                # and verifies the complete readback before activation.
                with self._query(service, account) as attrs:
                    self._set(attrs, "kSecValueData", data)
                    status = self.sec.SecItemAdd(attrs, None)
                if status == self._DUPLICATE:
                    status = self.sec.SecItemUpdate(query, changes)
            if status != 0:
                raise KeychainUnavailable("keychain_unavailable")


@lru_cache(maxsize=1)
def native_keychain() -> NativeKeychain:
    return NativeKeychain()
