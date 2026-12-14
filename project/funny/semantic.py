"""Semantic analysis and typed AST, adapted from the HW3 symbol table."""

from dataclasses import dataclass, field

from .frontend import ParseError, parse
from .type_system import BOOL, ERROR, INT, Type, array, display, encode, function, product


ARRAY = array(INT)
TYPES = {"int": INT, "int[]": ARRAY}
ARITHMETIC = {"+", "-", "*", "/"}
LOGICAL = {"and", "or", "->"}


@dataclass
class Symbol:
    id: int
    name: str
    kind: str
    value_type: Type | None
    scope_id: int
    declaration: dict


@dataclass
class Scope:
    id: int
    symbols: dict = field(default_factory=dict)


def assignments(statement):
    kind = statement["type"]
    if kind == "Assign":
        yield statement
    elif kind == "Block":
        for item in statement["statements"]:
            yield from assignments(item)
    elif kind == "If":
        yield from assignments(statement["then"])
        if statement["otherwise"] is not None:
            yield from assignments(statement["otherwise"])
    elif kind == "While":
        yield from assignments(statement["body"])


class Analyzer:
    def __init__(self):
        self.errors = []
        self.symbols = []
        self.scope_count = 0
        self.module = self.scope()
        self.declare(self.module, {"name": "length", "line": 1, "column": 1},
                     "builtin", function([ARRAY], INT))

    def scope(self):
        scope = Scope(self.scope_count)
        self.scope_count += 1
        return scope

    def error(self, where, code, message):
        self.errors.append({"phase": "semantic", "code": code,
                            "line": where["line"], "column": where["column"],
                            "message": message})

    def declare(self, scope, declaration, kind, value_type):
        name = declaration["name"]
        if name in scope.symbols:
            previous = scope.symbols[name].declaration
            self.error(declaration, "E_DUPLICATE",
                       f"повторное объявление '{name}' (первое {previous['line']}:{previous['column']})")
            return None
        symbol = Symbol(len(self.symbols), name, kind, value_type, scope.id, declaration)
        scope.symbols[name] = symbol
        self.symbols.append(symbol)
        declaration["symbol_id"] = symbol.id
        return symbol

    def annotation(self, declaration):
        name = declaration["annotation"]
        if name is None:
            return None
        if name not in TYPES:
            self.error(declaration, "E_TYPE_UNKNOWN", f"неизвестный тип '{name}'")
        result = TYPES.get(name, ERROR)
        declaration["declared_type"] = encode(result)
        return result

    def expect(self, actual, expected, where, context):
        if actual != expected and ERROR not in (actual, expected):
            self.error(where, "E_TYPE_MISMATCH",
                       f"{context}: ожидался {display(expected)}, получен {display(actual)}")
            return False
        return actual == expected and actual != ERROR

    def infer_hint(self, expression, names):
        kind = expression["type"]
        if kind in {"Int", "Index"}:
            return INT
        if kind == "ArrayUpdate":
            return ARRAY
        if kind == "Name":
            symbol = names.get(expression["name"])
            return symbol.value_type if symbol else ERROR
        if kind == "Unary":
            return INT if expression["operator"] == "-" else BOOL
        if kind == "Binary":
            return INT if expression["operator"] in ARITHMETIC else BOOL
        if kind == "Call":
            symbol = self.module.symbols.get(expression["function"]["name"])
            return symbol.value_type.args[-1] if symbol else ERROR
        return BOOL

    def infer_locals(self, declaration, scope):
        first = {}
        for statement in assignments(declaration["body"]):
            targets = statement["targets"]
            for index, target in enumerate(targets):
                name = target["name"]
                if name not in scope.symbols:
                    item = {**target, "type": "Declaration", "annotation": None, "implicit": True}
                    declaration["declarations"]["uses"].append(item)
                    self.declare(scope, item, "local", None)
                symbol = scope.symbols[name]
                if symbol.value_type is None:
                    first.setdefault(name, (statement["value"], index, len(targets)))

        while first:
            resolved = []
            for name, (value, index, arity) in first.items():
                hint = self.infer_hint(value, scope.symbols)
                if hint is None:
                    continue
                if hint.kind == "tuple" and arity == len(hint.args):
                    hint = hint.args[index]
                if hint == BOOL:
                    self.error(value, "E_LOCAL_TYPE", "переменные Funny имеют тип int или int[]")
                if hint not in TYPES.values():
                    hint = ERROR
                scope.symbols[name].value_type = hint
                resolved.append(name)
            if not resolved:
                break
            for name in resolved:
                del first[name]

        for symbol in scope.symbols.values():
            if symbol.value_type is None:
                self.error(symbol.declaration, "E_CANNOT_INFER",
                           f"невозможно вывести тип '{symbol.name}' из присваивания")
                symbol.value_type = ERROR
            symbol.declaration["declared_type"] = encode(symbol.value_type)

    def call(self, expression, names, assigned, predicate, quantifiers):
        callee = expression["function"]
        name = callee["name"]
        symbol = self.module.symbols.get(name)
        arguments = [self.expression(arg, names, assigned, predicate, quantifiers)
                     for arg in expression["args"]]
        if symbol is None:
            self.error(callee, "E_UNKNOWN_FUNCTION", f"неизвестная функция или формула '{name}'")
            return ERROR
        if symbol.kind == "formula" and not predicate:
            self.error(callee, "E_FORMULA_CONTEXT", f"формула '{name}' допустима в предикате")
            return ERROR
        callee["symbol_id"] = symbol.id
        callee["inferred_type"] = encode(symbol.value_type)
        params, result = symbol.value_type.args[:-1], symbol.value_type.args[-1]
        if len(arguments) != len(params):
            self.error(expression, "E_ARGUMENT_COUNT",
                       f"'{name}': ожидалось аргументов {len(params)}, получено {len(arguments)}")
        for index, (actual, expected) in enumerate(zip(arguments, params)):
            self.expect(actual, expected, expression["args"][index], f"аргумент {index + 1}")
        return result

    def expression(self, expression, names, assigned, predicate=False, quantifiers=None,
                   allow_tuple=False):
        if quantifiers is None:
            quantifiers = {}

        def visit(item):
            return self.expression(item, names, assigned, predicate, quantifiers)

        kind = expression["type"]
        result = ERROR
        if kind == "Int":
            result = INT
        elif kind == "Bool":
            result = BOOL
        elif kind == "Name":
            name = expression["name"]
            symbol = quantifiers.get(name) or names.get(name)
            if symbol is None:
                self.error(expression, "E_UNKNOWN_NAME", f"имя '{name}' не объявлено")
            else:
                expression["symbol_id"] = symbol.id
                result = symbol.value_type
                if symbol.id not in assigned and result not in (ARRAY, ERROR):
                    self.error(expression, "E_UNINITIALIZED",
                               f"'{name}' читается до присваивания")
        elif kind in ("Unary", "Binary"):
            op = expression["operator"]
            if kind == "Unary":
                expected = result = BOOL if op == "not" else INT
                operands = [expression["operand"]]
            else:
                expected = BOOL if op in LOGICAL else INT
                result = INT if op in ARITHMETIC else BOOL
                operands = [expression["left"], expression["right"]]
            for operand in operands:
                self.expect(visit(operand), expected, operand, f"операнд '{op}'")
        elif kind in ("Index", "ArrayUpdate"):
            self.expect(visit(expression["array"]), ARRAY, expression["array"], "массив")
            self.expect(visit(expression["index"]), INT, expression["index"], "индекс")
            result = INT
            if kind == "ArrayUpdate":
                self.expect(visit(expression["value"]), INT, expression["value"], "элемент")
                result = ARRAY
        elif kind == "Call":
            result = self.call(expression, names, assigned, predicate, quantifiers)
        elif kind == "Quantifier":
            bound = expression["bound"]
            if not predicate:
                self.error(expression, "E_QUANTIFIER_CONTEXT", "квантор допустим в предикате")
            if bound["name"] in names:
                self.error(bound, "E_DUPLICATE", f"переменная '{bound['name']}' уже в области видимости")
            scope = self.scope()
            symbol = self.declare(scope, bound, "quantifier", self.annotation(bound))
            inner = {**quantifiers, bound["name"]: symbol}
            body = expression["body"]
            actual = self.expression(body, names, assigned | {symbol.id}, True, inner)
            self.expect(actual, BOOL, body, "тело квантора")
            result = BOOL
        if result.kind == "tuple" and not allow_tuple:
            self.error(expression, "E_TUPLE_CONTEXT", "для кортежа требуется присваивание нескольким переменным")
            result = ERROR
        expression["inferred_type"] = encode(result)
        return result

    def predicate(self, expression, names, assigned, context, annotation=True):
        if expression is not None:
            actual = self.expression(expression, names, assigned, predicate=annotation)
            self.expect(actual, BOOL, expression, context)

    def statement(self, statement, names, assigned):
        kind = statement["type"]
        if kind == "Block":
            for item in statement["statements"]:
                self.statement(item, names, assigned)
        elif kind == "Assign":
            targets = statement["targets"]
            value = statement["value"]
            actual = self.expression(value, names, assigned, allow_tuple=len(targets) > 1)
            items = actual.args if actual.kind == "tuple" else (actual,)
            if actual != ERROR and len(items) != len(targets):
                self.error(statement, "E_TUPLE_ARITY",
                           f"в присваивании {len(targets)} переменных и {len(items)} значений")
            for index, target in enumerate(targets):
                name = target["name"]
                symbol = names[name]
                target["symbol_id"] = symbol.id
                target["inferred_type"] = encode(symbol.value_type)
                if symbol.kind == "parameter":
                    self.error(target, "E_READONLY", f"нельзя изменять параметр '{name}'")
                elif index < len(items):
                    self.expect(items[index], symbol.value_type, target, f"присваивание '{name}'")
                assigned.add(symbol.id)
        elif kind == "If":
            self.predicate(statement["condition"], names, assigned, "условие if", annotation=False)
            then, otherwise = assigned.copy(), assigned.copy()
            self.statement(statement["then"], names, then)
            if statement["otherwise"] is not None:
                self.statement(statement["otherwise"], names, otherwise)
            condition = statement["condition"]
            if condition["type"] == "Bool":
                assigned.update(then if condition["value"] else otherwise)
            else:
                assigned.update(then & otherwise)
        elif kind == "While":
            self.predicate(statement["condition"], names, assigned, "условие while", annotation=False)
            self.predicate(statement["invariant"], names, assigned, "инвариант")
            self.statement(statement["body"], names, assigned.copy())
        else:
            self.predicate(statement["expression"], names, assigned, kind.lower())

    def check_function(self, declaration):
        scope = self.scope()
        groups = declaration["declarations"]
        for group, kind in (("params", "parameter"), ("returns", "result"), ("uses", "local")):
            for item in groups[group]:
                self.declare(scope, item, kind, self.annotation(item))
        self.infer_locals(declaration, scope)
        names = scope.symbols
        params = {name: symbol for name, symbol in names.items() if symbol.kind == "parameter"}
        public = {name: symbol for name, symbol in names.items() if symbol.kind in ("parameter", "result")}
        assigned = {s.id for s in params.values()}
        self.predicate(declaration["requires"], params, assigned, "requires")
        self.statement(declaration["body"], names, assigned)
        for symbol in public.values():
            if symbol.id not in assigned and symbol.value_type == INT:
                self.error(symbol.declaration, "E_RESULT_UNASSIGNED",
                           f"результат '{symbol.name}' не присвоен на всех путях")
        self.predicate(declaration["ensures"], public, {s.id for s in public.values()}, "ensures")

    def analyze(self, tree):
        definitions = sorted(tree["functions"] + tree["formulas"],
                             key=lambda d: (d["line"], d["column"]))
        for declaration in definitions:
            is_formula = declaration["type"] == "Formula"
            groups = {"params": declaration["params"]} if is_formula else declaration["declarations"]
            # The declaration body will diagnose unknown type names with source positions.
            params = [TYPES.get(d["annotation"], ERROR) for d in groups["params"]]
            results = [TYPES.get(d["annotation"], ERROR) for d in groups.get("returns", [])]
            if len(params) > 255 and not is_formula:
                self.error(declaration, "E_JVM_PARAMS", "JVM допускает до 255 параметров")
            if len(results) > 1 and any(t == ARRAY for t in results):
                self.error(declaration, "E_JVM_TUPLE_TYPE", "ABI кортежа допускает только результаты int")
            signature = function(params, BOOL if is_formula else product(results))
            self.declare(self.module, declaration, "formula" if is_formula else "function", signature)
            declaration["signature"] = encode(signature)

        for declaration in tree["formulas"]:
            scope = self.scope()
            for item in declaration["params"]:
                self.declare(scope, item, "parameter", self.annotation(item))
            self.predicate(declaration["body"], scope.symbols,
                           {s.id for s in scope.symbols.values()}, "формула")
        for declaration in tree["functions"]:
            self.check_function(declaration)

        symbols = [{"id": s.id, "name": s.name, "kind": s.kind, "scope_id": s.scope_id,
                    "line": s.declaration["line"], "column": s.declaration["column"],
                    "value_type": encode(s.value_type)} for s in self.symbols]
        return {"schema_version": "funny.typed-ast.v1", "ast": tree,
                "symbols": symbols, "errors": self.errors}


def check(source):
    try:
        tree = parse(source)
    except ParseError as error:
        return {"schema_version": "funny.typed-ast.v1", "ast": None, "symbols": [],
                "errors": [{"phase": error.phase, "code": "E_" + error.phase.upper(),
                            "line": error.token.line, "column": error.token.column,
                            "message": str(error)}]}
    return Analyzer().analyze(tree)
