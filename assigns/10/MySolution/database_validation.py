"""Validate JSON bodies, parameters, and revision headers."""

from copy import deepcopy
import json
import math
from pathlib import Path
import re

from jsonschema import Draft202012Validator

from .database_errors import ApiError, invalid

MAX_BODY_BYTES = 262_144
MAX_SOURCE_BYTES = 65_536
MAX_RECORDS = 1_000
MAX_CASES = 100
MAX_SNAPSHOTS = 100
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}", re.ASCII)
REVISION_PATTERN = re.compile(r'"[1-9][0-9]*"', re.ASCII)

SCHEMA = json.loads(Path(__file__).with_name("library.schema.json").read_text(encoding="utf-8"))
VALIDATORS = {
    name: Draft202012Validator({
        "$schema": SCHEMA["$schema"],
        "$defs": SCHEMA["$defs"],
        "$ref": f"#/$defs/{name}",
    })
    for name in ("ProgramInput", "CollectionInput", "CaseInput")
}


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate key")
        result[key] = value
    return result


def _constant(value):
    raise ValueError("Non-finite number")


def _float(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Non-finite number")
    return result


def parse_json(raw):
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                           parse_constant=_constant, parse_float=_float)
        # Reject escaped lone surrogates too, including in nested fields.
        json.dumps(value, ensure_ascii=False).encode("utf-8")
        return value
    except (ValueError, UnicodeError, RecursionError):
        raise invalid("Body must be valid UTF-8 JSON without duplicate keys or non-finite numbers.") from None


def validate_body(value, schema_name):
    error = next(VALIDATORS[schema_name].iter_errors(value), None)
    if error is not None:
        field = ".".join(str(part) for part in error.absolute_path) or "body"
        if error.validator == "maxLength":
            message = f"{field} must contain at most {error.validator_value} characters."
        elif error.validator == "required":
            message = f"{field} requires: {', '.join(error.validator_value)}."
        elif error.validator == "additionalProperties":
            message = f"{field} contains unknown fields."
        elif error.validator == "type":
            message = f"{field} must be a JSON {error.validator_value}."
        else:
            message = f"{field} is invalid; check its required format in API.md."
        raise invalid(message)
    result = deepcopy(value)
    result["name"] = result["name"].strip()
    result.setdefault("description", "")
    if "source" in result:
        try:
            size = len(result["source"].encode("utf-8"))
        except UnicodeError:
            raise invalid("source must be valid UTF-8 text.") from None
        if size > MAX_SOURCE_BYTES:
            raise invalid(f"source must contain at most {MAX_SOURCE_BYTES} UTF-8 bytes.")
    return result


def validate_token(value, field="id"):
    if not TOKEN_PATTERN.fullmatch(value):
        raise invalid(f"{field} must contain 1 to 128 letters, digits, underscores, or hyphens.")


def list_parameters(args):
    for key in args:
        if key not in {"limit", "cursor"} or len(args.getlist(key)) != 1 or not args[key]:
            raise invalid("Only one nonempty limit and cursor parameter may be supplied.")
    limit = None
    if "limit" in args:
        text = args["limit"]
        # Strip leading zeroes before conversion so long inputs cannot hit
        # Python's integer digit limit. The numeric value must still be 1..100.
        digits = text.lstrip("0")
        if not re.fullmatch(r"[0-9]+", text) or len(digits) > 3:
            raise invalid("limit must be an integer from 1 to 100.")
        limit = int(digits or "0")
        if not 1 <= limit <= 100:
            raise invalid("limit must be an integer from 1 to 100.")
    cursor = args.get("cursor")
    if cursor is not None and not TOKEN_PATTERN.fullmatch(cursor):
        raise invalid("Invalid cursor.")
    return limit, cursor


def check_revision(record, tag):
    if tag is None:
        raise ApiError(428, "precondition_required", "Send the current ETag in If-Match.")
    if not REVISION_PATTERN.fullmatch(tag):
        raise invalid('If-Match must be a quoted positive decimal revision, such as "1".')
    current = record["revision"]
    # Compare strings instead of parsing an arbitrarily large integer header.
    if tag != f'"{current}"':
        raise ApiError(409, "revision_conflict", "The record has changed. Reload it before saving.",
                       current_revision=current, headers={"ETag": f'"{current}"'})
