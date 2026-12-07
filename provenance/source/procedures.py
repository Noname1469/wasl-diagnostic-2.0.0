"""Bounded adaptations, with native procedure observations kept separate.

Self-Refine: https://arxiv.org/abs/2303.17651
Self-Debugging: https://arxiv.org/abs/2304.05128
Reflexion: https://arxiv.org/abs/2303.11366

This module implements newly specified task adaptations. It does not import
the authors' code or reproduce their reported benchmark results. Public
execution is the sole execution signal available to a procedure. An observer
is never invoked here and cannot change a procedure's candidate selection.
"""
from __future__ import annotations

import copy
import json
import math

from . import prompts


METHODS = (
    "direct", "staged", "independent_resampling", "self_refine_adapted",
    "self_debug_exec_adapted", "reflexion_adapted",
)
SUCCESS_STATUSES = frozenset({"ok", "success", "complete", "completed", "supplied"})
RESAMPLING_TOTAL_CANDIDATES = 7


def strict_json_object(raw: str) -> dict:
    """One exact JSON object with UTF-8 strings and finite, unique fields."""
    def unique_pairs(pairs):
        value = {}
        for key, child in pairs:
            if key in value:
                raise ValueError(f"duplicate JSON key: {key}")
            value[key] = child
        return value

    def reject_constant(value):
        raise ValueError(f"nonfinite JSON value: {value}")

    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("nonfinite JSON number")
        return number

    value = json.loads(raw, object_pairs_hook=unique_pairs,
                       parse_constant=reject_constant, parse_float=finite_float)
    if not isinstance(value, dict):
        raise ValueError("top-level response must be an object")
    def require_utf8(child):
        # JSON may decode an escaped, unpaired UTF-16 surrogate to a Python
        # string. Such a model response must remain a parse outcome, rather
        # than breaking byte limits or the UTF-8 artifact writer downstream.
        if isinstance(child, str):
            try:
                child.encode("utf-8")
            except UnicodeEncodeError as error:
                raise ValueError("JSON string contains an unpaired Unicode surrogate") from error
        elif isinstance(child, dict):
            for key, item in child.items():
                require_utf8(key)
                require_utf8(item)
        elif isinstance(child, list):
            for item in child:
                require_utf8(item)
    require_utf8(value)
    return value


def _receipt_complete(receipt: dict) -> bool:
    metadata = receipt.get("metadata", {})
    return (
        receipt["status"] in SUCCESS_STATUSES
        and not any(metadata.get(k) for k in (
            "truncated", "output_truncated", "input_was_truncated",
        ))
        and metadata.get("finish_reason") not in {
            "length", "max_tokens", "stop_requested", "context_budget_exceeded",
        }
    )


def _text_envelope(raw: str, role: str) -> tuple[str, list[str]]:
    try:
        parsed = strict_json_object(raw)
    except (ValueError, TypeError, RecursionError) as error:
        return raw, [f"json_parse: {error}"]
    if role == "explanation":
        errors = []
        if set(parsed) != {"explanation", "suggestions"}:
            errors.append("keys: expected explanation and suggestions")
        if not isinstance(parsed.get("explanation"), str) or not parsed["explanation"].strip():
            errors.append("explanation: must be a nonempty string")
        suggestions = parsed.get("suggestions")
        if not isinstance(suggestions, list) or any(not isinstance(x, str) for x in suggestions):
            errors.append("suggestions: must be an array of strings")
        return raw, errors  # Preserve the explanation and its suggestions together.
    field = {"spec": "text", "invariant": "text", "reflection": "reflection"}.get(role)
    if field is None:
        return raw, []
    errors = []
    if set(parsed) != {field}:
        errors.append(f"keys: expected only {field}")
    if not isinstance(parsed.get(field), str) or not parsed[field].strip():
        errors.append(f"text: {field} must be a nonempty string")
    # Preserve the actual response if malformed; never manufacture a clean text.
    return (parsed[field], []) if not errors else (raw, errors)


def _feedback(raw: str) -> tuple[dict | None, list[str]]:
    try:
        value = strict_json_object(raw)
    except (ValueError, TypeError, RecursionError) as error:
        return None, [f"json_parse: {error}"]
    errors = []
    if set(value) != {"assessment", "should_stop", "suggestions"}:
        errors.append("keys: expected assessment, should_stop, suggestions")
    if not isinstance(value.get("assessment"), str) or not value["assessment"].strip():
        errors.append("assessment: must be a nonempty string")
    if type(value.get("should_stop")) is not bool:
        errors.append("should_stop: must be a boolean")
    suggestions = value.get("suggestions")
    if not isinstance(suggestions, list) or any(not isinstance(x, str) for x in suggestions):
        errors.append("suggestions: must be an array of strings")
    return value, errors


def _candidate_view(candidate: dict) -> dict:
    return {"raw": candidate["raw"], "response_complete": candidate["response_complete"]}


class _Run:
    def __init__(self, method, context, call, evaluate_public):
        # Check public context before the first billable/model call.
        prompts.public_context(context)
        self.method, self.context = method, context
        self.call, self.evaluate_public = call, evaluate_public
        self.candidates, self.artifacts, self.call_ids, self.diagnostics = [], [], [], []

    def _record(self, receipt: dict, role: str, round_number: int, supplied=False) -> dict:
        if not isinstance(receipt, dict):
            raise TypeError("call must return a receipt dictionary")
        receipt = copy.deepcopy(receipt)
        if supplied:
            receipt.setdefault("status", "supplied")
            receipt.setdefault("metadata", {})
        if not isinstance(receipt.get("raw"), str):
            raise TypeError("receipt.raw must be a string, including for failed calls")
        if not isinstance(receipt.get("call_id"), str) or not receipt["call_id"]:
            raise TypeError("receipt.call_id must identify the recorded response")
        if not isinstance(receipt.get("status"), str) or not isinstance(receipt.get("metadata"), dict):
            raise TypeError("receipt must include status and metadata")
        complete = _receipt_complete(receipt)
        text, parse_errors = (receipt["raw"], [])
        if role in {"spec", "invariant", "reflection", "explanation"}:
            text, parse_errors = _text_envelope(receipt["raw"], role)
        artifact = {
            "id": f"a{len(self.artifacts):04d}", "role": role, "text": text,
            "raw": receipt["raw"], "call_id": receipt["call_id"],
            "round": round_number, "sequence": len(self.artifacts),
            "call_status": receipt["status"], "response_complete": complete,
            "origin": "supplied" if supplied else "model_call",
            "parse_errors": parse_errors,
        }
        self.artifacts.append(artifact)
        self.call_ids.append(receipt["call_id"])
        if not complete:
            self.diagnostics.append({"type": "incomplete_call", "call_id": receipt["call_id"],
                                     "status": receipt["status"], "role": role})
        if parse_errors:
            self.diagnostics.append({"type": "artifact_parse", "call_id": receipt["call_id"],
                                     "role": role, "errors": parse_errors})
        return artifact

    def invoke(self, stage, prompt_messages, role, round_number):
        # Expected backend failures are returned as receipts. Unexpected callback
        # exceptions propagate to the orchestrator and must not become model scores.
        receipt = self.call(f"{self.method}.{stage}", prompt_messages)
        return self._record(receipt, role, round_number)

    def candidate(self, artifact: dict) -> dict:
        evaluation = self.evaluate_public(artifact["raw"])
        if not isinstance(evaluation, dict):
            raise TypeError("evaluate_public must return a dictionary")
        # Refuse accidental evaluator-only data before any later feedback call.
        prompts._assert_public(evaluation, "public_evaluation")
        # Preserve the observation that the execution-assisted procedures saw.
        # Intrinsic-feedback prompts still receive only _candidate_view/history.
        artifact["public_evaluation"] = copy.deepcopy(evaluation)
        item = {
            "raw": artifact["raw"], "call_id": artifact["call_id"],
            "public_evaluation": copy.deepcopy(evaluation), "round": artifact["round"],
            "artifact_id": artifact["id"], "call_status": artifact["call_status"],
            "response_complete": artifact["response_complete"],
        }
        self.candidates.append(item)
        return item

    def initial(self, initial):
        if initial is None:
            artifact = self.invoke("initial", prompts.initial_test_messages(self.context), "test", 0)
        else:
            artifact = self._record(initial, "test", 0, supplied=True)
        return self.candidate(artifact)

    def finish(self, selected_index, stop_reason):
        selected_id = self.candidates[selected_index]["artifact_id"]
        for artifact in self.artifacts:
            if artifact["role"] == "test":
                artifact["is_selected"] = artifact["id"] == selected_id
        return {
            "method": self.method, "candidates": self.candidates,
            "selected_index": selected_index, "artifacts": self.artifacts,
            "stop_reason": stop_reason, "call_ids": self.call_ids,
            "diagnostics": self.diagnostics,
        }


def _public_pass(candidate: dict) -> bool:
    return candidate["response_complete"] and candidate["public_evaluation"].get("public_pass") is True


def _format_valid(candidate: dict) -> bool:
    return candidate["response_complete"] and candidate["public_evaluation"].get("format_valid") is True


def run_procedure(method, context: dict, call, evaluate_public, max_rounds=3,
                  initial: dict | None = None) -> dict:
    """Run one bounded trajectory using only declared public observations.

    `call(stage, messages)` records every attempted call and returns raw,
    call_id, status, metadata. `evaluate_public(raw)` returns public_pass and
    format_valid booleans plus public diagnostics. The supplied initial is
    retained as provenance, not counted here as a newly executed model call.

    Independent resampling always uses seven candidates. Other iterative
    procedures use at most max_rounds pairs of calls. Staged uses three new
    calls; a controlled supplied initial is retained as a baseline candidate
    but does not influence this independent staged regeneration.
    """
    if method not in METHODS:
        raise ValueError(f"Unknown procedure: {method}")
    if type(max_rounds) is not int or not 0 <= max_rounds <= 20:
        raise ValueError("max_rounds must be an integer in [0,20]")
    run = _Run(method, context, call, evaluate_public)
    if method == "staged":
        if initial is not None:
            run.initial(initial)
        spec = run.invoke("specification", prompts.specification_messages(context), "spec", 0)
        inv = run.invoke("invariant", prompts.invariant_messages(context, spec), "invariant", 0)
        test = run.invoke("test", prompts.staged_test_messages(context, spec, inv), "test", 1 if initial else 0)
        run.candidate(test)
        return run.finish(len(run.candidates) - 1, "staged_budget")

    current = run.initial(initial)
    if method == "direct":
        return run.finish(0, "single_attempt_budget")

    if method == "independent_resampling":
        for sample in range(1, RESAMPLING_TOTAL_CANDIDATES):
            run.candidate(run.invoke(f"resample.{sample}", prompts.initial_test_messages(context), "test", sample))
        selected = next((i for i, c in enumerate(run.candidates) if _public_pass(c)), None)
        if selected is None:
            selected = next((i for i, c in enumerate(run.candidates) if _format_valid(c)), len(run.candidates) - 1)
        return run.finish(selected, "resampling_budget")

    history = [{"role": "candidate", **_candidate_view(current)}]
    memory = []  # Per-trajectory only: never shared with another task or seed.
    for round_number in range(1, max_rounds + 1):
        if method in {"self_debug_exec_adapted", "reflexion_adapted"} and _public_pass(current):
            return run.finish(len(run.candidates) - 1, "public_accept")
        if method == "self_refine_adapted":
            fb = run.invoke(f"feedback.{round_number}",
                            prompts.self_refine_feedback_messages(context, _candidate_view(current), history),
                            "feedback", round_number)
            parsed, errors = _feedback(fb["raw"])
            fb["parse_errors"] = errors
            if errors:
                run.diagnostics.append({"type": "feedback_parse", "call_id": fb["call_id"], "errors": errors})
            history.append({"role": "feedback", "raw": fb["raw"], "response_complete": fb["response_complete"]})
            if not errors and fb["response_complete"] and parsed["should_stop"]:
                return run.finish(len(run.candidates) - 1, "self_stop")
            revision_messages = prompts.self_refine_revision_messages(context, history)
        elif method == "self_debug_exec_adapted":
            explanation = run.invoke(f"explanation.{round_number}",
                prompts.self_debug_explanation_messages(context, _candidate_view(current), current["public_evaluation"]),
                "explanation", round_number)
            revision_messages = prompts.self_debug_revision_messages(
                context, _candidate_view(current), current["public_evaluation"], explanation)
        else:
            reflection = run.invoke(f"reflection.{round_number}",
                prompts.reflection_messages(context, _candidate_view(current), current["public_evaluation"], memory),
                "reflection", round_number)
            memory.append({"round": round_number, "text": reflection["text"],
                           "response_complete": reflection["response_complete"]})
            memory = memory[-3:]
            revision_messages = prompts.reflexion_actor_messages(
                context, _candidate_view(current), current["public_evaluation"], memory)
        artifact = run.invoke(f"revision.{round_number}", revision_messages, "test", round_number)
        current = run.candidate(artifact)
        if method == "self_refine_adapted":
            history.append({"role": "candidate", **_candidate_view(current)})
    reason = "public_accept" if method != "self_refine_adapted" and _public_pass(current) else "round_limit"
    return run.finish(len(run.candidates) - 1, reason)
