"""Strict command-array decoding; never invent an actor, oracle or expected value."""
from __future__ import annotations
import copy
from .common import parse_json_object
from vendor_runtime.testdsl import validate_plan


def command(step):
    if not isinstance(step, list) or not step or not isinstance(step[0], str):
        raise ValueError("command_must_be_array")
    op, *args = step
    if op == "read" and len(args) == 4:
        return dict(op="read", actor=args[0], signature=args[1], args=args[2], save_as=args[3])
    if op == "tx" and len(args) in (3, 4):
        return dict(op="transact", actor=args[0], signature=args[1], args=args[2], **({"value_wei": args[3]} if len(args) == 4 else {}))
    if op == "check" and len(args) == 3:
        return dict(op="assert", operator=args[0], left=args[1], right=args[2])
    if op == "revert" and len(args) in (4, 5):
        return dict(op="expect_revert", actor=args[0], signature=args[1], args=args[2], reason=args[3], **({"value_wei": args[4]} if len(args) == 5 else {}))
    if op == "advance" and len(args) == 1:
        return dict(op="advance_time", seconds=args[0])
    if op == "time" and len(args) == 1:
        return dict(op="set_time", timestamp=args[0])
    raise ValueError("unknown_command_or_wrong_arity:" + op)


def references_observation(value):
    if isinstance(value, dict):
        return "saved" in value or any(references_observation(x) for x in value.values())
    if isinstance(value, list):
        return any(references_observation(x) for x in value)
    return False


def decode(raw, requirement_id, case):
    result = {"format_valid": False, "observable": False, "errors": [], "plan": None}
    try:
        if len(raw.encode("utf-8")) > 131072:
            raise ValueError("response_byte_limit")
        value, parsing = parse_json_object(raw)
        result["parsing"] = parsing
        if set(value) != {"tests"} or not isinstance(value["tests"], list) or not 1 <= len(value["tests"]) <= 32:
            raise ValueError("expected_only_nonempty_tests_array")
        tests = []
        for i, test in enumerate(value["tests"]):
            if not isinstance(test, dict) or set(test) != {"text", "steps"}:
                raise ValueError("test_fields")
            if not isinstance(test["text"], str) or not test["text"].strip() or len(test["text"]) > 4000:
                raise ValueError("test_text")
            if not isinstance(test["steps"], list) or not 1 <= len(test["steps"]) <= 48:
                raise ValueError("test_step_count")
            steps = [command(s) for s in test["steps"]]
            ident = f"{requirement_id}:T{i + 1}"
            for j, step in enumerate(steps):
                if step["op"] in ("assert", "expect_revert"):
                    step["id"] = f"{ident}:A{j + 1}"
            tests.append({"id": ident, "parent_ids": [], "obligation_ids": [requirement_id], "steps": steps})
        plan = {"schema_version": "1.0", "tests": tests}
        errors = validate_plan(plan, case)
        if errors:
            result["errors"] = errors
            return result
        result.update(format_valid=True, plan=plan)
        result["observable"] = all(any(s["op"] == "expect_revert" or (s["op"] == "assert" and references_observation([s["left"], s["right"]])) for s in t["steps"]) for t in tests)
        if not result["observable"]:
            result["errors"].append("no_observation_linked_oracle_in_at_least_one_test")
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError) as exc:
        result["errors"].append(f"{type(exc).__name__}:{exc}")
    return result


def compact(plan):
    """Lossless inverse for reference plans; IDs are protocol metadata only."""
    out = []
    for test in plan["tests"]:
        steps = []
        for s in test["steps"]:
            op = s["op"]
            if op == "read": a = ["read", s["actor"], s["signature"], s["args"], s["save_as"]]
            elif op == "transact": a = ["tx", s["actor"], s["signature"], s["args"]] + ([s["value_wei"]] if "value_wei" in s else [])
            elif op == "expect_revert": a = ["revert", s["actor"], s["signature"], s["args"], s["reason"]] + ([s["value_wei"]] if "value_wei" in s else [])
            elif op == "assert": a = ["check", s["operator"], s["left"], s["right"]]
            elif op == "advance_time": a = ["advance", s["seconds"]]
            elif op == "set_time": a = ["time", s["timestamp"]]
            else: raise ValueError(op)
            steps.append(copy.deepcopy(a))
        out.append({"text": "Check the supplied requirement.", "steps": steps})
    return {"tests": out}
