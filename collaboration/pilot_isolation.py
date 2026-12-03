"""Windows AppContainer execution for one explicitly registered pilot command.

Only new managed pilot directories receive ACLs. This is not the legacy Job
Object boundary: the lowbox token enforces file and network access separately.
One uniquely named temporary AppContainer profile is created through the official
Windows API and removed after the owned tree exits. No user account, global ACL,
network exemption, or change to the installed Python runtime is made.
"""

from __future__ import annotations

import ctypes
import datetime as dt
import fnmatch
import hashlib
import io
import json
import os
import queue
import shutil
import stat
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from model_committee_patch import native_io_path as _io

from .worker_runtime import process_identity, recorded_process_check


class IsolationUnavailable(RuntimeError):
    """Required native protection was not established; never run uncontained."""


_RUNTIME_BINARIES = ("python.exe", "python311.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll")
_RUNTIME_EXCLUDED = ("site-packages", "__pycache__", "*.pyc", "test", "tests", "tkinter", "turtledemo", "idlelib", "ensurepip")
_TRUSTED_HASHES = {}
_TRUSTED_HASH_LOCK = threading.RLock()


def trusted_runtime_manifest():
    """Derive authority from installed host inputs, never a cached self-report.

    Every call enumerates the exact registered host file set. Byte hashes are
    reused only while that trusted input's size, mtime and ctime are unchanged.
    """
    if sys.version_info[:2] != (3, 11):
        raise IsolationUnavailable("This pilot registers the current Python 3.11 runtime only.")
    source = Path(sys.executable).resolve().parent
    inputs = {}
    for name in _RUNTIME_BINARIES:
        if _io(source / name).is_file():
            inputs[name] = source / name
    if not {"python.exe", "python311.dll"} <= set(inputs):
        raise IsolationUnavailable("The trusted Python 3.11 executable and DLL are unavailable.")

    def walk_failed(error):
        raise IsolationUnavailable("Cannot enumerate the trusted Python runtime.") from error

    for folder in ("Lib", "DLLs"):
        if not _io(source / folder).is_dir():
            raise IsolationUnavailable("The trusted Python standard-library input is unavailable.")
        for parent, directories, filenames in os.walk(_io(source / folder), followlinks=False, onerror=walk_failed):
            directories[:] = [name for name in directories if not any(fnmatch.fnmatchcase(name, pattern) for pattern in _RUNTIME_EXCLUDED)]
            for name in directories + filenames:
                if any(fnmatch.fnmatchcase(name, pattern) for pattern in _RUNTIME_EXCLUDED):
                    continue
                path = _logical(Path(parent) / name)
                info = _io(path).lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                    raise IsolationUnavailable("Trusted runtime inputs cannot include links or reparse points.")
                if name in filenames:
                    if not stat.S_ISREG(info.st_mode):
                        raise IsolationUnavailable("Trusted runtime input is not a regular file.")
                    inputs[path.relative_to(source).as_posix()] = path
    records = {}
    with _TRUSTED_HASH_LOCK:
        for relative, path in sorted(inputs.items()):
            info = _io(path).stat()
            signature = (info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            previous = _TRUSTED_HASHES.get(str(path))
            if previous and previous[0] == signature:
                digest = previous[1]
            else:
                digest = _hash(path)
                after = _io(path).stat()
                if signature != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                    raise IsolationUnavailable("Trusted runtime changed during byte verification.")
                _TRUSTED_HASHES[str(path)] = (signature, digest)
            records[relative] = digest
    return {"schema": "phoenix_pilot_runtime_v1", "python_version": sys.version,
            "source_binary_hashes": {name: records[name] for name in _RUNTIME_BINARIES if name in records},
            "files": records}


def trusted_runtime_fingerprint():
    return hashlib.sha256(json.dumps(trusted_runtime_manifest(), sort_keys=True).encode()).hexdigest()


def expected_resource_limits():
    return {"process_memory_bytes": 134217728, "job_memory_bytes": 268435456,
            "active_process_limit": 4, "native_verified": True}


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _hash(path):
    value = hashlib.sha256()
    with _io(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1048576), b""):
            value.update(block)
    return value.hexdigest()


def _write_journal(path, value):
    temporary = path.with_name(".intent-" + uuid.uuid4().hex + ".tmp")
    try:
        with _io(temporary).open("x", encoding="utf-8") as stream:
            json.dump(value, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(_io(temporary), _io(path))
    finally:
        if _io(temporary).exists():
            _io(temporary).unlink()


def _logical(path):
    value = str(path)
    if value.startswith("\\\\?\\UNC\\"):
        value = "\\\\" + value[8:]
    elif value.startswith("\\\\?\\"):
        value = value[4:]
    return Path(value)


def _checked(path, root):
    candidate, anchor = _logical(path).absolute(), _logical(root).resolve()
    try:
        candidate.relative_to(anchor)
    except ValueError as error:
        raise IsolationUnavailable("Pilot isolation path is outside managed data.") from error
    current = candidate
    while current != anchor.parent:
        if _io(current).exists():
            info = _io(current).lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise IsolationUnavailable("Pilot isolation rejects links and reparse points.")
        if current == anchor:
            break
        current = current.parent
    return candidate


def _check_tree(root):
    for current, directories, files in os.walk(_io(root), followlinks=False):
        for name in directories + files:
            path = _logical(Path(current) / name)
            _checked(path, root)
            info = _io(path).lstat()
            if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
                raise IsolationUnavailable("Pilot isolation rejects hard-linked files.")


def _native():
    if os.name != "nt":
        raise IsolationUnavailable("The registered pilot requires verified Windows AppContainer isolation.")
    from ctypes import wintypes as w

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    security = ctypes.WinDLL("advapi32", use_last_error=True)
    environment = ctypes.WinDLL("userenv", use_last_error=True)
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.CloseHandle.restype = w.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    security.ConvertStringSidToSidW.argtypes = [w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    security.ConvertStringSidToSidW.restype = w.BOOL
    security.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    security.ConvertSidToStringSidW.restype = w.BOOL
    security.FreeSid.argtypes = [ctypes.c_void_p]
    security.FreeSid.restype = ctypes.c_void_p
    environment.DeriveAppContainerSidFromAppContainerName.argtypes = [w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    environment.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
    return w, kernel, security, environment


def _configure_job_limits(tree, *, process_memory_bytes=134217728, job_memory_bytes=268435456, active_process_limit=4):
    """Bound the already-owned, suspended tree and query the kernel receipt."""
    if not tree.owned or not tree.kill_on_close:
        raise IsolationUnavailable("Resource limits require an owned kill-on-close job.")
    if any(type(value) is not int or value < 1 for value in (process_memory_bytes, job_memory_bytes, active_process_limit)):
        raise IsolationUnavailable("Pilot resource limits must be positive integers.")
    w, kernel, _, _ = _native()

    class BasicLimit(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
                    ("flags", w.DWORD), ("minimum", ctypes.c_size_t), ("maximum", ctypes.c_size_t),
                    ("active", w.DWORD), ("affinity", ctypes.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in ("read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes")]

    class ExtendedLimit(ctypes.Structure):
        _fields_ = [("basic", BasicLimit), ("io", IoCounters), ("process_memory", ctypes.c_size_t),
                    ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]

    required = 0x2000 | 0x100 | 0x200 | 0x8
    limits = ExtendedLimit()
    limits.basic.flags = required
    limits.basic.active = active_process_limit
    limits.process_memory, limits.job_memory = process_memory_bytes, job_memory_bytes
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    kernel.SetInformationJobObject.restype = w.BOOL
    kernel.QueryInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p]
    kernel.QueryInformationJobObject.restype = w.BOOL
    if not kernel.SetInformationJobObject(tree.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        raise IsolationUnavailable("Cannot establish native pilot memory and process limits.")
    observed = ExtendedLimit()
    if (not kernel.QueryInformationJobObject(tree.handle, 9, ctypes.byref(observed), ctypes.sizeof(observed), None)
            or observed.basic.flags & required != required
            or observed.basic.active != active_process_limit
            or observed.process_memory != process_memory_bytes or observed.job_memory != job_memory_bytes):
        raise IsolationUnavailable("Native pilot resource limits cannot be verified.")
    return {"process_memory_bytes": observed.process_memory, "job_memory_bytes": observed.job_memory,
            "active_process_limit": observed.basic.active, "native_verified": True}


def _owner_sid():
    w, kernel, security, _ = _native()
    token = w.HANDLE()
    security.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    security.OpenProcessToken.restype = w.BOOL
    security.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
    security.GetTokenInformation.restype = w.BOOL
    kernel.GetCurrentProcess.restype = w.HANDLE
    if not security.OpenProcessToken(kernel.GetCurrentProcess(), 8, ctypes.byref(token)):
        raise IsolationUnavailable("Cannot query the native owner token.")
    try:
        length = w.DWORD()
        security.GetTokenInformation(token, 1, None, 0, ctypes.byref(length))
        buffer = ctypes.create_string_buffer(length.value)
        if not security.GetTokenInformation(token, 1, buffer, length, ctypes.byref(length)):
            raise IsolationUnavailable("Cannot query the native owner identity.")
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        value = ctypes.c_void_p()
        if not security.ConvertSidToStringSidW(sid, ctypes.byref(value)):
            raise IsolationUnavailable("Cannot encode the native owner identity.")
        try:
            return ctypes.wstring_at(value)
        finally:
            kernel.LocalFree(value)
    finally:
        kernel.CloseHandle(token)


def _set_acl(path, app_sid, *, writable=False):
    """Protect a new managed subtree; never grant access on its ancestors."""
    w, kernel, security, _ = _native()
    owner = _owner_sid()
    # Modify (not WRITE_DAC/WRITE_OWNER) is sufficient for output artifacts.
    access = "0x1301bf" if writable else "GRGX"
    sids = [app_sid] if isinstance(app_sid, str) else app_sid
    sddl = f"D:P(A;OICI;FA;;;{owner})(A;OICI;FA;;;SY)" + "".join(f"(A;OICI;{access};;;{sid})" for sid in sids)
    descriptor = ctypes.c_void_p()
    security.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    security.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = w.BOOL
    security.GetSecurityDescriptorDacl.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.BOOL), ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(w.BOOL)]
    security.GetSecurityDescriptorDacl.restype = w.BOOL
    security.SetNamedSecurityInfoW.argtypes = [w.LPWSTR, ctypes.c_int, w.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    security.SetNamedSecurityInfoW.restype = w.DWORD
    if not security.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None):
        raise IsolationUnavailable("Cannot construct the managed pilot ACL.")
    try:
        present, defaulted, dacl = w.BOOL(), w.BOOL(), ctypes.c_void_p()
        if not security.GetSecurityDescriptorDacl(descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)):
            raise IsolationUnavailable("Cannot inspect the managed pilot ACL.")
        if security.SetNamedSecurityInfoW(str(_io(path)), 1, 4 | 0x80000000, None, None, dacl, None):
            raise IsolationUnavailable("Cannot apply the managed pilot ACL.")
    finally:
        kernel.LocalFree(descriptor)
    if writable:
        label = ctypes.c_void_p()
        if not security.ConvertStringSecurityDescriptorToSecurityDescriptorW("S:(ML;OICI;NW;;;LW)", 1, ctypes.byref(label), None):
            raise IsolationUnavailable("Cannot construct the managed output integrity label.")
        try:
            present, defaulted, sacl = w.BOOL(), w.BOOL(), ctypes.c_void_p()
            security.GetSecurityDescriptorSacl.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.BOOL), ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(w.BOOL)]
            security.GetSecurityDescriptorSacl.restype = w.BOOL
            if not security.GetSecurityDescriptorSacl(label, ctypes.byref(present), ctypes.byref(sacl), ctypes.byref(defaulted)):
                raise IsolationUnavailable("Cannot inspect the managed output integrity label.")
            if security.SetNamedSecurityInfoW(str(_io(path)), 1, 0x10, None, None, None, sacl):
                raise IsolationUnavailable("Cannot apply the managed output integrity label.")
        finally:
            kernel.LocalFree(label)


class _NativeProcess:
    def __init__(self, command, *, cwd, environment, app_sid):
        import msvcrt
        w, kernel, security, userenv = _native()
        self.kernel, self._handle, self.pid, self.returncode = kernel, None, None, None

        class StartupInfo(ctypes.Structure):
            _fields_ = [("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
                        ("x", w.DWORD), ("y", w.DWORD), ("xsize", w.DWORD), ("ysize", w.DWORD),
                        ("xchars", w.DWORD), ("ychars", w.DWORD), ("fill", w.DWORD), ("flags", w.DWORD),
                        ("show", w.WORD), ("reserved2_size", w.WORD), ("reserved2", ctypes.c_void_p),
                        ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE)]
        class StartupInfoEx(ctypes.Structure):
            _fields_ = [("startup", StartupInfo), ("attributes", ctypes.c_void_p)]
        class ProcessInfo(ctypes.Structure):
            _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("thread_id", w.DWORD)]
        class Capabilities(ctypes.Structure):
            _fields_ = [("sid", ctypes.c_void_p), ("capabilities", ctypes.c_void_p), ("count", w.DWORD), ("reserved", w.DWORD)]
        class SecurityAttributes(ctypes.Structure):
            _fields_ = [("length", w.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", w.BOOL)]

        sid, attributes = ctypes.c_void_p(), None
        read_handles, child_handles = [], []
        try:
            if not security.ConvertStringSidToSidW(app_sid, ctypes.byref(sid)):
                raise IsolationUnavailable("Cannot construct the per-run AppContainer identity.")
            kernel.CreatePipe.argtypes = [ctypes.POINTER(w.HANDLE), ctypes.POINTER(w.HANDLE), ctypes.POINTER(SecurityAttributes), w.DWORD]
            kernel.CreatePipe.restype = w.BOOL
            kernel.SetHandleInformation.argtypes = [w.HANDLE, w.DWORD, w.DWORD]
            kernel.SetHandleInformation.restype = w.BOOL
            sa = SecurityAttributes(ctypes.sizeof(SecurityAttributes), None, True)
            for _ in range(2):
                read, write = w.HANDLE(), w.HANDLE()
                if not kernel.CreatePipe(ctypes.byref(read), ctypes.byref(write), ctypes.byref(sa), 0):
                    raise IsolationUnavailable("Cannot create bounded pilot output pipes.")
                read_handles.append(read.value)
                child_handles.append(write.value)
                if not kernel.SetHandleInformation(read, 1, 0):
                    raise IsolationUnavailable("Cannot restrict pilot pipe inheritance.")
            kernel.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.POINTER(SecurityAttributes), w.DWORD, w.DWORD, w.HANDLE]
            kernel.CreateFileW.restype = w.HANDLE
            stdin = kernel.CreateFileW("NUL", 0x80000000, 3, ctypes.byref(sa), 3, 0, None)
            if stdin in (None, ctypes.c_void_p(-1).value):
                raise IsolationUnavailable("Cannot create the pilot null input.")
            child_handles.append(stdin)
            kernel.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.c_size_t)]
            kernel.InitializeProcThreadAttributeList.restype = w.BOOL
            kernel.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, w.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
            kernel.UpdateProcThreadAttribute.restype = w.BOOL
            kernel.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
            length = ctypes.c_size_t()
            kernel.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(length))
            attributes = ctypes.create_string_buffer(length.value)
            if not kernel.InitializeProcThreadAttributeList(attributes, 2, 0, ctypes.byref(length)):
                raise IsolationUnavailable("Cannot initialize AppContainer process attributes.")
            caps = Capabilities(sid, None, 0, 0)
            handles = (w.HANDLE * len(child_handles))(*child_handles)
            if not kernel.UpdateProcThreadAttribute(attributes, 0, 0x20009, ctypes.byref(caps), ctypes.sizeof(caps), None, None):
                raise IsolationUnavailable("Cannot enforce the zero-capability AppContainer token.")
            if not kernel.UpdateProcThreadAttribute(attributes, 0, 0x20002, handles, ctypes.sizeof(handles), None, None):
                raise IsolationUnavailable("Cannot restrict inherited native handles.")
            startup = StartupInfoEx()
            startup.startup.cb = ctypes.sizeof(StartupInfoEx)
            startup.startup.flags = 0x100
            startup.startup.stdin, startup.startup.stdout, startup.startup.stderr = stdin, child_handles[0], child_handles[1]
            startup.attributes = ctypes.addressof(attributes)
            process = ProcessInfo()
            kernel.CreateProcessW.argtypes = [w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL, w.DWORD, ctypes.c_void_p, w.LPCWSTR, ctypes.POINTER(StartupInfoEx), ctypes.POINTER(ProcessInfo)]
            kernel.CreateProcessW.restype = w.BOOL
            native_env = ctypes.create_unicode_buffer("\0".join(f"{k}={v}" for k, v in sorted(environment.items())) + "\0\0")
            flags = 0x4 | 0x8000000 | 0x400 | 0x80000
            if not kernel.CreateProcessW(command[0], ctypes.create_unicode_buffer(subprocess.list2cmdline(command)), None, None, True, flags, native_env, str(cwd), ctypes.byref(startup), ctypes.byref(process)):
                raise IsolationUnavailable(f"AppContainer process creation failed ({ctypes.get_last_error()}); execution closed.")
            self.pid, self._handle = process.pid, process.process
            kernel.CloseHandle(process.thread)
            self.stdout = io.BufferedReader(io.FileIO(msvcrt.open_osfhandle(read_handles.pop(0), os.O_RDONLY | os.O_BINARY), "rb"))
            self.stderr = io.BufferedReader(io.FileIO(msvcrt.open_osfhandle(read_handles.pop(0), os.O_RDONLY | os.O_BINARY), "rb"))
        finally:
            for handle in read_handles + child_handles:
                kernel.CloseHandle(handle)
            if attributes is not None:
                kernel.DeleteProcThreadAttributeList(attributes)
            if sid:
                kernel.LocalFree(sid)

    def poll(self):
        from ctypes import wintypes as w
        self.kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        self.kernel.WaitForSingleObject.restype = w.DWORD
        if self.returncode is None and self.kernel.WaitForSingleObject(self._handle, 0) == 0:
            code = w.DWORD()
            self.kernel.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
            self.kernel.GetExitCodeProcess.restype = w.BOOL
            if not self.kernel.GetExitCodeProcess(self._handle, ctypes.byref(code)):
                raise IsolationUnavailable("Native pilot exit status cannot be verified.")
            self.returncode = code.value
        return self.returncode

    def wait(self, timeout=None):
        from ctypes import wintypes as w
        self.kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        self.kernel.WaitForSingleObject.restype = w.DWORD
        result = self.kernel.WaitForSingleObject(self._handle, 0xFFFFFFFF if timeout is None else max(0, int(timeout * 1000)))
        if result == 258:
            raise subprocess.TimeoutExpired("appcontainer", timeout)
        if result != 0:
            raise IsolationUnavailable("Cannot wait for the isolated pilot process.")
        return self.poll()

    def kill(self):
        from ctypes import wintypes as w
        self.kernel.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
        self.kernel.TerminateProcess.restype = w.BOOL
        self.kernel.TerminateProcess(self._handle, 1)

    def close(self):
        for stream in (getattr(self, "stdout", None), getattr(self, "stderr", None)):
            if stream:
                stream.close()
        if self._handle:
            self.kernel.CloseHandle(self._handle)
            self._handle = None

    def verify_token(self, expected_sid):
        w, kernel, security, _ = _native()
        token = w.HANDLE()
        security.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
        security.OpenProcessToken.restype = w.BOOL
        security.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
        security.GetTokenInformation.restype = w.BOOL
        if not security.OpenProcessToken(self._handle, 8, ctypes.byref(token)):
            raise IsolationUnavailable("Cannot verify the isolated native token.")
        try:
            def query(kind):
                size = w.DWORD()
                security.GetTokenInformation(token, kind, None, 0, ctypes.byref(size))
                value = ctypes.create_string_buffer(size.value)
                if not security.GetTokenInformation(token, kind, value, size, ctypes.byref(size)):
                    raise IsolationUnavailable("Cannot verify a native AppContainer token property.")
                return value
            if ctypes.cast(query(29), ctypes.POINTER(w.DWORD))[0] != 1:
                raise IsolationUnavailable("The process is not an actual AppContainer.")
            sid_value = query(31)
            sid = ctypes.cast(sid_value, ctypes.POINTER(ctypes.c_void_p))[0]
            encoded = ctypes.c_void_p()
            if not security.ConvertSidToStringSidW(sid, ctypes.byref(encoded)):
                raise IsolationUnavailable("Cannot verify the actual AppContainer SID.")
            try:
                if ctypes.wstring_at(encoded) != expected_sid:
                    raise IsolationUnavailable("The actual AppContainer SID does not match the ACL grant.")
            finally:
                kernel.LocalFree(encoded)
            if ctypes.cast(query(30), ctypes.POINTER(w.DWORD))[0] != 0:
                raise IsolationUnavailable("The isolated native token unexpectedly has capabilities.")
            return True
        finally:
            kernel.CloseHandle(token)


class PilotIsolation:
    def __init__(self, data_root: Path, source_root: Path):
        self.data_root = Path(data_root).resolve()
        self.source_root = Path(source_root).resolve()
        self.managed_root = self.data_root / "collaboration_data"
        self.runtime_root = self.managed_root / "pilot_runtime" / "python311-appcontainer-v1"
        self.journal_root = self.managed_root / "pilot_isolation_journal"

    def _journal(self, journal):
        path = _checked(journal, self.journal_root)
        if path.parent != self.journal_root or path.suffix != ".json":
            raise IsolationUnavailable("Only this workspace's private isolation journal can be inspected.")
        data = json.loads(_io(path).read_text(encoding="utf-8"))
        name = data.get("profile_name", "")
        fingerprint = hashlib.sha256(name.encode()).hexdigest()
        suffix = name.removeprefix("Phoenix.Pilot.")
        if data.get("schema") != "phoenix_pilot_profile_journal_v1" or not name.startswith("Phoenix.Pilot.") or len(suffix) != 32 or any(c not in "0123456789abcdef" for c in suffix) or data.get("profile_name_hash") != fingerprint or path.stem != fingerprint:
            raise IsolationUnavailable("The private isolation profile journal cannot be verified.")
        return path, data

    def inspect_profile(self, journal):
        _, data = self._journal(journal)
        owner = recorded_process_check(data.get("owner"))
        child = recorded_process_check(data.get("child")) if data.get("child") else None
        no_dispatch = data.get("state") in {"create_intent", "profile_created"}
        return {"profile_name_hash": data["profile_name_hash"], "state": data["state"], "owner": owner, "child": child, "cleanup_available": bool(owner["stopped"] and ((child and child["stopped"]) or no_dispatch)), "profile_cleanup_confirmed": data.get("profile_cleanup_confirmed", False)}

    def cleanup_owned_profile(self, journal, *, reason):
        path, data = self._journal(journal)
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
            raise IsolationUnavailable("Manual profile cleanup requires a specific reason.")
        if data.get("profile_cleanup_confirmed") is True:
            return self.inspect_profile(path)
        inspection = self.inspect_profile(path)
        if not inspection["cleanup_available"]:
            raise IsolationUnavailable("The prior owner or child is alive or unverified; profile cleanup is closed.")
        _, _, _, userenv = _native()
        userenv.DeleteAppContainerProfile.argtypes = [ctypes.c_wchar_p]
        userenv.DeleteAppContainerProfile.restype = ctypes.c_long
        removed = userenv.DeleteAppContainerProfile(data["profile_name"]) == 0
        data.update(state="cleaned" if removed else "cleanup_unconfirmed", profile_cleanup_confirmed=removed, cleanup_reason=reason.strip(), cleanup_at=_now())
        _write_journal(path, data)
        return self.inspect_profile(path)

    def prepare_runtime(self):
        _native()
        target = _checked(self.runtime_root, self.data_root)
        manifest_path = target / "runtime-manifest.json"
        expected = trusted_runtime_manifest()
        if _io(manifest_path).exists():
            _check_tree(target)
            manifest = json.loads(_io(manifest_path).read_text(encoding="utf-8"))
            if manifest != expected:
                raise IsolationUnavailable("The cached pilot runtime does not match the complete trusted host inputs; explicit re-preparation is required.")
        else:
            if _io(target).exists():
                raise IsolationUnavailable("An incomplete pilot runtime is retained for inspection.")
            _io(target).mkdir(parents=True)
            source = Path(sys.executable).resolve().parent
            for relative in expected["files"]:
                destination = target / relative
                _io(destination.parent).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(_io(source / relative), _io(destination))
            manifest = expected
        _check_tree(target)
        observed = {str(_logical(p).relative_to(target)).replace("\\", "/"): _hash(p)
                    for p in _io(target).rglob("*") if p.is_file() and _logical(p) != manifest_path}
        if observed != expected["files"] or trusted_runtime_manifest() != expected:
            raise IsolationUnavailable("The pilot runtime bytes do not match the trusted input set; execution closed.")
        if not _io(manifest_path).exists():
            _io(manifest_path).write_text(json.dumps(manifest, sort_keys=True) + "\n", encoding="utf-8")
        # Recovery preserves bytes and hashes, not the original Windows ACL.
        # Re-establish the same runtime RX scope only after the cached tree and
        # full manifest have been verified. SetNamedSecurityInfo propagates this
        # inheritable DACL through the managed runtime descendants.
        _set_acl(target, "S-1-15-2-1")
        fingerprint = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
        return {"root": str(target), "python": str(target / "python.exe"), "fingerprint": fingerprint, "file_count": len(manifest["files"]), "policy": "windows_appcontainer_zero_capabilities_v1"}

    def run(self, command_args, *, workspace, output, timeout, cancelled=None, before_resume=None, emit=None):
        from runners.process import ProcessTree
        cancelled, before_resume, emit = cancelled or (lambda: False), before_resume or (lambda identity: None), emit or (lambda value: None)
        started = time.monotonic()
        process = tree = None
        profile_name = None
        receipt = None
        journal = journal_data = None
        result = {"status": "failed", "exit_code": None, "stdout": b"", "stderr": b"", "process_info": {}, "tree_stopped": True, "output_complete": False, "code_resumed": False}
        reason = ""
        try:
            runtime = self.prepare_runtime()
            workspace, output = _checked(workspace, self.managed_root), _checked(output, self.managed_root)
            if workspace == self.managed_root or output == self.managed_root or self.runtime_root == workspace or self.runtime_root == output or self.runtime_root in workspace.parents or self.runtime_root in output.parents:
                raise IsolationUnavailable("Authority data and runtime directories cannot be pilot source or output scopes.")
            if workspace == output or workspace in output.parents or output in workspace.parents:
                raise IsolationUnavailable("Writable output must be separate from read-only pilot sources.")
            workspace_parts, output_parts = workspace.relative_to(self.managed_root).parts, output.relative_to(self.managed_root).parts
            if len(workspace_parts) < 2 or workspace_parts[0] != "engineering_workspaces" or len(output_parts) < 2 or output_parts[0] not in {"engineering_evidence", "po"}:
                raise IsolationUnavailable("Pilot isolation requires registered engineering source and dedicated output namespaces.")
            if output_parts[0] == "engineering_evidence" and len(output_parts) < 4:
                raise IsolationUnavailable("The evidence root and per-workspace evidence directory are not writable pilot output.")
            if not _io(workspace).is_dir() or not _io(output).is_dir() or any(_io(output).iterdir()):
                raise IsolationUnavailable("Pilot sources must exist and output must be a new empty directory.")
            _check_tree(workspace)
            _check_tree(output)
            command = [str(value) for value in command_args]
            if len(command) < 4 or Path(command[0]).resolve() != Path(runtime["python"]).resolve() or command[1:3] != ["-I", "-B"]:
                raise IsolationUnavailable("Only the registered isolated Python command is accepted.")
            harness = _checked(command[3], workspace)
            if not _io(harness).is_file():
                raise IsolationUnavailable("The registered pilot harness is unavailable.")
            if time.monotonic() - started >= timeout:
                raise IsolationUnavailable("Pilot time budget exhausted before native dispatch; no automatic replay.")
            if cancelled():
                return {**result, "status": "cancelled", "reason": "Cancelled before native dispatch.", "finished_at": _now()}
            w, kernel, security, userenv = _native()
            sid = ctypes.c_void_p()
            name = "Phoenix.Pilot." + uuid.uuid4().hex
            _io(_checked(self.journal_root, self.data_root)).mkdir(parents=True, exist_ok=True)
            journal = self.journal_root / (hashlib.sha256(name.encode()).hexdigest() + ".json")
            journal_data = {"schema": "phoenix_pilot_profile_journal_v1", "profile_name": name, "profile_name_hash": journal.stem, "owner": process_identity(), "child": None, "state": "create_intent", "created_at": _now(), "profile_cleanup_confirmed": False}
            _write_journal(journal, journal_data)
            userenv.CreateAppContainerProfile.argtypes = [w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, ctypes.c_void_p, w.DWORD, ctypes.POINTER(ctypes.c_void_p)]
            userenv.CreateAppContainerProfile.restype = ctypes.c_long
            if userenv.CreateAppContainerProfile(name, name, "Phoenix temporary isolated pilot", None, 0, ctypes.byref(sid)) != 0:
                raise IsolationUnavailable("Cannot create the temporary zero-capability AppContainer profile.")
            profile_name = name
            encoded = ctypes.c_void_p()
            try:
                if not security.ConvertSidToStringSidW(sid, ctypes.byref(encoded)):
                    raise IsolationUnavailable("Cannot encode the per-run AppContainer identity.")
                sid_text = ctypes.wstring_at(encoded)
            finally:
                if encoded:
                    kernel.LocalFree(encoded)
                security.FreeSid(sid)
            journal_data.update(state="profile_created", profile_created=True, appcontainer_sid=sid_text)
            _write_journal(journal, journal_data)
            # Windows redirects TEMP/LOCALAPPDATA again using the moniker. Keep
            # that redirected storage inside this run's explicitly writable D path.
            _io(output / "Packages" / name / "AC" / "Temp").mkdir(parents=True)
            _set_acl(workspace, sid_text)
            _set_acl(output, sid_text, writable=True)
            environment = {key: value for key, value in os.environ.items() if key.upper() in {"SYSTEMROOT", "WINDIR"}}
            environment.update(TEMP=str(output), TMP=str(output), USERPROFILE=str(output), LOCALAPPDATA=str(output), APPDATA=str(output), PHOENIX_PILOT_OUTPUT=str(output), PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
            receipt = {"schema": "phoenix_pilot_isolation_v1", "policy": runtime["policy"], "appcontainer_sid": sid_text, "capability_count": 0, "capabilities": [], "runtime_fingerprint": runtime["fingerprint"], "workspace_access": "read_execute", "output_access": "modify", "network_capabilities": [], "profile_created": True, "profile_name_hash": hashlib.sha256(name.encode()).hexdigest(), "acl_scope": "managed_workspace_and_new_output_only"}
            receipt["journal_path"] = journal.relative_to(self.data_root).as_posix()
            journal_data["state"] = "dispatch_intent"
            _write_journal(journal, journal_data)
            process = _NativeProcess(command, cwd=workspace, environment=environment, app_sid=sid_text)
            journal_data.update(state="process_created", child=process_identity(process.pid))
            _write_journal(journal, journal_data)
            receipt["native_token_verified"] = process.verify_token(sid_text)
            tree = ProcessTree(process)
            result["tree_stopped"] = False
            if not tree.owned or not tree.kill_on_close:
                raise IsolationUnavailable("Cannot establish kill-on-close ownership before dispatch.")
            receipt["resource_limits"] = _configure_job_limits(tree)
            identity = {**process_identity(process.pid), "tree_owner": process_identity(), "tree_control": "windows_job_kill_on_close_v1", "started_at": _now(), "isolation": receipt}
            if not identity.get("start_token") or not identity["tree_owner"].get("start_token"):
                raise IsolationUnavailable("Cannot verify native pilot process ownership.")
            receipt.update(assignment_before_resume=True, pid=process.pid, process_created_at=identity["start_token"])
            result.update(process_info=identity, isolation_receipt=receipt)
            before_resume(identity)
            receipt["binding_before_resume"] = True
            emit({"type": "process_started", **identity})
            if time.monotonic() - started >= timeout or cancelled():
                raise IsolationUnavailable("Pilot time budget or approval expired before resume; no code was dispatched.")
            result["code_resumed"] = receipt["code_resumed"] = None
            if not tree.resume():
                raise IsolationUnavailable("Cannot resume the durably bound AppContainer process.")
            result["code_resumed"] = receipt["code_resumed"] = True
            chunks, end, stop, total = {"stdout": bytearray(), "stderr": bytearray()}, set(), threading.Event(), 0
            messages = queue.Queue(maxsize=64)
            def reader(channel):
                try:
                    while block := getattr(process, channel).read1(4096):
                        while not stop.is_set():
                            try:
                                messages.put((channel, block), timeout=0.05)
                                break
                            except queue.Full:
                                pass
                finally:
                    while not stop.is_set():
                        try:
                            messages.put((channel, None), timeout=0.05)
                            break
                        except queue.Full:
                            pass
            for channel in chunks:
                threading.Thread(target=reader, args=(channel,), daemon=True).start()
            try:
                while True:
                    if cancelled():
                        reason = "Cancelled or approval changed; no automatic replay."
                        break
                    if time.monotonic() - started >= timeout:
                        reason = "Pilot time budget exhausted; no automatic replay."
                        break
                    try:
                        channel, block = messages.get(timeout=0.05)
                    except queue.Empty:
                        if process.poll() is not None and len(end) == 2:
                            break
                        continue
                    if block is None:
                        end.add(channel)
                    else:
                        remaining = max(0, 524288 - total)
                        chunks[channel].extend(block[:remaining])
                        total += min(remaining, len(block))
                        if len(block) > remaining:
                            reason = "Pilot output limit exceeded; evidence is incomplete."
                            break
                stopped = tree.empty() or tree.stop()
                while not messages.empty():
                    channel, block = messages.get_nowait()
                    if block:
                        remaining = max(0, 524288 - total)
                        chunks[channel].extend(block[:remaining])
                        total += min(remaining, len(block))
                result.update(tree_stopped=stopped, exit_code=process.poll(), output_complete=not reason, stdout=bytes(chunks["stdout"]), stderr=bytes(chunks["stderr"]), status="state_unknown" if not stopped else "cancelled" if reason.startswith("Cancelled") else "failed" if reason or process.poll() != 0 else "succeeded")
            finally:
                stop.set()
        except Exception as error:
            reason = str(error) if isinstance(error, IsolationUnavailable) else "Pilot isolation or durable process binding failed; execution closed."
        finally:
            if tree is not None:
                if process.poll() is None or not tree.empty():
                    result["tree_stopped"] = tree.stop()
                tree.close()
            elif process is not None:
                process.kill()
                process.wait(timeout=3)
                result["tree_stopped"] = False
            if process is not None:
                process.close()
            if profile_name is not None:
                removed = False
                if result["tree_stopped"]:
                    try:
                        _, _, _, userenv = _native()
                        userenv.DeleteAppContainerProfile.argtypes = [ctypes.c_wchar_p]
                        userenv.DeleteAppContainerProfile.restype = ctypes.c_long
                        removed = userenv.DeleteAppContainerProfile(profile_name) == 0
                    except Exception:
                        removed = False
                if receipt is not None:
                    receipt["profile_cleanup_confirmed"] = removed
                if journal_data is not None:
                    journal_data.update(state="cleaned" if removed else "cleanup_unconfirmed", profile_cleanup_confirmed=removed, tree_stopped=result["tree_stopped"], cleanup_at=_now())
                    try:
                        _write_journal(journal, journal_data)
                    except OSError:
                        removed = False
                        if receipt is not None:
                            receipt["profile_cleanup_confirmed"] = False
                if not removed:
                    result["status"] = "state_unknown"
                    reason = "Temporary AppContainer cleanup is unconfirmed; manual inspection is required."
            result.update(reason=reason, finished_at=_now(), elapsed_seconds=round(time.monotonic() - started, 6))
        return result
