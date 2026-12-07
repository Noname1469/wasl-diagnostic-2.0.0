"""Frozen inputs, experiment identities and explicitly scoped engineering gates."""
from __future__ import annotations
import importlib.metadata
import os
from pathlib import Path
import platform
import subprocess
import sys
from .common import InfrastructureError, atomic_json, digest, file_sha, now, read_json


def verify_protocol(root):
    root = Path(root).resolve()
    lock = read_json(root / "protocol.lock.json")
    if lock.get("version") != "2.0.0" or lock.get("status") != "FROZEN_BEFORE_NEW_MODEL_CALLS":
        raise InfrastructureError("protocol_not_frozen")
    seen = set()
    for entry in lock["files"]:
        path = root / entry["path"]
        if entry["path"] in seen or path.is_symlink() or not path.resolve().is_relative_to(root):
            raise InfrastructureError("unsafe_or_duplicate_protocol_path")
        if not path.is_file() or file_sha(path) != entry["sha256"]:
            raise InfrastructureError("protocol_file_changed:" + entry["path"])
        seen.add(entry["path"])
    return lock


def environment_identity(root, include_gpu=False):
    root = Path(root)
    packages = {}
    for name in ("torch", "transformers", "accelerate", "huggingface-hub", "safetensors",
                 "tokenizers", "web3", "eth-tester", "py-evm", "jsonschema"):
        try: packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError: packages[name] = "MISSING"
    identity = {"python": platform.python_version(), "platform": platform.system(),
                "machine": platform.machine(), "packages": packages,
                "protocol_sha256": file_sha(root / "protocol.lock.json"),
                "release_manifest_sha256": file_sha(root / "release_manifest.json"),
                "model_lock_sha256": file_sha(root / "configs/models.lock.json")}
    for name, path in (("installed_dependencies_sha256", root / "runtime/pip_freeze.txt"),
                       ("node_sha256", root / ".tools/node-v22.14.0-linux-x64/bin/node")):
        identity[name] = file_sha(path) if path.is_file() else "NOT_INSTALLED_BY_RELEASE_BOOTSTRAP"
    actual_freeze = subprocess.check_output([sys.executable, "-m", "pip", "freeze", "--all"], timeout=30)
    identity["actual_dependencies_sha256"] = digest(actual_freeze)
    if ((root / "runtime/pip_freeze.txt").is_file()
            and identity["actual_dependencies_sha256"] != identity["installed_dependencies_sha256"]):
        raise InfrastructureError("installed_environment_differs_from_bootstrap_receipt")
    if include_gpu:
        env_value = os.environ.get("CUDA_VISIBLE_DEVICES", "0")
        query = subprocess.run(["nvidia-smi", "--query-gpu=index,uuid,name,driver_version,memory.total",
                                "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=15, check=True)
        cards = [[item.strip() for item in line.split(",")] for line in query.stdout.splitlines() if line.strip()]
        selected = [card for card in cards if card[0] == env_value or card[1] == env_value]
        if len(selected) != 1 or "," in env_value:
            raise InfrastructureError("exactly_one_identified_cuda_device_required")
        identity["gpu"] = dict(zip(("physical_index", "uuid", "name", "driver", "memory_total_mib"), selected[0]))
    return identity


def write_gate(root, name, evidence, include_gpu=False):
    identity = environment_identity(root, include_gpu)
    value = {"status": "PASS", "gate": name, "utc": now(),
             "scope": "engineering_only_not_model_quality_or_semantic_truth",
             "release_manifest_sha256": identity["release_manifest_sha256"],
             "protocol_sha256": identity["protocol_sha256"],
             "environment": identity, "environment_sha256": digest(identity),
             "evidence": evidence}
    path = Path(root) / "workspace/gates" / (name + ".json")
    if path.exists():
        previous = read_json(path)
        if previous.get("environment_sha256") != value["environment_sha256"]:
            raise InfrastructureError("gate_environment_changed:" + name)
    atomic_json(path, value)
    return value


def require_gate(root, name, include_gpu=False):
    path = Path(root) / "workspace/gates" / (name + ".json")
    if not path.exists():
        raise InfrastructureError("missing_engineering_gate:" + name)
    value = read_json(path)
    if value.get("status") != "PASS" or value.get("environment_sha256") != digest(environment_identity(root, include_gpu)):
        raise InfrastructureError("stale_or_mismatched_engineering_gate:" + name)
    return value


def read_matrix(path):
    import json
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    ids = set()
    for row in rows:
        identity = {k: v for k, v in row.items() if k != "row_id"}
        if row.get("row_id") != digest(identity) or row["row_id"] in ids:
            raise InfrastructureError("matrix_row_identity_invalid")
        ids.add(row["row_id"])
    return rows
