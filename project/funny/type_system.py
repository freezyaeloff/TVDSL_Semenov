"""Structural types and JSON encoding, adapted from HW3."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Type:
    kind: str
    args: tuple = ()


INT, BOOL, ERROR = (Type(name) for name in ("int", "bool", "error"))


def array(element):
    return Type("array", (element,))


def function(params, result):
    return Type("func", (*params, result))


def product(items):
    items = tuple(items)
    return items[0] if len(items) == 1 else Type("tuple", items)


def display(value):
    if value.kind == "array":
        return display(value.args[0]) + "[]"
    if value.kind == "tuple":
        return f"({', '.join(map(display, value.args))})"
    return value.kind


def encode(value):
    if value.kind == "array":
        return {"kind": "array", "element": encode(value.args[0])}
    if value.kind == "func":
        return {"kind": "func", "params": [encode(t) for t in value.args[:-1]],
                "returns": encode(value.args[-1])}
    if value.kind == "tuple":
        return {"kind": "tuple", "items": [encode(t) for t in value.args]}
    return value.kind
