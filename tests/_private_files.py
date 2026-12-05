"""Checks that a credential file is private to its owner, on POSIX and on Windows.

POSIX: the mode is exactly 0o600. Windows has no mode bits (every file reads back as 0o666), so the
check reads the file's access-control list instead: no access is granted to a group of other users.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

# Groups whose access would let other people on the computer read the file.
BROAD_SIDS = {
    "S-1-1-0": "Everyone",
    "S-1-5-7": "Anonymous",
    "S-1-5-4": "Interactive users",
    "S-1-5-11": "Authenticated Users",
    "S-1-5-32-545": "Users",
    "S-1-5-32-546": "Guests",
}
_ACCESS_ALLOWED = 0          # ACCESS_ALLOWED_ACE_TYPE
_SID_OFFSET = 8              # ACE header (4 bytes) + access mask (4 bytes)


def _win_api():
    import ctypes
    from ctypes import wintypes

    advapi, kernel = ctypes.WinDLL("advapi32"), ctypes.WinDLL("kernel32")
    out = ctypes.POINTER(ctypes.c_void_p)
    advapi.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD,
                                             out, out, out, out, out]
    advapi.GetAclInformation.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_int]
    advapi.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, out]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, out]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    return ctypes, advapi, kernel


def _sid_string(ctypes, advapi, kernel, sid) -> str:
    text = ctypes.c_void_p()
    if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(text)):
        raise ctypes.WinError()
    try:
        return ctypes.wstring_at(text.value)
    finally:
        kernel.LocalFree(text)


def _allowed_sids(ctypes, advapi, kernel, dacl) -> set[str]:
    """The SIDs that the access-allowed entries of a DACL grant access to."""
    class AclSize(ctypes.Structure):
        _fields_ = [("count", ctypes.c_uint32), ("used", ctypes.c_uint32), ("free", ctypes.c_uint32)]

    size = AclSize()
    if not advapi.GetAclInformation(dacl, ctypes.byref(size), ctypes.sizeof(size), 2):   # AclSizeInformation
        raise ctypes.WinError()
    sids = set()
    for index in range(size.count):
        ace = ctypes.c_void_p()
        if not advapi.GetAce(dacl, index, ctypes.byref(ace)):
            raise ctypes.WinError()
        if ctypes.c_ubyte.from_address(ace.value).value == _ACCESS_ALLOWED:
            sids.add(_sid_string(ctypes, advapi, kernel, ace.value + _SID_OFFSET))
    return sids


def windows_allowed_sids(path: Path) -> set[str]:
    """Every SID the file's DACL grants access to; a missing (NULL) DACL grants Everyone."""
    ctypes, advapi, kernel = _win_api()
    dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p()
    error = advapi.GetNamedSecurityInfoW(str(path), 1, 4, None, None,   # SE_FILE_OBJECT, DACL_SECURITY_INFORMATION
                                         ctypes.byref(dacl), None, ctypes.byref(descriptor))
    if error:
        raise OSError(error, "GetNamedSecurityInfoW failed", str(path))
    try:
        return _allowed_sids(ctypes, advapi, kernel, dacl) if dacl.value else {"S-1-1-0"}
    finally:
        kernel.LocalFree(descriptor)


def assert_owner_only(path: Path) -> None:
    """The file is private: mode 0o600 on POSIX; on Windows, no access for a group of other users."""
    if os.name != "nt":
        assert stat.S_IMODE(Path(path).stat().st_mode) == 0o600
        return
    shared = {BROAD_SIDS[sid] for sid in windows_allowed_sids(path) & BROAD_SIDS.keys()}
    assert not shared, f"{path} is readable by {sorted(shared)}"
