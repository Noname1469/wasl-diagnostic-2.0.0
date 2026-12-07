"""Plan-denominator analysis of immutable diagnostic trajectories.

No hidden evaluation is used to select a candidate. Behavioral contrasts are
not human semantic truth. Main inference resamples ancestry clusters and is
disabled for incomplete plans/endpoints. Transfer has no execution endpoint.
"""
from __future__ import annotations

import collections
import csv
import gzip
import io
import json
import math
from pathlib import Path
import random

from .common import atomic_json, canonical, digest, read_json
from .runner import validate_call_provenance


METRICS = ("format_valid", "observable", "positive_accepted", "target_detection",
           "behavioral_success", "strict_requirement_success", "requirement_isolated")
ADAPTIVE = ("self_refine_adapted", "self_debug_exec_adapted", "reflexion_adapted")
BASELINE = "independent_resampling"


def _csv(path, rows, columns=None):
    columns = columns or list(dict.fromkeys(k for row in rows for k in row)) or ["no_records"]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: canonical(v) if isinstance(v, (list, dict)) else v for k, v in row.items()})


def _mean(values):
    return sum(values) / len(values) if values else None


def _boolean(value):
    return value if type(value) is bool else None


def _metrics(result, key="selected_metrics"):
    value = (result or {}).get(key)
    return {} if value is None else value


def _quantile(values, probability):
    values = sorted(values)
    position = (len(values) - 1) * probability
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + (values[upper] - values[lower]) * (position - lower)


def bootstrap_mean(values, replicates=10000, seed=20261130):
    """Percentile interval resampling whole preaggregated ancestry clusters."""
    if len(values) < 2:
        return None, None
    rng = random.Random(seed)
    means = [sum(rng.choices(values, k=len(values))) / len(values) for _ in range(replicates)]
    return _quantile(means, .025), _quantile(means, .975)


def paired_sign_permutation(differences, replicates=10000, seed=20261130):
    if len(differences) < 2:
        return None
    observed = abs(sum(differences) / len(differences))
    rng = random.Random(seed)
    extreme = 0
    for _ in range(replicates):
        value = abs(sum(d if rng.getrandbits(1) else -d for d in differences) / len(differences))
        extreme += value >= observed - 1e-14
    return (extreme + 1) / (replicates + 1)


def holm_adjust(p_values):
    """Adjust one prespecified complete family; do not silently drop missing tests."""
    if any(p is None for p in p_values):
        return [None] * len(p_values)
    result, previous = [None] * len(p_values), 0.0
    for rank, (index, p_value) in enumerate(sorted(enumerate(p_values), key=lambda x: x[1])):
        previous = max(previous, min(1.0, (len(p_values) - rank) * p_value))
        result[index] = previous
    return result


def _group_key(row):
    return tuple(row.get(k, "") for k in ("track", "model_id", "method", "condition"))


def _identity(row):
    return {k: row.get(k, "") for k in (
        "row_id", "track", "model_id", "method", "case_id", "requirement_id",
        "seed", "condition", "ancestry_cluster", "source_family",
    )}


def _planned_result(root, run_dir, planned):
    loaded, integrity = {}, []
    ids = set()
    for row in planned:
        row_id = row.get("row_id")
        if not isinstance(row_id, str) or not row_id or Path(row_id).name != row_id or row_id in {".", ".."}:
            raise ValueError("Invalid row_id in frozen plan")
        if row_id in ids:
            raise ValueError("Duplicate planned row_id: " + row_id)
        ids.add(row_id)
        path = run_dir / "rows" / row_id / "complete.json"
        if not path.exists():
            integrity.append({"row_id": row_id, "state": "missing", "detail": "No complete.json"})
            continue
        try:
            if not path.resolve().is_relative_to(run_dir.resolve()):
                raise ValueError("Completion escaped run directory")
            envelope = read_json(path)
            if envelope["row"] != row:
                raise ValueError("Frozen row identity mismatch")
            if digest(envelope["result"]) != envelope["result_sha256"]:
                raise ValueError("Result SHA256 mismatch")
            if envelope["result"].get("status") != "complete":
                raise ValueError("Non-complete result in complete envelope")
            for key in ("selected_metrics", "initial_metrics"):
                value = envelope["result"].get(key)
                if value is not None and not isinstance(value, dict):
                    raise ValueError("Invalid metrics envelope: " + key)
            provenance_errors = validate_call_provenance(run_dir, row, envelope["result"], root=root)
            if provenance_errors:
                raise ValueError("call_provenance_failure:" + canonical(provenance_errors))
            loaded[row_id] = envelope["result"]
            integrity.append({"row_id": row_id, "state": "verified", "detail": ""})
        except (ValueError, KeyError, TypeError, OSError) as error:
            integrity.append({"row_id": row_id, "state": "invalid", "detail": str(error)})
    extras = sorted(p.parent.name for p in (run_dir / "rows").glob("*/complete.json") if p.parent.name not in ids)
    return loaded, integrity, extras


def _metric_counts(rows, loaded, metric):
    values = [_boolean(_metrics(loaded.get(r["row_id"])).get(metric)) for r in rows]
    observed = sum(v is not None for v in values)
    successes = sum(v is True for v in values)
    unknown = len(rows) - observed
    return {"successes": successes, "observed": observed, "planned": len(rows), "unknown": unknown,
            "observed_rate": successes / observed if observed else None,
            "planned_lower_bound": successes / len(rows) if rows else None,
            "planned_upper_bound": (successes + unknown) / len(rows) if rows else None}


def _clusters(rows, loaded, metric):
    clusters = collections.defaultdict(list)
    for row in rows:
        cluster = row.get("ancestry_cluster")
        if not cluster:
            raise ValueError("Missing ancestry_cluster for primary natural row")
        clusters[cluster].append(row)
    details = [{"ancestry_cluster": c, **_metric_counts(rs, loaded, metric)} for c, rs in sorted(clusters.items())]
    return details


def _stats_seed(base, label):
    return (int(base) + int(digest(label)[:12], 16)) % (2 ** 63)


def _primary(planned, loaded, complete, settings):
    natural = [r for r in planned if r["track"] == "natural"]
    models = sorted({r["model_id"] for r in natural})
    primary_rows, cluster_rows, comparisons = [], [], []
    replicates, permutations = int(settings.get("bootstrap_replicates", 10000)), int(settings.get("permutation_replicates", 10000))
    seed = int(settings.get("seed", 20261130))
    all_endpoints = all(_boolean(_metrics(loaded.get(r["row_id"])).get("behavioral_success")) is not None for r in natural)
    infer = bool(complete and natural and all_endpoints)
    for model in models:
        model_rows = [r for r in natural if r["model_id"] == model]
        for method in sorted({r["method"] for r in model_rows}):
            rows = [r for r in model_rows if r["method"] == method]
            details = _clusters(rows, loaded, "behavioral_success")
            cluster_rows.extend({"model_id": model, "method": method, **d} for d in details)
            scores = [d["observed_rate"] for d in details if not d["unknown"]]
            full = len(scores) == len(details)
            ci = bootstrap_mean(scores, replicates, _stats_seed(seed, [model, method])) if infer and full else (None, None)
            primary_rows.append({"model_id": model, "method": method, **_metric_counts(rows, loaded, "behavioral_success"),
                "ancestry_clusters": len(details), "complete_clusters": len(scores),
                "cluster_macro": _mean(scores) if full else None,
                "cluster_macro_lower_bound": _mean([d["planned_lower_bound"] for d in details]),
                "cluster_macro_upper_bound": _mean([d["planned_upper_bound"] for d in details]),
                "ci95_low": ci[0], "ci95_high": ci[1], "inference_enabled": infer and full and len(scores) >= 2})
        for method in ADAPTIVE:
            pair_key = lambda r: (r["case_id"], r["requirement_id"], r["seed"], r.get("condition", ""))
            left_rows = [r for r in model_rows if r["method"] == method]
            right_rows = [r for r in model_rows if r["method"] == BASELINE]
            left = {pair_key(r): r for r in left_rows}
            right = {pair_key(r): r for r in right_rows}
            aligned = bool(left and right and left.keys() == right.keys()
                           and len(left) == len(left_rows) and len(right) == len(right_rows))
            cluster_differences = collections.defaultdict(list)
            if aligned:
                for key in sorted(left):
                    a, b = left[key], right[key]
                    if a["ancestry_cluster"] != b["ancestry_cluster"]:
                        aligned = False
                        break
                    av = _boolean(_metrics(loaded.get(a["row_id"])).get("behavioral_success"))
                    bv = _boolean(_metrics(loaded.get(b["row_id"])).get("behavioral_success"))
                    if av is None or bv is None:
                        aligned = False
                        break
                    cluster_differences[a["ancestry_cluster"]].append(int(av) - int(bv))
            differences = [_mean(ds) for _, ds in sorted(cluster_differences.items())] if aligned else []
            eligible = infer and aligned and len(differences) >= 2
            sample_seed = _stats_seed(seed, [model, method, BASELINE])
            ci = bootstrap_mean(differences, replicates, sample_seed) if eligible else (None, None)
            comparisons.append({"model_id": model, "method": method, "comparator": BASELINE,
                "endpoint": "behavioral_success", "planned_pairs": len(left), "pairing_complete": aligned,
                "ancestry_clusters": len(differences), "cluster_macro_difference": _mean(differences),
                "ci95_low": ci[0], "ci95_high": ci[1],
                "p_raw": paired_sign_permutation(differences, permutations, sample_seed + 1) if eligible else None,
                "p_holm": None, "inference_enabled": eligible,
                "skip_reason": "" if eligible else "incomplete_plan_endpoint_pairing_or_fewer_than_two_clusters"})
    adjusted = holm_adjust([r["p_raw"] for r in comparisons])
    for result, p_adjusted in zip(comparisons, adjusted):
        result["p_holm"] = p_adjusted
        result["holm_family_size"] = len(comparisons)
        result["holm_family_complete"] = all(r["p_raw"] is not None for r in comparisons)
    return primary_rows, cluster_rows, comparisons, infer


def _costs(run_dir, planned, loaded):
    physical, by_call, request_paths, errors = [], collections.defaultdict(list), {}, []
    for folder in sorted((run_dir / "models").glob("*/calls/*")):
        model_id, call_id = folder.parent.parent.name, folder.name
        request_path = folder / "logical_request.json"
        try:
            request = read_json(request_path)
            request_paths[(model_id, call_id)] = request_path
            stage = request["stage"]
        except (OSError, ValueError, KeyError, TypeError) as error:
            stage = "unknown"
            errors.append({"path": str(request_path.relative_to(run_dir)), "error": str(error)})
        category = "observer" if stage.startswith("observer") else "procedure"
        for attempt in sorted(folder.glob("attempt_*")):
            receipt_path = attempt / "receipt.json"
            failure_path = attempt / "infrastructure_failure.json"
            if not receipt_path.exists() and not failure_path.exists():
                errors.append({"path": str(attempt.relative_to(run_dir)), "error": "unfinished_attempt_without_receipt"})
            try:
                receipt = read_json(receipt_path) if receipt_path.exists() else {}
                failure = read_json(failure_path) if failure_path.exists() else {}
                if receipt and receipt.get("call_id") != call_id:
                    raise ValueError("receipt call_id does not match path")
                metadata = receipt.get("metadata", {})
                item = {"model_id": model_id, "call_id": call_id, "attempt": attempt.name,
                        "category": category, "stage": stage, "status": receipt.get("status", "infrastructure_failure_without_result" if failure else "unfinished_attempt_without_receipt"),
                        "has_receipt": bool(receipt), "infrastructure_failure": bool(failure),
                        "generation_seconds": metadata.get("generation_seconds"), "input_tokens": metadata.get("input_tokens"),
                        "output_tokens": metadata.get("output_tokens"), "failure_elapsed_seconds": failure.get("elapsed_seconds"),
                        "path": str(attempt.relative_to(run_dir))}
                for key in ("generation_seconds", "input_tokens", "output_tokens"):
                    value = item[key]
                    if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
                        raise ValueError("Invalid cost value " + key)
                physical.append(item)
                by_call[(model_id, call_id)].append(item)
            except (OSError, ValueError, TypeError, OverflowError) as error:
                errors.append({"path": str(attempt.relative_to(run_dir)), "error": str(error)})

    def totals(items):
        out = {"physical_attempts": len(items), "infrastructure_failure_attempts": sum(r["infrastructure_failure"] for r in items)}
        for key in ("generation_seconds", "input_tokens", "output_tokens"):
            out[key + "_known_sum"] = sum(r[key] for r in items if r[key] is not None)
            out[key + "_missing_attempts"] = sum(r[key] is None for r in items)
        return out

    groups = collections.defaultdict(list)
    for item in physical:
        groups[(item["model_id"], item["category"])].append(item)
    summaries = [{"model_id": key[0], "category": key[1],
                  "unique_logical_calls": len({r["call_id"] for r in items}),
                  "additional_physical_attempts": len(items) - len({r["call_id"] for r in items}), **totals(items)}
                 for key, items in sorted(groups.items())]
    attributed = []
    for row in planned:
        result = loaded.get(row["row_id"])
        if result is None:
            continue
        procedure_ids = set(result.get("procedure", {}).get("call_ids", []))
        observer_ids = {r["call_id"] for rs in result.get("observers", {}).values() for r in rs}
        for category, all_ids in (("procedure", procedure_ids), ("observer", observer_ids)):
            supplied = {i for i in all_ids if i.startswith("supplied_")}
            ids = all_ids - supplied
            items = [p for call_id in ids for p in by_call.get((row["model_id"], call_id), [])]
            attributed.append({**_identity(row), "category": category, "unique_referenced_ids": len(ids),
                "supplied_control_ids_without_model_generation": sorted(supplied),
                "referenced_ids_without_physical_receipt": sorted(i for i in ids if (row["model_id"], i) not in by_call),
                "shared_calls_may_be_attributed_to_multiple_rows": True, **totals(items)})
    return physical, summaries, attributed, request_paths, errors


def _request_payload(path):
    if path is None:
        return None
    try:
        messages = read_json(path)["messages"]
        return json.loads(next(m["content"] for m in reversed(messages) if m["role"] == "user"))
    except (OSError, ValueError, KeyError, StopIteration, TypeError):
        return None


def _annotations(out, planned, loaded, request_paths):
    folder = out / "annotation"
    folder.mkdir(exist_ok=True)
    names = ("artifacts_blind.jsonl.gz", "review_contexts_phase1.jsonl.gz", "review_responses_phase2.jsonl.gz", "private_index.jsonl.gz")
    handles = [io.TextIOWrapper(gzip.GzipFile(filename=str(folder / name), mode="wb", mtime=0),
                               encoding="utf-8") for name in names]
    artifacts_file, contexts_file, responses_file, index_file = handles
    seen_artifacts, counts = set(), {"artifact_cards": 0, "review_cards": 0, "contexts_unavailable": 0, "human_annotations_completed": 0}
    def write(handle, value):
        handle.write(canonical(value) + "\n")
    try:
        for row in planned:
            result = loaded.get(row["row_id"])
            if result is None:
                continue
            procedure = result.get("procedure", {})
            reviews = [review for group in result.get("observers", {}).values() for review in group]
            ids = procedure.get("call_ids", []) + [r["call_id"] for r in reviews]
            payload = next((p for p in (_request_payload(request_paths.get((row["model_id"], i))) for i in ids) if p), None)
            public = {k: payload[k] for k in ("public_case", "target_requirement", "test_grammar") if payload and k in payload}
            for artifact in procedure.get("artifacts", []):
                body = {"role": artifact["role"], "text": artifact["text"], "public_context": public,
                        "context_available": bool(public)}
                if "public_evaluation" in artifact:
                    body["public_evaluation"] = artifact["public_evaluation"]
                card_id = "artifact-" + digest(body)[:24]
                if card_id not in seen_artifacts:
                    write(artifacts_file, {"card_id": card_id, **body, "human": {
                        "reviewer": None, "role_conformance": None, "requirement_faithfulness": None,
                        "extra_obligations": None, "uncertainty": None, "rationale": None}})
                    counts["artifact_cards"] += 1
                    counts["contexts_unavailable"] += not bool(public)
                    seen_artifacts.add(card_id)
                write(index_file, {"card_id": card_id, **_identity(row), "artifact_id": artifact["id"],
                                   "call_id": artifact.get("call_id"), "kind": "intrinsic_artifact"})
            for review in reviews:
                payload = _request_payload(request_paths.get((row["model_id"], review["call_id"])))
                card_id = "review-" + digest([row["row_id"], review["call_id"], review.get("mode")])[:24]
                context = {k: payload[k] for k in ("public_case", "target_requirement", "test_grammar",
                    "target_artifact", "visible_artifacts", "allowed_dependencies", "review_mode") if payload and k in payload}
                write(contexts_file, {"card_id": card_id, "context_available": bool(context), "context": context,
                    "human": {"reviewer": None, "independent_faithfulness": None, "independent_rationale": None}})
                write(responses_file, {"card_id": card_id, "recorded_response": review.get("raw"),
                    "human": {"verdict_correct": None, "reason_correct": None, "evidence_address_correct": None,
                              "dependencies_correct": None, "rationale": None}})
                write(index_file, {"card_id": card_id, **_identity(row), "artifact_id": review.get("artifact_id"),
                                   "call_id": review["call_id"], "mode": review.get("mode"), "kind": "contextual_review"})
                counts["review_cards"] += 1
                counts["contexts_unavailable"] += not bool(context)
    finally:
        for handle in handles:
            handle.close()
    atomic_json(folder / "README.json", {**counts,
        "status": "UNANNOTATED", "phase_order": ["independent_context_judgment", "reveal_recorded_review"],
        "blinding": "method_model_seed_condition kept in private_index; original source/artifact text may reveal origin",
        "intrinsic_deduplication": "same role/text/public context only; contextual judgments are not transferred across different contexts",
        "pending_context_cards_must_not_be_scored": True})
    return counts


def _figures(out, primary, completed):
    path = out / "natural_behavioral_success.png"
    if path.exists():
        path.unlink()  # Derived report only: do not leave a figure from an older analysis.
    if not completed:
        return {"status": "SKIPPED_NO_COMPLETED_DATA", "paths": []}
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return {"status": "SKIPPED_MATPLOTLIB_UNAVAILABLE", "paths": []}
    usable = [r for r in primary if r["cluster_macro"] is not None]
    if not usable:
        return {"status": "SKIPPED_INCOMPLETE_PRIMARY_ENDPOINTS", "paths": []}
    models = sorted({r["model_id"] for r in usable})
    figure, axes = plt.subplots(len(models), 1, figsize=(10, max(3, 3 * len(models))), squeeze=False)
    for axis, model in zip(axes[:, 0], models):
        rows = [r for r in usable if r["model_id"] == model]
        axis.barh([r["method"] for r in rows], [r["cluster_macro"] for r in rows], color="#346a91")
        axis.set_xlim(0, 1)
        axis.set_title(model)
        axis.set_xlabel("Ancestry-cluster macro behavioral success")
    figure.suptitle("Natural track: bounded behavioral contrasts, not semantic truth")
    figure.tight_layout()
    figure.savefig(path, dpi=160, bbox_inches="tight")
    plt.close(figure)
    return {"status": "GENERATED_FROM_RECORDED_DATA", "paths": [path.name]}


def analyze(root: Path, run_dir: Path, planned_rows: list[dict]) -> dict:
    root, run_dir = Path(root).resolve(), Path(run_dir).resolve()
    out = run_dir / "analysis"
    out.mkdir(parents=True, exist_ok=True)
    settings_path = root / "configs/study.json"
    settings = read_json(settings_path).get("statistics", {}) if settings_path.exists() else {}
    planned = sorted(planned_rows, key=lambda r: r["row_id"])
    loaded, integrity, extras = _planned_result(root, run_dir, planned)
    complete = bool(planned) and len(loaded) == len(planned) and not extras
    rows_table, endpoints, role_rows, observer_rows, errors, candidate_rows = [], [], [], [], [], []
    groups, seed_groups = collections.defaultdict(list), collections.defaultdict(list)
    recovery_rows = []
    for row in planned:
        result = loaded.get(row["row_id"])
        metrics = _metrics(result)
        rows_table.append({**_identity(row), "completed": result is not None,
            "available": _boolean(result.get("available")) if result else None,
            **{metric: _boolean(metrics.get(metric)) if row["track"] != "transfer" else None for metric in METRICS},
            "semantic_truth_verified": False,
            "stop_reason": result.get("procedure", {}).get("stop_reason") if result else None})
        groups[_group_key(row)].append(row)
        seed_groups[tuple(row.get(k, "") for k in ("track", "model_id", "method", "condition", "case_id", "requirement_id"))].append(row)
        if result is None:
            continue
        evaluated = {e["candidate_index"]: e for e in result.get("candidate_evaluations", [])}
        procedure = result.get("procedure", {})
        for index, candidate in enumerate(procedure.get("candidates", [])):
            observation = candidate.get("public_evaluation", {})
            evaluation = evaluated.get(index, {})
            hidden = evaluation.get("metrics") or {}
            prefix = {**_identity(row), "candidate_index": index, "call_id": candidate.get("call_id"),
                      "artifact_id": candidate.get("artifact_id")}
            candidate_rows.append({**prefix, "round": candidate.get("round"),
                "selected": index == procedure.get("selected_index"),
                "call_status": candidate.get("call_status"), "response_complete": candidate.get("response_complete"),
                "public_pass": observation.get("public_pass"), "public_status": observation.get("status"),
                "public_evaluation_id": observation.get("evaluation_id"),
                "hidden_evaluation_id": evaluation.get("evaluation_id"),
                **{metric: _boolean(hidden.get(metric)) for metric in METRICS},
                "hidden_metrics_used_for_selection": False, "semantic_truth_verified": False})
            for error in observation.get("errors", []):
                errors.append({**prefix, "source": "public_validator", "error": error})
            for execution_index, execution in enumerate(observation.get("execution", [])):
                for test in execution.get("tests", []):
                    if test.get("status") != "passed":
                        errors.append({**prefix, "source": "public_execution_test", "execution_index": execution_index,
                            "test_id": test.get("id"), "error": {"status": test.get("status"), "detail": test.get("error")}})
                for oracle in execution.get("oracles", []):
                    if oracle.get("status") in {"failed", "invalid"}:
                        errors.append({**prefix, "source": "public_execution_oracle", "execution_index": execution_index,
                            "oracle_id": oracle.get("id"), "error": oracle})
        for role in result.get("role_checks", []):
            role_rows.append({**_identity(row), **role,
                "prose_code_marker_present": role.get("role") in {"spec", "invariant"} and role.get("contains_code_markers") is True,
                "semantic_correctness": None})
            for error in role.get("parse_errors", []):
                errors.append({**_identity(row), "source": "role", "artifact_id": role.get("artifact_id"), "error": error})
        for diagnosis in result.get("procedure", {}).get("diagnostics", []):
            errors.append({**_identity(row), "source": "procedure", "call_id": diagnosis.get("call_id"), "error": diagnosis})
        for mode, reviews in result.get("observers", {}).items():
            for review in reviews:
                validation = review.get("validation", {})
                observer_rows.append({**_identity(row), "mode": mode, "artifact_id": review.get("artifact_id"),
                    "role": review.get("role"), "call_id": review.get("call_id"), "verdict": review.get("verdict"),
                    "confidence_uncalibrated": review.get("confidence"), "decisive": review.get("decisive"),
                    **{k: validation.get(k) for k in ("json_valid", "schema_valid", "binding_valid", "contract_valid", "response_complete")},
                    "semantic_accuracy": None, "all_errors": validation.get("all_errors", []),
                    "quote_matches_other_visible_artifacts": validation.get("quote_matches_other_visible_artifacts", [])})
                for error in validation.get("all_errors", []):
                    errors.append({**_identity(row), "source": "observer", "mode": mode,
                                   "artifact_id": review.get("artifact_id"), "call_id": review.get("call_id"), "error": error})
        if row["track"] == "recovery":
            before = _boolean(_metrics(result, "initial_metrics").get("behavioral_success"))
            after = _boolean(metrics.get("behavioral_success"))
            known = before is not None and after is not None
            recovery_rows.append({**_identity(row), "initial_behavioral_success": before,
                "selected_behavioral_success": after, "pair_known": known,
                "recovered": (not before and after) if known else None,
                "regressed": (before and not after) if known else None})
    for key, members in sorted(groups.items()):
        identifiers = dict(zip(("track", "model_id", "method", "condition"), key))
        for metric in METRICS:
            if key[0] == "transfer":
                continue
            endpoints.append({**identifiers, "metric": metric, **_metric_counts(members, loaded, metric),
                "completed": sum(r["row_id"] in loaded for r in members)})
    primary, clusters, comparisons, infer = _primary(planned, loaded, complete, settings)
    families = []
    family_groups = collections.defaultdict(list)
    for row in planned:
        if row["track"] == "natural":
            family_groups[(row["model_id"], row["method"], row.get("source_family", "unknown"))].append(row)
    for (model, method, family), members in sorted(family_groups.items()):
        details = _clusters(members, loaded, "behavioral_success")
        families.append({"model_id": model, "method": method, "source_family": family,
            **_metric_counts(members, loaded, "behavioral_success"), "ancestry_clusters": len(details),
            "cluster_macro_lower_bound": _mean([d["planned_lower_bound"] for d in details]),
            "cluster_macro_upper_bound": _mean([d["planned_upper_bound"] for d in details]),
            "inference": "descriptive_only_shared_source_ancestry"})
    seed_rows = []
    for key, members in sorted(seed_groups.items()):
        if key[0] == "transfer":
            continue
        counts = _metric_counts(members, loaded, "behavioral_success")
        seed_rows.append({**dict(zip(("track", "model_id", "method", "condition", "case_id", "requirement_id"), key)),
            **counts, "mixed_observed_seed_outcomes": 0 < counts["successes"] < counts["observed"],
            "planned_seeds": sorted({r["seed"] for r in members})})
    physical, cost_summary, attributed, request_paths, cost_errors = _costs(run_dir, planned, loaded)
    recovery_groups = collections.defaultdict(list)
    for pair in recovery_rows:
        recovery_groups[(pair["model_id"], pair["method"], pair["condition"])].append(pair)
    recovery_plan = collections.defaultdict(list)
    for row in planned:
        if row["track"] == "recovery":
            recovery_plan[(row["model_id"], row["method"], row.get("condition", ""))].append(row)
    recovery_summary = []
    # Iterate the frozen plan, including groups with no admitted completion.
    # Otherwise a stopped run silently removes entire recovery conditions from
    # this table even though endpoint_rates retains their planned denominators.
    for (model, method, condition), members in sorted(recovery_plan.items()):
        pairs = recovery_groups[(model, method, condition)]
        failed_initial = [p for p in pairs if p["initial_behavioral_success"] is False]
        correct_initial = [p for p in pairs if p["initial_behavioral_success"] is True]
        failed_observed = [p for p in failed_initial if p["pair_known"]]
        correct_observed = [p for p in correct_initial if p["pair_known"]]
        recovered, regressed = sum(p["recovered"] is True for p in pairs), sum(p["regressed"] is True for p in pairs)
        recovery_summary.append({"model_id": model, "method": method, "condition": condition,
            "planned": len(members), "completed": len(pairs),
            "missing_or_invalid_rows": len(members) - len(pairs),
            "failed_initial_known": len(failed_initial),
            "failed_initial_with_known_final": len(failed_observed), "recovered": recovered,
            "conditional_recovery_rate": recovered / len(failed_observed) if failed_observed else None,
            "correct_initial_known": len(correct_initial), "correct_initial_with_known_final": len(correct_observed),
            "regressed": regressed, "conditional_regression_rate": regressed / len(correct_observed) if correct_observed else None,
            "completed_initial_or_final_unknown": sum(not p["pair_known"] for p in pairs),
            "initial_or_final_unknown": len(members) - len(failed_observed) - len(correct_observed),
            "conditional_rates_use_known_pairs_only": True,
            "semantic_truth_verified": False})
    for name, data in (("row_outcomes", rows_table), ("candidate_outcomes", candidate_rows),
        ("completion_integrity", integrity), ("endpoint_rates", endpoints),
        ("primary_cluster_macro", primary), ("ancestry_cluster_rates", clusters), ("primary_paired_comparisons", comparisons),
        ("source_family_sensitivity", families), ("seed_stability", seed_rows), ("recovery_regression_pairs", recovery_rows),
        ("recovery_regression_summary", recovery_summary),
        ("role_checks", role_rows), ("observer_checks", observer_rows), ("all_recorded_errors", errors),
        ("physical_call_attempts", physical), ("physical_cost_summary", cost_summary), ("attributed_row_costs", attributed),
        ("cost_integrity_errors", cost_errors)):
        _csv(out / (name + ".csv"), data)
    annotation = _annotations(out, planned, loaded, request_paths)
    figures = _figures(out, primary, len(loaded))
    summary = {
        "status": "ANALYSIS_COMPLETE" if complete else "PARTIAL_ANALYSIS",
        "planned_rows": len(planned), "verified_completed_rows": len(loaded),
        "missing_or_invalid_rows": len(planned) - len(loaded), "unplanned_completion_ids": extras,
        "plan_complete": complete, "primary_inference_enabled": infer,
        "holm_family_size": len(comparisons), "holm_family_complete": bool(comparisons) and all(c["p_holm"] is not None for c in comparisons),
        "natural_ancestry_clusters": len({r["ancestry_cluster"] for r in planned if r["track"] == "natural"}),
        "source_families": sorted({r.get("source_family", "") for r in planned if r["track"] == "natural"}),
        "scope": "external_exploratory_not_pristine_holdout; author operationalized bounded behavioral contrasts",
        "semantic_truth_verified": False, "human_adjudication": "PENDING",
        "transfer_execution_metrics": "NOT_APPLICABLE_NOT_POOLED",
        "costs": {"physical_attempts": len(physical), "integrity_errors": len(cost_errors),
                  "attribution_warning": "Do not sum attributed method/row costs; shared initial calls appear in multiple rows. Physical receipt totals are unique."},
        "annotation": annotation, "figures": figures,
        "files": sorted({str(p.relative_to(run_dir)) for p in out.rglob("*") if p.is_file()}
                        | {"analysis/summary.json"}),
    }
    atomic_json(out / "summary.json", summary)
    return summary
