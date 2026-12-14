"""Funny tokens and desugared AST. Parser adapted from HW2 and HW3."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Token:
    kind: str
    text: str
    line: int
    column: int


class ParseError(ValueError):
    def __init__(self, token, message, phase="syntax"):
        super().__init__(message)
        self.token = token
        self.phase = phase


WORDS = set("""requires returns ensures uses if else while invariant assert
               assume forall exists true false not and or length""".split())
TOKENS = re.compile(
    r"(?P<skip>[ \t\n\f\v]+|//[^\n]*)"
    r"|(?P<ident>[A-Za-z][A-Za-z0-9_]*)"
    r"|(?P<number>[0-9]+)"
    r"|(?P<symbol>=>|->|==|!=|<=|>=|[→+*/<>=:;,|(){}\[\]-])"
)


def tokenize(source):
    source = source.replace("\r\n", "\n").replace("\r", "\n").removeprefix("\ufeff")
    tokens = []
    pos, line, column = 0, 1, 1
    while pos < len(source):
        match = TOKENS.match(source, pos)
        if match is None:
            token = Token("INVALID", source[pos], line, column)
            raise ParseError(token, f"неизвестный символ {token.text!r}", "lexical")
        text = match[0]
        if match.lastgroup != "skip":
            kind = text
            if match.lastgroup == "ident" and text not in WORDS:
                kind = "IDENT"
            elif match.lastgroup == "number":
                kind = "NUMBER"
            elif text == "→":
                kind = "->"
            tokens.append(Token(kind, text, line, column))
        lines = text.split("\n")
        if len(lines) > 1:
            line, column = line + len(lines) - 1, len(lines[-1]) + 1
        else:
            column += len(text)
        pos = match.end()
    tokens.append(Token("EOF", "", line, column))
    return tokens


def node(kind, token, **fields):
    return {"type": kind, "line": token.line, "column": token.column, **fields}


PRECEDENCE = {
    "->": 1, "or": 2, "and": 3,
    "==": 4, "!=": 4, "<": 4, "<=": 4, ">": 4, ">=": 4,
    "+": 5, "-": 5, "*": 6, "/": 6,
}


class Parser:
    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    @property
    def current(self):
        return self.tokens[self.pos]

    def at(self, *kinds):
        return self.current.kind in kinds

    def take(self):
        token = self.current
        if not self.at("EOF"):
            self.pos += 1
        return token

    def match(self, kind):
        if self.at(kind):
            return self.take()
        return None

    def expect(self, kind):
        if not self.at(kind):
            found = self.current.text or "конец файла"
            raise ParseError(self.current, f"ожидалось {kind}, получено {found!r}")
        return self.take()

    def program(self):
        start = self.current
        functions, formulas = [], []
        while not self.at("EOF"):
            declaration = self.definition()
            (functions if declaration["type"] == "Function" else formulas).append(declaration)
        if not (functions or formulas):
            raise ParseError(start, "пустой модуль")
        return node("Program", start, functions=functions, formulas=formulas)

    def declaration(self, required):
        name = self.expect("IDENT")
        annotation = None
        if required or self.at(":"):
            self.expect(":")
            type_name = self.expect("IDENT")
            annotation = type_name.text
            if self.match("["):
                self.expect("]")
                annotation += "[]"
        return node("Declaration", name, name=name.text, annotation=annotation)

    def declarations(self, required=True):
        result = [self.declaration(required)]
        while self.match(","):
            result.append(self.declaration(required))
        return result

    def definition(self):
        name = self.expect("IDENT")
        self.expect("(")
        params = [] if self.at(")") else self.declarations()
        self.expect(")")
        if self.match("=>"):
            result = node("Formula", name, name=name.text, params=params,
                          body=self.expression())
            self.match(";")
            return result
        requires = self.expression() if self.match("requires") else None
        self.expect("returns")
        results = self.declarations()
        ensures = self.expression() if self.match("ensures") else None
        uses = self.declarations(required=False) if self.match("uses") else []
        return node("Function", name, name=name.text, requires=requires, ensures=ensures,
                    declarations={"params": params, "returns": results, "uses": uses},
                    body=self.statement())

    def block(self):
        start = self.expect("{")
        statements = []
        while not self.at("}", "EOF"):
            statements.append(self.statement())
        self.expect("}")
        return node("Block", start, statements=statements)

    def statement(self):
        if self.at("{"):
            return self.block()
        if self.at("if", "while"):
            start = self.take()
            self.expect("(")
            condition = self.expression()
            self.expect(")")
            if start.kind == "if":
                then = self.statement()
                otherwise = self.statement() if self.match("else") else None
                return node("If", start, condition=condition, then=then, otherwise=otherwise)
            invariant = self.expression() if self.match("invariant") else None
            return node("While", start, condition=condition, invariant=invariant,
                        body=self.statement())
        if self.at("assert", "assume"):
            start = self.take()
            value = self.expression()
            self.expect(";")
            return node(start.kind.title(), start, expression=value)
        if self.at("IDENT"):
            return self.assignment()
        found = self.current.text or "конец файла"
        raise ParseError(self.current, f"неожиданный токен {found!r} в инструкции")

    def assignment(self):
        start = self.expect("IDENT")
        targets = [node("Name", start, name=start.text)]
        index = None
        if self.match("["):
            index = self.expression()
            self.expect("]")
        else:
            while self.match(","):
                name = self.expect("IDENT")
                targets.append(node("Name", name, name=name.text))
        self.expect("=")
        value = self.expression()
        self.expect(";")
        if index is not None:
            value = node("ArrayUpdate", start, array=node("Name", start, name=start.text),
                         index=index, value=value)
        return node("Assign", start, targets=targets, value=value)

    def expression(self, min_precedence=1):
        left = self.unary()
        while PRECEDENCE.get(self.current.kind, 0) >= min_precedence:
            op = self.take()
            right = self.expression(PRECEDENCE[op.kind] + (op.kind != "->"))
            left = node("Binary", op, operator=op.kind, left=left, right=right)
        return left

    def unary(self):
        if self.at("not", "-"):
            op = self.take()
            operand = self.expression(4) if op.kind == "not" else self.unary()
            return node("Unary", op, operator=op.kind, operand=operand)
        return self.primary()

    def primary(self):
        start = self.take()
        if start.kind == "NUMBER":
            # The JVM observes int literals modulo 2**32, including very long ones.
            value = 0
            for digit in start.text:
                value = (10 * value + int(digit)) & 0xFFFFFFFF
            return node("Int", start, value=value)
        if start.kind in ("true", "false"):
            return node("Bool", start, value=start.kind == "true")
        if start.kind == "(":
            result = self.expression()
            self.expect(")")
            return result
        if start.kind in ("forall", "exists"):
            self.expect("(")
            bound = self.declaration(required=True)
            self.expect("|")
            body = self.expression()
            self.expect(")")
            return node("Quantifier", start, quantifier=start.kind, bound=bound, body=body)
        if start.kind in ("IDENT", "length"):
            name = node("Name", start, name=start.text)
            if self.match("("):
                args = []
                if not self.at(")"):
                    args.append(self.expression())
                    while self.match(","):
                        args.append(self.expression())
                self.expect(")")
                return node("Call", start, function=name, args=args)
            if start.kind == "IDENT" and self.match("["):
                index = self.expression()
                self.expect("]")
                return node("Index", start, array=name, index=index)
            return name
        raise ParseError(start, f"ожидалось выражение, получено {start.text or 'конец файла'!r}")


def parse(source):
    return Parser(tokenize(source)).program()
