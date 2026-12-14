"""JVM integer semantics for compile-time constant folding."""

import operator

from .ir import int32


ARITHMETIC = {"+": operator.add, "-": operator.sub, "*": operator.mul, "neg": operator.neg}
COMPARE = {"==": operator.eq, "!=": operator.ne, "<": operator.lt, "<=": operator.le,
           ">": operator.gt, ">=": operator.ge, "not": operator.not_}
SCALAR_OPS = set(ARITHMETIC) | set(COMPARE) | {"/"}


def scalar(op, args):
    if op in ARITHMETIC:
        return int32(ARITHMETIC[op](*args))
    if op == "/":
        left, right = args
        quotient = abs(left) // abs(right)
        return int32(-quotient if (left < 0) != (right < 0) else quotient)
    return COMPARE[op](*args)

