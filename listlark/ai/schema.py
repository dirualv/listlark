"""The shape of an answer: checking it, and preparing a schema for the engines that enforce one.

Every question carries a JSON schema of a small subset (objects with `properties`, `required` and
`additionalProperties: false`; arrays with `items`; strings, integers, numbers, booleans, null, `enum`; and the
limits `minimum`, `maximum`, `maxItems`, `maxLength`). Engines differ in how much of it they enforce: some follow
it to the letter, some only promise JSON, a small model on this computer may not even manage that. So every answer
is checked here, whatever the engine, before anything is kept:

    coerce(value, schema)       numbers written as text ("72") become numbers: small models do that
    validate(value, schema)     raises SchemaError(path) unless the value has the schema's types and keys
    for_api(schema)             the schema without the limits most APIs refuse (they are applied when cleaning)
    json_object(text)           the JSON object in a text: as it is, inside a ``` block, or between other words

The limits (`minimum`, `maxItems`…) are not checked by `validate`: an answer with four pros instead of three is
still a good answer, and the meters clamp and trim what they keep.
"""

import copy
import json
import re

# What most APIs refuse in a schema for structured answers. They are kept in the schema the app checks with.
UNSUPPORTED = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "minLength", "maxLength",
               "minItems", "maxItems", "uniqueItems", "pattern", "format")


class SchemaError(ValueError):
    """The answer does not have the shape it was asked for. `path` says where (`fit.sections.skills`)."""

    def __init__(self, path):
        super().__init__(path)
        self.path = path


def _types(schema):
    kind = schema.get("type")
    return kind if isinstance(kind, list) else [kind] if kind else []


def coerce(value, schema):
    """`value` with what a model writes as text where a number is expected turned into that number. Everything
    else is left as it is (and then judged by `validate`)."""
    kinds = _types(schema)
    if isinstance(value, str) and ("integer" in kinds or "number" in kinds):
        text = value.strip().rstrip("%").strip()
        try:
            number = float(text)
        except ValueError:
            return value
        return round(number) if "integer" in kinds and number.is_integer() else number
    if isinstance(value, dict) and isinstance(schema.get("properties"), dict):
        return {key: coerce(item, schema["properties"][key]) if key in schema["properties"] else item
                for key, item in value.items()}
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [coerce(item, schema["items"]) for item in value]
    return value


def _is_kind(value, kind):
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "null":
        return value is None
    if kind in ("integer", "number"):
        # A whole number written as 70.0 is still a whole number; true and false are not numbers, nor is what no
        # question expects and arithmetic trips over: infinity, NaN, a number of hundreds of digits
        return isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) < 1e15 \
            and (kind == "number" or float(value).is_integer())
    return True


def validate(value, schema, path=""):
    """Raise SchemaError unless `value` has the types, the keys and the allowed values of `schema`."""
    kinds = _types(schema)
    if kinds and not any(_is_kind(value, kind) for kind in kinds):
        raise SchemaError(path)
    if "enum" in schema and value not in schema["enum"]:
        raise SchemaError(path)
    if isinstance(value, dict):
        properties = schema.get("properties") or {}
        for key in schema.get("required") or []:
            if key not in value:
                raise SchemaError(f"{path}.{key}" if path else key)
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in properties:
                    raise SchemaError(f"{path}.{key}" if path else key)
        for key, item in value.items():
            if key in properties:
                validate(item, properties[key], f"{path}.{key}" if path else key)
    elif isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            validate(item, schema["items"], f"{path}[{index}]")


def for_api(schema):
    """A copy of `schema` without the limits APIs refuse in a schema for structured answers."""
    def strip(node):
        if isinstance(node, dict):
            # The keys of "properties" are names, and a name may be the one of a limit ("format")
            return {key: {name: strip(each) for name, each in item.items()} if key == "properties" else strip(item)
                    for key, item in node.items() if key not in UNSUPPORTED}
        if isinstance(node, list):
            return [strip(item) for item in node]
        return node
    return strip(copy.deepcopy(schema))


def json_object(text):
    """The JSON object in `text`, or None. A model asked for JSON alone may still wrap it in a ``` block or say
    something before and after it."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    candidates = [text]
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S | re.I)
    if fenced:
        candidates.append(fenced.group(1).strip())
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            found = json.loads(candidate)
        except (ValueError, RecursionError):
            continue
        if isinstance(found, dict):
            return found
    return None


def described(schema):
    """The schema as it is written into a prompt for an engine that cannot be handed it otherwise (with its limits:
    there they are only a hint, and a useful one)."""
    return json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
