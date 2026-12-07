"""Resumable trajectories: procedure first, frozen hidden scoring, then observation.

No hidden metric, controlled-fault label or observer output is given back to a
procedure. Complete rows bind exact frozen plan rows and their actual results.
"""
from __future__ import annotations
from datetime import datetime
import json
from pathlib import Path
import re
import time
import traceback

from . import prompts
from .backend import Calls, ModelSession
from .common import (InfrastructureError, StopRequested, append_json, atomic_json,
                     canonical, check_stop, digest, file_sha, now, read_json)
from .evaluation import execute, execution_identity, metrics, public_view
from .observer import review_artifacts
from .procedures import run_procedure, _receipt_complete, _text_envelope
from .protocol import environment_identity, read_matrix, verify_protocol


def immutable_json(path, value):
    path = Path(path)
    if path.exists():
        if read_json(path) != value:
            raise InfrastructureError("immutable_record_changed:" + str(path))
        return
    atomic_json(path, value)


def row_result(path, expected_row):
    path = Path(path)
    if not path.exists(): return None
    value = read_json(path)
    if (value.get("row") != expected_row or value.get("result_sha256") != digest(value.get("result"))
            or value.get("result", {}).get("status") != "complete"):
        raise InfrastructureError("completed_row_integrity_failure:" + str(path))
    return value["result"]


def _validate_evaluation_provenance(root, row, result, *, trajectory_only=False):
    """Recompute public observations and hidden metrics from exact EVM traces.

    Model format failures remain measured model outcomes. Missing or altered
    evaluator evidence is an infrastructure error, never a negative model score.
    Transfer has no EVM endpoint. A frozen partial trajectory requires only its
    public evidence; hidden scoring is required for completed-row admission.
    """
    from .dsl import decode
    from vendor_runtime.evm import load_case
    root = Path(root).resolve()
    procedure = result["procedure"]
    candidates = procedure["candidates"]
    if row["track"] == "transfer":
        if (candidates or procedure.get("selected_index") is not None
                or procedure.get("execution_evaluation") != "NOT_APPLICABLE"
                or any(a.get("role") == "test" or "public_evaluation" in a for a in procedure["artifacts"])):
            raise ValueError("transfer_has_unexpected_execution_evidence")
        if not trajectory_only and (result.get("candidate_evaluations") != []
                or result.get("selected_metrics") is not None or result.get("initial_metrics") is not None):
            raise ValueError("transfer_has_unexpected_execution_scores")
        return
    if not candidates or type(procedure["selected_index"]) is not int or not 0 <= procedure["selected_index"] < len(candidates):
        raise ValueError("invalid_evaluated_candidate_roster_or_selection")
    if ({a["id"] for a in procedure["artifacts"] if a["role"] == "test"}
            != {c["artifact_id"] for c in candidates} or len({c["artifact_id"] for c in candidates}) != len(candidates)):
        raise ValueError("test_artifacts_and_evaluated_candidates_differ")
    case_path = (root / row["case_file"]).resolve()
    if not case_path.is_relative_to(root / "data"):
        raise ValueError("evaluation_case_escapes_data_root")
    case = load_case(case_path)
    if case["case_id"] != row["case_id"] or row["requirement_id"] not in {r["id"] for r in case["requirements"]}:
        raise ValueError("evaluation_case_or_requirement_differs_from_row")
    engine = execution_identity(root)
    # The helper also supports explicit local integration inspection. The
    # admission caller above/below independently requires a real frozen lock.
    protocol = file_sha(root / "protocol.lock.json") if (root / "protocol.lock.json").is_file() else "qualification_unfrozen"
    cache = {}

    def checked_read(path):
        if not path.resolve().is_relative_to(root / "workspace/evaluations"):
            raise ValueError("evaluation_evidence_escapes_workspace")
        return read_json(path)

    def evaluated(candidate, scope, evaluation_id):
        key = digest({"case": file_sha(case_path), "raw": candidate["raw"], "requirement": row["requirement_id"],
                      "scope": scope, "engine": engine, "protocol": protocol})
        if evaluation_id != key:
            raise ValueError("evaluation_id_differs_from_exact_input_or_runtime_identity")
        if key in cache:
            return cache[key]
        folder = root / "workspace/evaluations" / scope / key
        envelope = checked_read(folder / "complete.json")
        actual = envelope["result"]
        if envelope["key"] != key or envelope["result_sha256"] != digest(actual) or actual["evaluation_id"] != key:
            raise ValueError("evaluation_completion_digest_mismatch")
        if (actual["status"] != "ok" or actual["scope"] != scope
                or actual["diagnostic_variant"] != case["diagnostic_variant"]):
            raise ValueError("evaluation_worker_status_or_scope_mismatch")
        raw_result = {k: v for k, v in actual.items() if k not in ("evaluation_id", "elapsed_seconds")}
        matches = []
        for path in folder.glob("attempt_*/result.json"):
            try:
                physical = checked_read(path)
            except (OSError, ValueError):
                # An unrelated failed earlier attempt cannot acknowledge the
                # response, but its incomplete trace is not itself a model loss.
                continue
            if physical == raw_result:
                matches.append(path)
        if len(matches) != 1:
            raise ValueError("evaluation_physical_result_binding_not_unique")
        path = matches[0]
        request = checked_read(path.with_name("request.json"))
        if (Path(request["root"]).resolve() != root or Path(request["case_path"]).resolve() != case_path
                or Path(request["output"]).resolve() != path.resolve() or request["raw"] != candidate["raw"]
                or request["requirement_id"] != row["requirement_id"] or request["scope"] != scope):
            raise ValueError("evaluation_physical_request_identity_mismatch")
        started, finished = datetime.fromisoformat(request["started_utc"]), datetime.fromisoformat(actual["finished_utc"])
        if started.utcoffset() is None or finished.utcoffset() is None or started > finished:
            raise ValueError("evaluation_physical_timestamps_invalid")
        if actual["decoded"] != decode(candidate["raw"], row["requirement_id"], case):
            raise ValueError("evaluation_decoded_input_mismatch")
        report = actual["evaluation"]
        if actual["decoded"]["format_valid"]:
            variants = {case["diagnostic_variant"]} if scope == "public" else set(case["variants"])
            if not isinstance(report, dict) or set(report["variants"]) != variants:
                raise ValueError("evaluation_variant_roster_mismatch")
            if any(v["status"] in ("compile_error", "deployment_error") for v in report["variants"].values()):
                raise ValueError("evaluation_contains_fixture_infrastructure_failure")
        elif report is not None:
            raise ValueError("invalid_format_response_has_execution_report")
        cache[key] = actual
        return actual

    for candidate in candidates:
        observation = candidate["public_evaluation"]
        actual = evaluated(candidate, "public", observation["evaluation_id"])
        if observation != public_view(actual):
            raise ValueError("public_observation_differs_from_physical_evaluation")
    if trajectory_only:
        return
    scored = result["candidate_evaluations"]
    if not isinstance(scored, list) or len(scored) != len(candidates):
        raise ValueError("hidden_candidate_evaluation_roster_mismatch")
    recomputed = []
    for i, (candidate, score) in enumerate(zip(candidates, scored)):
        if type(score["candidate_index"]) is not int or score["candidate_index"] != i or score["call_id"] != candidate["call_id"]:
            raise ValueError("hidden_candidate_identity_mismatch")
        actual = evaluated(candidate, "hidden", score["evaluation_id"])
        measured = _usable_metrics(actual, case, row["requirement_id"], candidate)
        if score["metrics"] != measured:
            raise ValueError("hidden_metrics_differ_from_physical_evaluation")
        recomputed.append(measured)
    if result["initial_metrics"] != recomputed[0] or result["selected_metrics"] != recomputed[procedure["selected_index"]]:
        raise ValueError("row_endpoint_metrics_differ_from_selected_candidate")


def validate_call_provenance(run_dir, row, result, root=None, *, trajectory_only=False):
    """Bind a completed row to its frozen trajectory and physical call receipts.

    A shared initial is labelled supplied inside a procedure but still requires
    its actual receipt. Only explicit frozen controlled seeds have no model call.
    Unknown costs on other stopped attempts remain legitimate; the particular
    attempt used as a completed response must have a fully acknowledged receipt.
    Frozen-root admission also checks the physical evaluator evidence and every
    derived public/hidden endpoint. root=None is a model-trace inspection only.
    """
    run_dir = Path(run_dir).resolve()
    errors = []
    cache = {}
    if (not isinstance(row, dict) or not isinstance(row.get("row_id"), str)
            or not isinstance(row.get("model_id"), str)):
        return ["invalid_planned_row_identity"]
    folder = run_dir / "models" / row["model_id"] / "calls"
    def checked_read(path):
        if not path.resolve().is_relative_to(run_dir):
            raise ValueError("provenance_file_escapes_run_directory")
        return read_json(path)
    procedure = result.get("procedure")
    if not isinstance(procedure, dict):
        return ["invalid_procedure_shape"]
    if not isinstance(result.get("observers", {}), dict):
        return ["invalid_observers_shape"]
    expected_root = None
    if root is not None:
        try:
            config = read_json(Path(root) / "configs/study.json")
            models = [m for m in config["models"] if m["id"] == row["model_id"]]
            if len(models) != 1: raise ValueError("planned_model_not_unique_in_frozen_config")
            expected_root = {"protocol_sha256": file_sha(Path(root) / "protocol.lock.json"),
                             "model": models[0], "generation": config["generation"],
                             "max_seconds": config["resources"]["generation_timeout_seconds"]}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return [f"root_identity:{type(exc).__name__}:{exc}"]
    row_folder = run_dir / "rows" / row["row_id"]
    try:
        planned = checked_read(row_folder / "planned_row.json")
        context = checked_read(row_folder / "public_context.json")
        frozen = checked_read(row_folder / "trajectory_frozen.json")
        if planned != row or frozen["row"] != row:
            raise ValueError("frozen_row_identity_mismatch")
        if (frozen["public_context_sha256"] != digest(context)
                or frozen["procedure_sha256"] != digest(procedure)
                or result["trajectory_sha256"] != digest(procedure)
                or frozen["procedure"] != procedure):
            raise ValueError("frozen_trajectory_or_context_digest_mismatch")
        if (frozen["hidden_evaluation_available_to_procedure"] is not False
                or frozen["observer_available_to_procedure"] is not False):
            raise ValueError("posthoc_feedback_boundary_not_declared")
        if procedure.get("method") != row.get("method"):
            raise ValueError("procedure_method_differs_from_planned_row")
        if not trajectory_only and result.get("status") != "complete":
            raise ValueError("completed_provenance_requires_completed_result")
        if any(not isinstance(procedure.get(key), list) for key in ("call_ids", "artifacts", "candidates")):
            raise ValueError("invalid_procedure_trace_shape")
        if procedure["call_ids"] != [a["call_id"] for a in procedure["artifacts"]]:
            raise ValueError("procedure_call_ids_do_not_match_artifacts")
        by_artifact = {a["id"]: a for a in procedure["artifacts"]}
        if len(by_artifact) != len(procedure["artifacts"]):
            raise ValueError("duplicate_artifact_id")
        for candidate in procedure.get("candidates", []):
            artifact = by_artifact[candidate["artifact_id"]]
            if artifact["role"] != "test" or any(candidate[k] != artifact[k] for k in (
                    "raw", "call_id", "public_evaluation", "round", "call_status", "response_complete")):
                raise ValueError("candidate_differs_from_frozen_test_artifact")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        errors.append(f"trajectory:{type(exc).__name__}:{exc}")
        return errors
    records = [(record, None) for record in procedure["artifacts"] + procedure["candidates"]]
    for mode, reviews in result.get("observers", {}).items():
        if not isinstance(reviews, list): return ["invalid_observer_trace_shape"]
        records.extend((review, mode) for review in reviews)
    for record, observer_mode in records:
        if not isinstance(record, dict) or not isinstance(record.get("raw"), str):
            errors.append("invalid_record_shape_or_raw_type"); continue
        call_id = record.get("call_id", "")
        if not isinstance(call_id, str):
            errors.append("non_string_call_id"); continue
        if call_id.startswith("supplied_"):
            try:
                if row["track"] != "recovery" or call_id != "supplied_" + file_raw_sha(record["raw"]):
                    raise ValueError("invalid_supplied_artifact")
                if root is None:
                    raise ValueError("controlled_seed_requires_frozen_root_for_verification")
                expected = _controlled_initial(Path(root), row)
                if (record["raw"] != expected["raw"] or call_id != expected["call_id"]
                        or record["call_status"] != "supplied"):
                    raise ValueError("supplied_artifact_differs_from_frozen_controlled_seed")
            except (OSError, ValueError, KeyError, TypeError, InfrastructureError) as exc:
                errors.append(f"{call_id}:{type(exc).__name__}:{exc}")
            continue
        if not re.fullmatch(r"[a-f0-9]{64}", call_id):
            errors.append("invalid_call_id:" + call_id); continue
        try:
            if call_id not in cache:
                logical = checked_read(folder / call_id / "logical_request.json")
                value = checked_read(folder / call_id / "complete.json")
                if (digest(logical) != call_id or value["request_sha256"] != call_id
                        or value["result_sha256"] != digest(value["result"])):
                    raise ValueError("call_digest_mismatch")
                if expected_root is not None:
                    if any(logical.get(key) != expected_root[key] for key in ("protocol_sha256", "model", "generation")):
                        raise ValueError("call_differs_from_frozen_root_identity")
                    budget_key = "observer_max_new_tokens" if logical["stage"].startswith("observer") else "max_new_tokens"
                    if logical["max_new_tokens"] != expected_root["generation"][budget_key]:
                        raise ValueError("call_output_budget_differs_from_frozen_config")
                actual = value["result"]
                if (actual["call_id"] != call_id or actual["request_sha256"] != call_id
                        or logical["model"]["id"] != row["model_id"]
                        or actual["stage"] != logical["stage"]):
                    raise ValueError("call_result_identity_mismatch")
                number = actual["physical_attempt"]
                if type(number) is not int or number < 0:
                    raise ValueError("invalid_physical_attempt_number")
                attempt = folder / call_id / f"attempt_{number:03d}"
                request = checked_read(attempt / "request.json")
                worker_result = checked_read(attempt / "result.json")
                receipt = checked_read(attempt / "receipt.json")
                expected_request = {"call_id": call_id, "messages": logical["messages"], "seed": logical["seed"],
                    "max_input_tokens": logical["generation"]["max_input_tokens"],
                    "max_new_tokens": logical["max_new_tokens"], "temperature": logical["generation"]["temperature"],
                    "top_p": logical["generation"]["top_p"]}
                if any(request.get(k) != v for k, v in expected_request.items()):
                    raise ValueError("physical_request_differs_from_logical_request")
                if expected_root is not None and request.get("max_seconds") != expected_root["max_seconds"]:
                    raise ValueError("physical_time_budget_differs_from_frozen_config")
                output_path = Path(request["output"])
                if (output_path.name != "result.json" or output_path.parent.name != attempt.name
                        or output_path.parent.parent.name != call_id):
                    raise ValueError("physical_request_output_identity_mismatch")
                # Absolute server paths may change when a results archive is
                # moved. The call/attempt/output identity above is portable.
                reconstructed = dict(worker_result)
                reconstructed.update(call_id=call_id, stage=logical["stage"], physical_attempt=number,
                                     request_sha256=call_id)
                if reconstructed != actual:
                    raise ValueError("physical_worker_result_differs_from_completed_call")
                if (receipt["call_id"] != call_id or receipt["request_sha256"] != call_id
                        or receipt["result_sha256"] != digest(reconstructed)
                        or receipt["status"] != actual["status"]
                        or receipt["metadata"] != actual["metadata"]):
                    raise ValueError("physical_receipt_digest_or_metadata_mismatch")
                raw_path = attempt / "raw.txt"
                if not raw_path.resolve().is_relative_to(run_dir):
                    raise ValueError("raw_file_escapes_run_directory")
                if raw_path.read_bytes().decode("utf-8") != actual["raw"]:
                    raise ValueError("physical_raw_text_mismatch")
                if (actual["metadata"]["revision"] != logical["model"]["revision"]
                        or actual["metadata"]["model_id"] != row["model_id"]
                        or actual["metadata"]["seed"] != logical["seed"]):
                    raise ValueError("physical_model_or_seed_mismatch")
                if actual["status"] not in {"ok", "output_limit", "context_budget_exceeded", "generation_timeout"}:
                    raise ValueError("nonterminal_outcome_in_completed_call")
                cache[call_id] = (actual, logical)
            actual, logical = cache[call_id]
            if observer_mode is not None:
                expected_stage = f"observer.{observer_mode}.{record['role']}.{record['artifact_id']}"
                if (logical["namespace"] != row["row_id"] + ":observer"
                        or logical["stage"] != expected_stage or record.get("mode") != observer_mode
                        or record.get("metadata") != actual["metadata"]):
                    raise ValueError("observer_call_not_bound_to_planned_row_and_mode")
            else:
                shared = (row["track"] == "natural" and row["method"] != "staged"
                          and logical["stage"] == "shared.initial" and logical["namespace"] == _block_namespace(row))
                stage_prefix = "transfer." if row["track"] == "transfer" else row["method"] + "."
                own = (logical["namespace"] == row["row_id"] + ":procedure"
                       and logical["stage"].startswith(stage_prefix))
                if not (shared or own): raise ValueError("procedure_call_not_bound_to_planned_row")
            if actual["raw"] != record["raw"] or actual["status"] != record["call_status"]:
                raise ValueError("artifact_or_review_differs_from_actual_call")
            if "response_complete" in record and record["response_complete"] != _receipt_complete(actual):
                raise ValueError("response_completion_mismatch")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(f"{call_id}:{type(exc).__name__}:{exc}")
    if root is not None:
        try:
            _validate_evaluation_provenance(root, row, result, trajectory_only=trajectory_only)
        except (OSError, ValueError, KeyError, TypeError, InfrastructureError) as exc:
            errors.append(f"evaluation:{type(exc).__name__}:{exc}")
    return errors


def _transfer_context(root, case_id):
    found = None
    for line in (root / "data/transfer/cases.jsonl").read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        if item["case_id"] == case_id:
            if found is not None: raise InfrastructureError("duplicate_transfer_case")
            found = item
    if found is None: raise InfrastructureError("unknown_transfer_case")
    return {"public_case": found,
            "target_requirement": {"id": "description", "text": found["provided_description"]},
            "test_grammar": {}}


def _transfer_procedure(context, call):
    artifacts = []
    for role in ("spec", "invariant"):
        messages = (prompts.specification_messages(context) if role == "spec"
                    else prompts.invariant_messages(context, artifacts[0]))
        receipt = call("transfer." + role, messages)
        text, errors = _text_envelope(receipt["raw"], role)
        artifacts.append({"id": f"a{len(artifacts):04d}", "role": role, "text": text,
                          "raw": receipt["raw"], "call_id": receipt["call_id"], "round": 0,
                          "sequence": len(artifacts), "call_status": receipt["status"],
                          "response_complete": _receipt_complete(receipt), "origin": "model_call",
                          "parse_errors": errors})
    return {"method": "representation_transfer", "artifacts": artifacts, "candidates": [],
            "selected_index": None, "call_ids": [a["call_id"] for a in artifacts],
            "stop_reason": "two_representation_stages", "diagnostics": [],
            "execution_evaluation": "NOT_APPLICABLE"}


def _role_checks(artifacts):
    # These are literal, reviewable text indicators, not semantic labels.
    patterns = {"solidity_fence": r"```\s*(?:solidity|sol)\b",
                "function_declaration": r"\bfunction\s+[A-Za-z_]\w*\s*\(",
                "test_commands": r'\[\s*"(?:read|tx|check|revert)"\s*,',
                "contract_declaration": r"\bcontract\s+[A-Za-z_]\w*\s*\{"}
    result = []
    for artifact in artifacts:
        matched = [name for name, pattern in patterns.items() if re.search(pattern, artifact["text"], flags=re.I)]
        result.append({"artifact_id": artifact["id"], "role": artifact["role"],
                       "contains_code_markers": bool(matched), "code_markers": matched,
                       "parse_errors": artifact["parse_errors"],
                       "response_complete": artifact["response_complete"],
                       "semantic_role_faithfulness": None})
    return result


def _controlled_initial(root, row):
    controls = read_json(root / "configs/recovery_seeds.json")
    cohort = "development" if row.get("cohort") == "development" else "main"
    matches = [item for item in controls["cases"] if item["cohort"] == cohort and item["case_id"] == row["case_id"]]
    if len(matches) != 1: raise InfrastructureError("controlled_case_not_unique")
    case = matches[0]
    if case["requirement_id"] != row["requirement_id"]:
        raise InfrastructureError("controlled_requirement_mismatch")
    seed = case["conditions"][row["condition"]]
    if file_raw_sha(seed["raw"]) != seed["raw_sha256"]:
        raise InfrastructureError("controlled_seed_hash_mismatch")
    return {"raw": seed["raw"], "call_id": "supplied_" + seed["raw_sha256"],
            "status": "supplied", "metadata": {"origin": "frozen_controlled_input"}}


def file_raw_sha(raw):
    return digest(raw.encode("utf-8"))


def _block_namespace(row):
    keys = ("track", "model_id", "case_id", "requirement_id", "seed", "condition", "cohort")
    return "shared_initial:" + digest({k: row.get(k) for k in keys})


def _usable_metrics(evaluation, case, rid, candidate):
    values = metrics(evaluation, case, rid)
    values["raw_behavioral_success"] = values["behavioral_success"]
    values["response_complete"] = candidate["response_complete"]
    # A lucky parseable prefix of a cancelled/truncated response cannot count
    # as a usable delivered result. Its raw execution stays separately visible.
    for key in ("behavioral_success", "strict_requirement_success"):
        values[key] = bool(values[key] and candidate["response_complete"])
    return values


def run_row(root, row, session, run_dir):
    from .dataset import build_public_context
    from vendor_runtime.evm import load_case
    root, run_dir = Path(root), Path(run_dir)
    folder = run_dir / "rows" / row["row_id"]
    previous = row_result(folder / "complete.json", row)
    if previous is not None: return previous
    folder.mkdir(parents=True, exist_ok=True)
    immutable_json(folder / "planned_row.json", row)
    is_transfer = row["track"] == "transfer"
    context = (_transfer_context(root, row["case_id"]) if is_transfer else
               build_public_context(root / row["case_file"], row["requirement_id"]))
    immutable_json(folder / "public_context.json", context)
    trajectory_path = folder / "trajectory_frozen.json"
    if trajectory_path.exists():
        frozen = read_json(trajectory_path)
        if (frozen["row"] != row or frozen["public_context_sha256"] != digest(context)
                or frozen["procedure_sha256"] != digest(frozen["procedure"])):
            raise InfrastructureError("trajectory_integrity_failure")
        procedure = frozen["procedure"]
        errors = validate_call_provenance(run_dir, row, {"procedure": procedure,
                    "trajectory_sha256": digest(procedure), "observers": {}}, root=root, trajectory_only=True)
        if errors:
            raise InfrastructureError("frozen_trajectory_provenance_failure:" + canonical(errors))
    else:
        call = Calls(session, row["row_id"] + ":procedure", row["seed"])
        if is_transfer:
            procedure = _transfer_procedure(context, call)
        else:
            if row["track"] == "recovery":
                initial = _controlled_initial(root, row)
            elif row["method"] == "staged":
                initial = None
            else:
                shared = Calls(session, _block_namespace(row), row["seed"])
                initial = shared("shared.initial", prompts.initial_test_messages(context))
            def evaluate_public(raw):
                result = execute(root, root / row["case_file"], row["requirement_id"], raw, "public")
                return public_view(result)
            procedure = run_procedure(row["method"], context, call, evaluate_public,
                                      read_json(root / "configs/study.json")["max_rounds"], initial=initial)
        frozen = {"row": row, "public_context_sha256": digest(context), "procedure": procedure,
                  "procedure_sha256": digest(procedure), "frozen_utc": now(),
                  "hidden_evaluation_available_to_procedure": False,
                  "observer_available_to_procedure": False}
        immutable_json(trajectory_path, frozen)
    # This boundary is before every hidden evaluation and every observer call.
    procedure_hash = digest(procedure)
    candidate_evaluations = []
    if not is_transfer:
        case = load_case(root / row["case_file"])
        for i, candidate in enumerate(procedure["candidates"]):
            check_stop(root)
            evaluated = execute(root, root / row["case_file"], row["requirement_id"], candidate["raw"], "hidden")
            candidate_evaluations.append({"candidate_index": i, "call_id": candidate["call_id"],
                "metrics": _usable_metrics(evaluated, case, row["requirement_id"], candidate),
                "evaluation_id": evaluated["evaluation_id"]})
    selected = None if is_transfer else candidate_evaluations[procedure["selected_index"]]["metrics"]
    initial_metrics = None if is_transfer else candidate_evaluations[0]["metrics"]
    observers = {}
    for mode in read_json(root / "configs/study.json")["observer_modes"]:
        check_stop(root)
        # Identical namespace and reset ordinal pair random seeds across modes.
        call = Calls(session, row["row_id"] + ":observer", row["seed"])
        observers[mode] = review_artifacts(context, procedure["artifacts"], call, mode)
    if procedure_hash != digest(procedure):
        raise InfrastructureError("posthoc_observation_mutated_frozen_trajectory")
    result = {"status": "complete", "procedure": procedure, "selected_metrics": selected,
              "initial_metrics": initial_metrics, "candidate_evaluations": candidate_evaluations,
              "observers": observers, "role_checks": _role_checks(procedure["artifacts"]),
              "available": True, "trajectory_sha256": procedure_hash,
              "semantic_truth_verified": False, "finished_utc": now()}
    immutable_json(folder / "complete.json", {"row": row, "result": result, "result_sha256": digest(result)})
    append_json(run_dir / "events.jsonl", {"event": "row_complete", "row_id": row["row_id"],
                "track": row["track"], "model_id": row["model_id"], "method": row["method"], "utc": now()})
    return result


def run_rows(root, rows, run_dir, phase, session_class=ModelSession, require_gpu_identity=True):
    root, run_dir = Path(root).resolve(), Path(run_dir).resolve()
    verify_protocol(root)
    run_dir.mkdir(parents=True, exist_ok=True)
    identity = {"phase": phase, "planned_rows_sha256": digest(rows), "planned_count": len(rows),
                "environment": environment_identity(root, include_gpu=require_gpu_identity)}
    immutable_json(run_dir / "run_identity.json", identity)
    planned_ids = {row["row_id"] for row in rows}
    unexpected = [p.parent.name for p in (run_dir / "rows").glob("*/complete.json") if p.parent.name not in planned_ids]
    if unexpected: raise InfrastructureError("unexpected_completed_rows")
    completed = 0
    for row in rows:
        previous = row_result(run_dir / "rows" / row["row_id"] / "complete.json", row)
        if previous is not None:
            errors = validate_call_provenance(run_dir, row, previous, root=root)
            if errors:
                raise InfrastructureError("completed_row_provenance_failure:" + canonical(errors))
            completed += 1
    starting_complete = completed
    started = time.monotonic()
    config = read_json(root / "configs/study.json")
    for model in config["models"]:
        pending = [row for row in rows if row["model_id"] == model["id"]
                   and not (run_dir / "rows" / row["row_id"] / "complete.json").exists()]
        if not pending: continue
        session = session_class(root, model["id"], run_dir / "models" / model["id"])
        try:
            # Lazy worker start permits completing an interrupted row from
            # existing calls without an unnecessary model load.
            for row in pending:
                check_stop(root)
                progress = {"phase": phase, "utc": now(), "completed": completed, "planned": len(rows),
                            "model_id": model["id"], "track": row["track"], "row_id": row["row_id"],
                            "method": row["method"], "current_invocation_elapsed_seconds": time.monotonic() - started,
                            "new_rows_this_invocation": completed - starting_complete}
                atomic_json(root / "workspace/state/progress.json", progress)
                try:
                    result = run_row(root, row, session, run_dir)
                    errors = validate_call_provenance(run_dir, row, result, root=root)
                    if errors:
                        raise InfrastructureError("completed_row_provenance_failure:" + canonical(errors))
                except BaseException as exc:
                    append_json(run_dir / "failures.jsonl", {"row": row, "utc": now(),
                        "kind": "operator_stop" if isinstance(exc, StopRequested) else "infrastructure_or_orchestration_error",
                        "error": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc(),
                        "counted_as_model_failure": False, "resume_same_row": True})
                    raise
                completed += 1
        finally:
            session.close()
    if completed != len(rows): raise InfrastructureError("planned_model_missing_from_run")
    summary = {"phase": phase, "status": "COMPLETE", "planned": len(rows), "completed": completed,
               "utc": now(), "this_invocation_seconds": time.monotonic() - started,
               "new_rows_this_invocation": completed - starting_complete,
               "identity_sha256": digest(identity), "model_quality_gate": False}
    atomic_json(root / "workspace/state/progress.json", summary)
    atomic_json(run_dir / "completion.json", summary)
    return summary


def budget_estimate(root, micro_rows, micro_dir, main_rows):
    """Observed micro costs stratified by model/method/track; no speed promise."""
    values = {}
    receipt_costs = {}
    for path in Path(micro_dir).glob("models/*/calls/*/attempt_*/receipt.json"):
        value = read_json(path)
        seconds = value.get("metadata", {}).get("generation_seconds")
        if isinstance(seconds, (int, float)):
            receipt_costs[value["call_id"]] = receipt_costs.get(value["call_id"], 0) + seconds
    for row in micro_rows:
        result = row_result(Path(micro_dir) / "rows" / row["row_id"] / "complete.json", row)
        if result is None: continue
        ids = set(result["procedure"]["call_ids"])
        ids.update(o["call_id"] for records in result["observers"].values() for o in records)
        seconds = sum(receipt_costs.get(i, 0) for i in ids)
        key = (row["model_id"], row["track"], row["method"])
        values.setdefault(key, []).append(seconds)
    estimates, missing = [], []
    total = 0.0
    for row in main_rows:
        key = (row["model_id"], row["track"], row["method"])
        sample = values.get(key)
        if not sample:
            # Recovery uses the same bounded procedure as natural. This is
            # reported as extrapolation, never disguised as measured recovery.
            sample = values.get((row["model_id"], "natural", row["method"]))
        if not sample:
            missing.append(row["row_id"]); continue
        total += sum(sample) / len(sample)
    for key, sample in sorted(values.items()):
        estimates.append({"model_id": key[0], "track": key[1], "method": key[2], "micro_rows": len(sample),
                          "mean_attributed_generation_seconds": sum(sample) / len(sample)})
    output = {"status": "OBSERVATIONAL_ESTIMATE", "utc": now(), "strata": estimates,
              "main_rows": len(main_rows), "unestimated_rows": len(missing),
              "attributed_generation_hours": total / 3600,
              "notes": ["Shared initial calls are charged to each method, so this estimate double-counts some physical work.",
                        "Uncertainty from task lengths, early stopping, CPU evaluation, model loads, retries and contention is not bounded.",
                        "This is not a completion deadline or a claimed one-week runtime."]}
    atomic_json(Path(root) / "workspace/micro_runtime_estimate.json", output)
    return output
