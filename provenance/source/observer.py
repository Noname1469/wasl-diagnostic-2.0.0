"""Read-only, target-bound review with a multi-error contract audit.

Observer confidence is an uncalibrated self-report. This validator checks
syntax, declared fields, evidence addressing and temporal dependencies. It
does not manufacture semantic labels or affect procedure continuation.
"""
from __future__ import annotations

import copy
import math
import re

from . import prompts
from .procedures import strict_json_object, _receipt_complete


REVIEW_FIELDS = frozenset({
    "id", "verdict", "reason", "artifact_quote", "requirement_quote",
    "confidence", "depends_on",
})
VERDICTS = frozenset({"faithful", "fault", "uncertain"})


def _visible(artifact: dict, sequence: int) -> dict:
    visible = {
        "id": artifact["id"], "role": artifact["role"], "text": artifact["text"],
        "sequence": sequence,
        "response_complete": artifact.get("response_complete", True),
    }
    if "public_evaluation" in artifact:
        prompts._assert_public(artifact["public_evaluation"], "public_evaluation")
        visible["public_evaluation"] = copy.deepcopy(artifact["public_evaluation"])
    return visible


def select_review_targets(artifacts: list[dict]) -> list[dict]:
    """Last actual artifact per role, respecting an explicitly selected test."""
    latest, positions, seen = {}, {}, set()
    selected_test = None
    for sequence, artifact in enumerate(artifacts):
        if not isinstance(artifact, dict) or not all(isinstance(artifact.get(k), str)
                                                    for k in ("id", "role", "text")):
            raise ValueError("Each artifact requires string id, role and text")
        if not artifact["id"] or not artifact["role"] or artifact["id"] in seen:
            raise ValueError("Artifact IDs must be nonempty and unique; role must be nonempty")
        seen.add(artifact["id"])
        positions[artifact["id"]] = sequence
        latest[artifact["role"]] = artifact
        if artifact["role"] == "test" and artifact.get("is_selected") is True:
            if selected_test is not None:
                raise ValueError("At most one test artifact may be selected")
            selected_test = artifact
    if selected_test is not None:
        latest["test"] = selected_test
    return sorted(latest.values(), key=lambda a: positions[a["id"]])


def validate_review(raw: str, target: dict, requirement_text: str,
                    visible_artifacts: list[dict], allowed_dependencies: list[str],
                    response_complete=True) -> dict:
    """Collect every assessable violation, rather than only the first one."""
    schema_errors, binding_errors, transport_errors = [], [], []
    if not response_complete:
        transport_errors.append("response_incomplete")
    try:
        parsed = strict_json_object(raw)
    except (ValueError, TypeError, RecursionError) as error:
        errors = transport_errors + [f"json_parse: {error}"]
        return {
            "parsed": None, "json_valid": False, "schema_valid": False,
            "binding_assessable": False, "binding_valid": False,
            "response_complete": bool(response_complete), "contract_valid": False,
            "schema_errors": [f"json_parse: {error}"], "binding_errors": [],
            "transport_errors": transport_errors, "all_errors": errors,
            "semantic_correctness": None, "confidence_calibrated": False,
            "quote_matches_other_visible_artifacts": [],
            "quote_matches_target_after_whitespace_normalization": False,
        }
    keys = set(parsed)
    if keys != REVIEW_FIELDS:
        if REVIEW_FIELDS - keys:
            schema_errors.append("missing_keys: " + ",".join(sorted(REVIEW_FIELDS - keys)))
        if keys - REVIEW_FIELDS:
            schema_errors.append("extra_keys: " + ",".join(sorted(keys - REVIEW_FIELDS)))
    for field in ("id", "verdict", "reason", "artifact_quote", "requirement_quote"):
        if not isinstance(parsed.get(field), str):
            schema_errors.append(f"type:{field}: expected string")
    verdict = parsed.get("verdict")
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        schema_errors.append("verdict: expected faithful, fault or uncertain")
    for field, limit in (("reason", 600), ("artifact_quote", 200), ("requirement_quote", 200)):
        value = parsed.get(field)
        if isinstance(value, str) and len(value.encode("utf-8")) > limit:
            schema_errors.append(f"length:{field}: exceeds {limit} UTF-8 bytes")
    if isinstance(parsed.get("reason"), str) and not parsed["reason"].strip():
        schema_errors.append("reason: must be nonempty")
    confidence = parsed.get("confidence")
    if type(confidence) not in (int, float) or not 0 <= confidence <= 1 or not math.isfinite(confidence):
        schema_errors.append("confidence: expected finite number in [0,1]")
    dependencies = parsed.get("depends_on")
    dependency_strings = isinstance(dependencies, list) and all(isinstance(x, str) for x in dependencies)
    if not dependency_strings:
        schema_errors.append("depends_on: expected array of strings")
    elif len(dependencies) != len(set(dependencies)):
        schema_errors.append("depends_on: duplicate IDs")

    if isinstance(parsed.get("id"), str) and parsed["id"] != target["id"]:
        binding_errors.append("target_id_mismatch")
    quote = parsed.get("artifact_quote")
    requirement_quote = parsed.get("requirement_quote")
    if isinstance(quote, str):
        if quote and quote not in target["text"]:
            binding_errors.append("artifact_quote_not_exact_target_substring")
        if not quote.strip() and verdict in ("faithful", "fault"):
            binding_errors.append("artifact_quote_required_for_decisive_verdict")
    if isinstance(requirement_quote, str):
        if requirement_quote and requirement_quote not in requirement_text:
            binding_errors.append("requirement_quote_not_exact_substring")
        if not requirement_quote.strip() and verdict in ("faithful", "fault"):
            binding_errors.append("requirement_quote_required_for_decisive_verdict")
    if dependency_strings:
        permitted = set(allowed_dependencies)
        for dependency in dict.fromkeys(dependencies):
            if dependency not in permitted:
                binding_errors.append(f"dependency_not_allowed:{dependency}")
    binding_assessable = (
        isinstance(parsed.get("id"), str) and isinstance(quote, str)
        and isinstance(requirement_quote, str) and dependency_strings
    )
    other_matches = [a["id"] for a in visible_artifacts
                     if a["id"] != target["id"] and isinstance(quote, str)
                     and quote and quote in a["text"]]
    normalize = lambda text: re.sub(r"\s+", " ", text).strip()
    normalized_match = bool(isinstance(quote, str) and quote.strip()
                            and normalize(quote) in normalize(target["text"]))
    errors = transport_errors + schema_errors + binding_errors
    return {
        "parsed": parsed, "json_valid": True, "schema_valid": not schema_errors,
        "binding_assessable": binding_assessable,
        "binding_valid": binding_assessable and not binding_errors,
        "response_complete": bool(response_complete), "contract_valid": not errors,
        "schema_errors": schema_errors, "binding_errors": binding_errors,
        "transport_errors": transport_errors, "all_errors": errors,
        "semantic_correctness": None, "confidence_calibrated": False,
        "quote_matches_other_visible_artifacts": other_matches,
        "quote_matches_target_after_whitespace_normalization": normalized_match,
    }


def review_artifacts(context, artifacts, call, mode="full_context") -> list[dict]:
    """Review real artifacts, with no writes to the procedure or input objects.

    full_context retains all historical artifacts so a feedback statement is
    not evaluated against a substituted later candidate. Only the latest
    target of each role (or selected final test) receives an observer call.
    target_only exposes no other artifact, hence permits no dependency IDs.
    A target test's own public observation is retained in both modes. Full
    context additionally reveals prior candidates and their public observations.
    """
    if mode not in {"full_context", "target_only"}:
        raise ValueError("Unknown observer mode")
    public = prompts.public_context(context)
    requirement = public["target_requirement"].get("text")
    if not isinstance(requirement, str) or not requirement.strip():
        raise ValueError("target_requirement.text must be a nonempty string")
    targets = select_review_targets(artifacts)
    positions = {a["id"]: i for i, a in enumerate(artifacts)}
    all_visible = [_visible(a, i) for i, a in enumerate(artifacts)]
    results = []
    for artifact in targets:
        target = _visible(artifact, positions[artifact["id"]])
        if mode == "full_context":
            visible = copy.deepcopy(all_visible)
            dependencies = [a["id"] for a in artifacts if positions[a["id"]] < positions[artifact["id"]]]
        else:
            visible, dependencies = [copy.deepcopy(target)], []
        receipt = call(f"observer.{mode}.{artifact['role']}.{artifact['id']}",
                       prompts.observer_messages(context, target, visible, dependencies, mode))
        if not isinstance(receipt, dict) or not isinstance(receipt.get("raw"), str):
            raise TypeError("Observer call must return a recorded raw string")
        if not isinstance(receipt.get("call_id"), str) or not receipt["call_id"]:
            raise TypeError("Observer call_id must identify its recorded call")
        if not isinstance(receipt.get("status"), str) or not isinstance(receipt.get("metadata"), dict):
            raise TypeError("Observer receipt must contain status and metadata")
        validation = validate_review(receipt["raw"], target, requirement, visible,
                                     dependencies, _receipt_complete(receipt))
        parsed = validation["parsed"]
        results.append({
            "artifact_id": artifact["id"], "role": artifact["role"],
            "mode": mode, "call_id": receipt["call_id"], "raw": receipt["raw"],
            "call_status": receipt["status"], "metadata": copy.deepcopy(receipt["metadata"]),
            "visible_artifact_ids": [a["id"] for a in visible],
            "allowed_dependencies": dependencies, "parsed": parsed,
            "validation": validation,
            "verdict": parsed.get("verdict") if parsed else None,
            "confidence": parsed.get("confidence") if parsed else None,
            "decisive": bool(validation["contract_valid"] and parsed["verdict"] != "uncertain"),
        })
    return results
