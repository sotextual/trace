"""Strict, shared decoding for CLI and HTTP trace verification."""
import json

from .core import PolicyError, Task, verify


def unique_object(pairs):
    """Reject ambiguous JSON rather than accepting the last duplicate key."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise PolicyError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def reject_constant(value):
    raise PolicyError(f"Nonstandard JSON constant: {value}")


def verify_json(text):
    """Decode one exact trace envelope and verify its ordered events."""
    try:
        data = json.loads(text, object_pairs_hook=unique_object,
                          parse_constant=reject_constant)
    except RecursionError:
        raise PolicyError("JSON nesting is too deep") from None
    if not isinstance(data, dict) or set(data) != {"task", "events"}:
        raise PolicyError("Body must have exactly two fields: task and events")
    return verify(Task.parse(data["task"]), data["events"])
