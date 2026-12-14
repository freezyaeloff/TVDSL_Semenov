"""Control-flow graph and liveness analysis, adapted from HW4."""


def reads(ins):
    return {arg for arg in ins["args"] if isinstance(arg, str)}


def successors(function):
    return {label: code[-1].get("targets", []) for label, code in function["blocks"].items()}


def live_out(function):
    blocks = function["blocks"]
    edges = successors(function)
    uses, defs = {}, {}
    for label, code in blocks.items():
        used, defined = set(), set()
        for ins in code:
            used.update(reads(ins) - defined)
            if "dest" in ins:
                defined.add(ins["dest"])
        uses[label], defs[label] = used, defined

    entry = {label: set() for label in blocks}
    out = {label: set() for label in blocks}
    changed = True
    while changed:
        changed = False
        for label in reversed(blocks):
            out[label] = set().union(*(entry[target] for target in edges[label]))
            new = uses[label] | (out[label] - defs[label])
            if entry[label] != new:
                entry[label] = new
                changed = True
    return out


def temporaries(function):
    names = set()
    for code in function["blocks"].values():
        for ins in code:
            names.update(reads(ins))
            if "dest" in ins:
                names.add(ins["dest"])
    return {name for name in names if name.startswith("t")}

