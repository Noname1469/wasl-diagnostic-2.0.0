"""Small, dependency-free persistence primitives for immutable research traces."""
from __future__ import annotations
import hashlib
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path


class StopRequested(RuntimeError):
    pass


class InfrastructureError(RuntimeError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256((value if isinstance(value, bytes) else canonical(value).encode())).hexdigest()


def file_sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("Refuse to replace a symlink")
    fd, temporary = tempfile.mkstemp(prefix=".atomic-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def append_json(path, value):
    import fcntl
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.write(canonical(value) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def check_stop(root):
    if (Path(root) / "runtime/STOP_REQUESTED").exists():
        raise StopRequested("Project stop requested")


def parse_json_object(raw):
    text = raw.strip()
    fenced = False
    if text.startswith("```") and text.endswith("```"):
        lines = text.splitlines()
        if lines[0].lower().strip() in ("```", "```json"):
            text = "\n".join(lines[1:-1]); fenced = True
    def pairs(items):
        obj = {}
        for key, value in items:
            if key in obj:
                raise ValueError("duplicate_json_key:" + key)
            obj[key] = value
        return obj
    def finite(value):
        raise ValueError("nonfinite_json_number:" + value)
    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("nonfinite_json_number:" + value)
        return number
    obj = json.loads(text, object_pairs_hook=pairs, parse_constant=finite, parse_float=finite_float)
    if not isinstance(obj, dict):
        raise ValueError("top_level_must_be_object")
    # JSON's escaped syntax can encode an unpaired UTF-16 surrogate. Python
    # accepts it as str, but our durable UTF-8 records cannot represent it.
    # Reject the response at parsing, preserving its original escaped raw text,
    # instead of crashing later while writing an evaluator result.
    pending = [obj]
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            try:
                value.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise ValueError("unpaired_unicode_surrogate") from exc
        elif isinstance(value, dict):
            pending.extend(value.keys()); pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return obj, {"code_fence_removed": fenced}


def contained(root, path):
    root, path = Path(root).resolve(), Path(path).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Path escapes project root")
    return path


def install_parent_death_signal(expected_parent_pid=None):
    """Kill this Linux worker if its exact spawning parent disappears.

    The launcher supplies DIAG_PARENT_PID. Checking before and after prctl closes
    the parent-exited-before-registration race, including subreaper reparenting.
    This guard is installed before loading a model or executing an evaluation.
    """
    import ctypes
    import signal
    import sys
    if sys.platform != "linux":
        raise InfrastructureError("parent_death_guard_requires_linux")
    if expected_parent_pid is None:
        value = os.environ.get("DIAG_PARENT_PID", "")
        if not value.isdigit():
            raise InfrastructureError("worker_launcher_did_not_supply_parent_identity")
        expected_parent_pid = int(value)
    if type(expected_parent_pid) is not int or expected_parent_pid <= 1:
        raise InfrastructureError("invalid_worker_parent_identity")
    if os.getppid() != expected_parent_pid:
        raise InfrastructureError("worker_parent_changed_before_guard_installation")
    libc = ctypes.CDLL(None, use_errno=True)
    prctl = libc.prctl
    prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    prctl.restype = ctypes.c_int
    if prctl(1, int(signal.SIGKILL), 0, 0, 0) != 0:  # Linux PR_SET_PDEATHSIG
        error = ctypes.get_errno()
        raise InfrastructureError(f"parent_death_guard_failed:{error}:{os.strerror(error)}")
    if os.getppid() != expected_parent_pid:
        os.kill(os.getpid(), signal.SIGKILL)
    return expected_parent_pid
