"""Emit a JVM class file directly from the Funny IR."""

import re
import struct


ARRAY_CLASS = "ImmutableIntArray"
ARRAY = "LImmutableIntArray;"
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
BINARY = {"+": 0x60, "-": 0x64, "*": 0x68, "/": 0x6C}
# if_icmp<condition>
COMPARE = {"==": 0x9F, "!=": 0xA0, "<": 0xA1, ">=": 0xA2, ">": 0xA3, "<=": 0xA4}
ARRAY_CALLS = {"length": ("length", "()I"),
               "index": ("get", "(I)I"),
               "update": ("with", "(II)" + ARRAY)}


def u2(value):
    return struct.pack(">H", value)


def u4(value):
    return struct.pack(">I", value)


def slot_type(value_type):
    if value_type in ("int", "bool"):
        return "I"
    return "[I" if value_type["kind"] == "tuple" else ARRAY


def descriptor(function):
    types = function["types"]
    params = "".join(slot_type(types[name]) for name in function["params"])
    results = function["returns"]
    result = slot_type(types[results[0]]) if len(results) == 1 else "[I"
    return f"({params}){result}"


class ConstantPool:
    def __init__(self):
        self.items = {}

    def add(self, data):
        if data not in self.items:
            if len(self.items) >= 65534:
                raise ValueError("превышен размер таблицы констант JVM")
            self.items[data] = len(self.items) + 1
        return self.items[data]

    def utf8(self, value):
        # Names and descriptors in this backend consist of ASCII characters.
        encoded = value.encode("ascii")
        if len(encoded) > 65535:
            raise ValueError("слишком длинное имя JVM")
        return self.add(b"\x01" + u2(len(encoded)) + encoded)

    def integer(self, value):
        return self.add(b"\x03" + struct.pack(">i", value))

    def class_ref(self, name):
        return self.add(b"\x07" + u2(self.utf8(name)))

    def method_ref(self, owner, name, desc):
        owner_index = self.class_ref(owner)
        name_type = self.add(b"\x0c" + u2(self.utf8(name)) + u2(self.utf8(desc)))
        return self.add(b"\x0a" + u2(owner_index) + u2(name_type))

    def pack(self):
        return u2(len(self.items) + 1) + b"".join(self.items)


class Method:
    def __init__(self, owner, pool, function, signatures):
        self.owner = owner
        self.pool = pool
        self.function = function
        self.signatures = signatures
        self.code = bytearray()
        self.labels = {}
        self.fixups = []
        params = function["params"]
        types = function["types"]
        names = [*params, *(name for name in types if name not in params)]
        if len(names) > 65535:
            raise ValueError("превышен лимит локальных слотов JVM")
        self.slots = {name: index for index, name in enumerate(names)}
        self.types = {name: slot_type(typ) for name, typ in types.items()}
        self.max_stack = 4

    def emit(self, *data):
        self.code.extend(data)

    def constant(self, value):
        if -1 <= value <= 5:
            self.emit(0x03 + value)  # iconst_m1 through iconst_5
        elif -128 <= value <= 127:
            self.emit(0x10, value & 0xFF)  # bipush
        elif -32768 <= value <= 32767:
            self.emit(0x11, *struct.pack(">h", value))  # sipush
        else:
            self.emit(0x13, *u2(self.pool.integer(value)))  # ldc_w

    def local(self, name, int_op, ref_op):
        op = int_op if self.types[name] == "I" else ref_op
        slot = self.slots[name]
        if slot <= 255:
            self.emit(op, slot)
        else:
            self.emit(0xC4, op, *u2(slot))  # wide

    def load(self, value):
        if isinstance(value, str):
            self.local(value, 0x15, 0x19)  # iload / aload
        else:
            self.constant(int(value))

    def invoke(self, op, owner, name, desc):
        self.emit(op, *u2(self.pool.method_ref(owner, name, desc)))

    def jump(self, label):
        self.fixups.append((len(self.code), label))
        self.emit(0xC8, 0, 0, 0, 0)  # goto_w

    def return_values(self, args):
        if len(args) == 1:
            self.load(args[0])
            result = self.function["returns"][0]
            self.emit(0xAC if self.types[result] == "I" else 0xB0)
            return
        self.constant(len(args))
        self.emit(0xBC, 10)  # newarray int
        for index, value in enumerate(args):
            self.emit(0x59)  # dup
            self.constant(index)
            self.load(value)
            self.emit(0x4F)  # iastore
        self.emit(0xB0)  # areturn

    def instruction(self, ins):
        op, args = ins["op"], ins["args"]
        if op == "ret":
            self.return_values(args)
            return
        if op == "jmp":
            self.jump(ins["targets"][0])
            return
        if op == "br":
            self.load(args[0])
            self.emit(0x99, 0, 8)  # ifeq skips the first goto_w
            self.jump(ins["targets"][0])
            self.jump(ins["targets"][1])
            return

        for arg in args:
            self.load(arg)
        if op == "empty_array":
            self.constant(0)
            self.emit(0xBC, 10)
            self.invoke(0xB8, ARRAY_CLASS, "of", "([I)" + ARRAY)
        elif op == "call":
            callee = ins["callee"]
            self.max_stack = max(self.max_stack, len(args))
            self.invoke(0xB8, self.owner, callee, self.signatures[callee])
        elif op in ARRAY_CALLS:
            name, desc = ARRAY_CALLS[op]
            self.invoke(0xB6, ARRAY_CLASS, name, desc)
        elif op == "tuple_get":
            self.emit(0x2E)  # iaload
        elif op in BINARY:
            self.emit(BINARY[op])
        elif op in COMPARE:
            # cmp -> true, iconst_0, goto end, true: iconst_1
            self.emit(COMPARE[op], 0, 7, 0x03, 0xA7, 0, 4, 0x04)
        elif op == "neg":
            self.emit(0x74)  # ineg
        elif op == "not":
            self.emit(0x04, 0x82)  # iconst_1; ixor
        elif op != "mov":
            raise ValueError(f"неподдерживаемая инструкция IR '{op}'")
        self.local(ins["dest"], 0x36, 0x3A)  # istore / astore

    def pack(self, name, desc):
        for label, code in self.function["blocks"].items():
            self.labels[label] = len(self.code)
            for ins in code:
                self.instruction(ins)
        if len(self.code) >= 65536:
            raise ValueError(f"метод '{name}' превышает лимит JVM в 65535 байт")
        for pos, label in self.fixups:
            struct.pack_into(">i", self.code, pos + 1, self.labels[label] - pos)
        # max_stack, max_locals, code, no exception handlers or code attributes.
        body = u2(self.max_stack) + u2(len(self.slots)) + u4(len(self.code)) + self.code + u2(0) * 2
        attribute = u2(self.pool.utf8("Code")) + u4(len(body)) + body
        return (u2(0x0009) + u2(self.pool.utf8(name)) + u2(self.pool.utf8(desc))
                + u2(1) + attribute)


def emit_class(program, class_name):
    if not NAME.fullmatch(class_name) or class_name == ARRAY_CLASS:
        raise ValueError(f"недопустимое имя JVM-класса '{class_name}'")
    pool = ConstantPool()
    this_class = pool.class_ref(class_name)
    super_class = pool.class_ref("java/lang/Object")
    functions = program["functions"]
    if len(functions) > 65535:
        raise ValueError("превышен лимит методов JVM")
    signatures = {name: descriptor(function) for name, function in functions.items()}
    methods = [Method(class_name, pool, function, signatures).pack(name, signatures[name])
               for name, function in functions.items()]
    # Version 49 uses JVM type inference for method frames (Java 5+, runtime Java 8+).
    header = b"\xca\xfe\xba\xbe" + u2(0) + u2(49)
    class_info = u2(0x0031) + u2(this_class) + u2(super_class)
    return (header + pool.pack() + class_info + u2(0) * 2  # no interfaces or fields
            + u2(len(methods)) + b"".join(methods) + u2(0))  # no class attributes
