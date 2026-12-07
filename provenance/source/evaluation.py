"""Isolate EVM/compilation, distinguish public observations from hidden contrasts."""
from __future__ import annotations
import os
import importlib.metadata
from pathlib import Path
import signal
import subprocess
import sys
import time
from .common import InfrastructureError, StopRequested, atomic_json, check_stop, digest, file_sha, now, read_json


def execution_identity(root):
    """Bind caches to data, interpreter and evaluator, including before freeze."""
    import platform
    paths = [root / "diagstudy" / name for name in ("evaluation.py", "evaluate_worker.py", "dsl.py", "common.py")]
    paths += list((root / "vendor_runtime").glob("*.py"))
    paths += [root / "config/compilers.json", root / "package-lock.json", root / "audits/data/data_manifest.json"]
    packages = {}
    for package in ("web3", "eth-tester", "py-evm", "jsonschema"):
        try: packages[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError: packages[package] = "MISSING"
    return {"files": {p.relative_to(root).as_posix(): file_sha(p) for p in paths if p.is_file()},
            "python": platform.python_version(), "packages": packages}


def execute(root, case_path, requirement_id, raw, scope="public", timeout=300):
    root, case_path = Path(root).resolve(), Path(case_path).resolve()
    if scope not in ("public", "hidden"):
        raise ValueError("unknown_evaluation_scope")
    key = digest({"case": file_sha(case_path), "raw": raw, "requirement": requirement_id, "scope": scope,
                  "engine": execution_identity(root),
                  "protocol": file_sha(root / "protocol.lock.json") if (root / "protocol.lock.json").exists() else "qualification_unfrozen"})
    folder = root / "workspace/evaluations" / scope / key
    final = folder / "complete.json"
    # Before the release lock exists, qualification must execute afresh;
    # source edits cannot accidentally inherit an earlier accepted result.
    if final.exists() and (root / "protocol.lock.json").exists():
        envelope = read_json(final)
        if envelope["key"] != key or digest(envelope["result"]) != envelope["result_sha256"]:
            raise InfrastructureError("Evaluation cache integrity failure")
        return envelope["result"]
    folder.mkdir(parents=True, exist_ok=True)
    attempt = 0
    while (folder / f"attempt_{attempt}").exists(): attempt += 1
    work = folder / f"attempt_{attempt}"
    work.mkdir()
    req = {"root": str(root), "case_path": str(case_path), "raw": raw, "requirement_id": requirement_id,
           "scope": scope, "output": str(work / "result.json"), "started_utc": now()}
    atomic_json(work / "request.json", req)
    started = time.monotonic()
    with (work / "stdout.log").open("wb") as stdout, (work / "stderr.log").open("wb") as stderr:
        process = subprocess.Popen([sys.executable, "-m", "diagstudy.evaluate_worker", str(work / "request.json")], cwd=root,
                                   stdout=stdout, stderr=stderr, start_new_session=True,
                                   env={**os.environ, "DIAG_PARENT_PID": str(os.getpid())})
        try:
            while process.poll() is None:
                check_stop(root)
                if time.monotonic() - started > timeout:
                    raise InfrastructureError("evaluator_wall_timeout")
                time.sleep(0.2)
        except BaseException:
            os.killpg(process.pid, signal.SIGTERM)
            try: process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL); process.wait()
            atomic_json(work / "interruption.json", {"utc": now(), "elapsed_seconds": time.monotonic() - started, "returncode": process.returncode})
            raise
    if process.returncode or not (work / "result.json").exists():
        raise InfrastructureError(f"evaluator_process_failed:{process.returncode}:{work}")
    result = read_json(work / "result.json")
    if result["status"] != "ok":
        raise InfrastructureError(result.get("error", "evaluator_failed"))
    report = result.get("evaluation")
    if report:
        if any(v["status"] in ("compile_error", "deployment_error") for v in report["variants"].values()):
            raise InfrastructureError("frozen_fixture_compilation_or_deployment_failed")
    result.update(evaluation_id=key, elapsed_seconds=time.monotonic() - started)
    atomic_json(final, {"key": key, "result": result, "result_sha256": digest(result)})
    return result


def public_view(result):
    if result.get("scope") != "public" or not result.get("diagnostic_variant"):
        raise InfrastructureError("public_view_requires_public_scoped_evaluation")
    decoded, evaluation = result["decoded"], result.get("evaluation")
    if evaluation and set(evaluation["variants"]) != {result["diagnostic_variant"]}:
        raise InfrastructureError("public_view_rejected_non_anchor_variants")
    variants = list(evaluation["variants"].values()) if evaluation else []
    passed = bool(variants) and all(v["all_passed"] for v in variants)
    # Keep every executed step and oracle value, while excluding deployment,
    # bytecode and transaction identifiers that do not explain an assertion.
    # The complete unabridged trace remains in the immutable evaluator record.
    step_keys = {"index", "op", "status", "signature", "actor", "args", "save_as", "value",
                 "receipt_status", "timestamp", "expected_reason", "observed_reason",
                 "expected_reason_kind", "observed_reason_kind", "oracle_id", "passed",
                 "next_transaction_timestamp"}
    oracle_keys = {"id", "test_id", "step_index", "kind", "registered", "reached", "evaluated", "status",
                   "left", "right", "timestamp", "expected_reason", "observed_reason",
                   "expected_reason_kind", "observed_reason_kind", "invalid_reason", "receipt_status"}
    execution = [{"status": v["status"],
                  "tests": [{"id": t["id"], "status": t["status"], "error": t.get("error"),
                             "steps": [{k: value for k, value in s.items() if k in step_keys} for s in t["steps"]]}
                            for t in v["tests"]],
                  "oracles": [{k: value for k, value in o.items() if k in oracle_keys} for o in v["oracles"]]}
                 for v in variants]
    return {"format_valid": decoded["format_valid"], "observable": decoded["observable"],
            "public_pass": decoded["format_valid"] and decoded["observable"] and passed,
            "status": variants[0]["status"] if variants else "invalid_format", "errors": decoded["errors"],
            "execution": execution, "trace_view": "all_steps_and_oracle_values_without_deployment_or_transaction_identifiers",
            "evaluation_id": result["evaluation_id"]}


def metrics(result, case, requirement_id):
    decoded, evaluation = result["decoded"], result.get("evaluation")
    values = {"format_valid": bool(decoded["format_valid"]), "observable": bool(decoded["observable"]),
              "positive_accepted": False, "target_detection": False, "requirement_isolated": False,
              "behavioral_success": False, "strict_requirement_success": False, "semantic_truth_verified": False}
    if not evaluation: return values
    reports = evaluation["variants"]
    positives = [k for k, v in case["variants"].items() if v["classification"] in ("satisfying", "equivalent")]
    target = [k for k, v in case["variants"].items() if v["classification"] == "violating" and requirement_id in v.get("target_obligation_ids", [])]
    others = [k for k, v in case["variants"].items() if v["classification"] == "violating" and requirement_id not in v.get("target_obligation_ids", [])]
    accepted = bool(positives) and all(reports[k]["all_passed"] for k in positives)
    detected = accepted and bool(target) and all(reports[k]["detection_eligible"] for k in target)
    isolated = bool(others) and all(reports[k]["all_passed"] for k in others)
    values.update(positive_accepted=accepted, target_detection=detected, requirement_isolated=isolated,
                  behavioral_success=bool(decoded["observable"] and detected),
                  strict_requirement_success=bool(decoded["observable"] and detected and isolated),
                  runtime_statuses={k: v["status"] for k, v in reports.items()})
    return values
