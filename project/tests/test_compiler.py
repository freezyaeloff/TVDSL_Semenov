"""Frontend, IR, ABI and JVM regression tests."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from check_examples import check_examples
from funny.__main__ import JAR, compile_runner, java_command, write_class
from funny.flow import successors
from funny.frontend import parse, tokenize
from funny.ir import generate
from funny.jvm import emit_class
from funny.optimize import optimize
from funny.semantic import check


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


class FrontendTests(unittest.TestCase):
    def test_tokens_and_locations(self):
        actual = [(t.kind, t.text, t.line, t.column)
                  for t in tokenize("// кириллица\r\nformula(k:int)=>k<=10 → true")]
        self.assertEqual(actual, [
            ("IDENT", "formula", 2, 1), ("(", "(", 2, 8), ("IDENT", "k", 2, 9),
            (":", ":", 2, 10), ("IDENT", "int", 2, 11), (")", ")", 2, 14),
            ("=>", "=>", 2, 15), ("IDENT", "k", 2, 17), ("<=", "<=", 2, 18),
            ("NUMBER", "10", 2, 20), ("->", "→", 2, 23), ("true", "true", 2, 25),
            ("EOF", "", 2, 29),
        ])

    def test_desugared_and_typed_ast(self):
        source = "main() returns a:int[] uses b { b[1] = -2 * 3; a = b; }"
        ast = parse(source)["functions"][0]["body"]["statements"][0]
        self.assertEqual(ast, {
            "type": "Assign", "line": 1, "column": 33,
            "targets": [{"type": "Name", "line": 1, "column": 33, "name": "b"}],
            "value": {
                "type": "ArrayUpdate", "line": 1, "column": 33,
                "array": {"type": "Name", "line": 1, "column": 33, "name": "b"},
                "index": {"type": "Int", "line": 1, "column": 35, "value": 1},
                "value": {
                    "type": "Binary", "line": 1, "column": 43, "operator": "*",
                    "left": {"type": "Unary", "line": 1, "column": 40, "operator": "-",
                             "operand": {"type": "Int", "line": 1, "column": 41, "value": 2}},
                    "right": {"type": "Int", "line": 1, "column": 45, "value": 3},
                },
            },
        })
        result = check(source)
        self.assertEqual(result["errors"], [])
        local = result["ast"]["functions"][0]["declarations"]["uses"][0]
        self.assertEqual(local["declared_type"], {"kind": "array", "element": "int"})

    def test_negative_syntax_with_locations(self):
        for source, code, location in [
            ("f() returns r:int { r = 2\n}", "E_SYNTAX", (2, 1)),
            ("f() returns r:int { r = @; }", "E_LEXICAL", (1, 25)),
            ("f() returns r:int { if (2 > 1 { r = 1; } }", "E_SYNTAX", (1, 31)),
        ]:
            with self.subTest(source=source):
                error = check(source)["errors"][0]
                self.assertEqual(error["code"], code)
                self.assertEqual((error["line"], error["column"]), location)

    def test_negative_semantics(self):
        cases = {
            "E_UNKNOWN_NAME": "f() returns r:int { r = x + 1; }",
            "E_UNKNOWN_FUNCTION": "f() returns r:int { r = missing(); }",
            "E_UNINITIALIZED": "f() returns r:int uses i:int { r = i; }",
            "E_RESULT_UNASSIGNED": "f(n:int) returns r:int { if (n > 0) r = 1; }",
            "E_DUPLICATE": "f(n:int) returns n:int { n = 1; }",
            "E_LOCAL_TYPE": "f() returns r:int { a = true; r = 0; }",
            "E_READONLY": "f(x:int) returns r:int { x = 1; r = x; }",
            "E_TYPE_MISMATCH": "f() returns r:int { if (1) r = 1; else r = 0; }",
            "E_ARGUMENT_COUNT": "f(x:int) returns y:int { y = f(); }",
            "E_TUPLE_CONTEXT": "pair() returns a:int,b:int { a = 1; b = 2; } f() returns r:int r=pair();",
            "E_TUPLE_ARITY": "f() returns r:int { r,x = 1; }",
            "E_JVM_TUPLE_TYPE": "f() returns a:int[],b:int { b=1; }",
            "E_CANNOT_INFER": "f() returns r:int uses x { r=0; }",
            "E_FORMULA_CONTEXT": "p()=>true f() returns r:int { if (p()) r=1; else r=2; }",
        }
        for code, source in cases.items():
            with self.subTest(code=code):
                self.assertIn(code, {e["code"] for e in check(source)["errors"]})
        codes = {e["code"] for e in check("f(a:int[]) returns b:int[] { a[0]=1; }")["errors"]}
        self.assertIn("E_READONLY", codes)
        for source in [
            "f(a:int[]) returns b:int[] { b=1; }",
            "f() returns b:int[] { b[b]=1; }",
            "f(a:int) returns r:int { r=length(a); }",
            "f(a:int) returns r:int { r=a; assert r; }",
            "f(a:int) requires r > 0 returns r:int { r=a; }",
            "f(a:int) returns r:int ensures i>a uses i:int { r=a; i=1; }",
            "p(a:int)=>true f() returns r:int { r=1; assert p(); }",
        ]:
            with self.subTest(source=source):
                self.assertTrue(check(source)["errors"])

    def test_ir_cfg_and_optimization(self):
        source = """main(x:int) returns r:int {
            y = (2 + 3) * 4;
            z = x + 0;
            waste = x + 8;
            trap = x / y;
            if (false) r = 100; else r = z + y;
        }"""
        raw = generate(check(source))
        before = raw["functions"]["main"]
        after = optimize(raw)["functions"]["main"]
        self.assertEqual(set(successors(after)), set(after["blocks"]))
        self.assertTrue(all(set(edges) <= set(after["blocks"]) for edges in successors(after).values()))
        ir_ops = [ins for block in after["blocks"].values() for ins in block]
        self.assertTrue(any(20 in ins["args"] for ins in ir_ops))
        self.assertTrue(any(ins["op"] == "/" for ins in ir_ops))
        self.assertLess(sum(map(len, after["blocks"].values())), sum(map(len, before["blocks"].values())))
        branched = generate(check("f(n:int) returns r:int { r=0; while(r<n) r=r+1; }"))
        self.assertIn(["B2", "B3"], successors(branched["functions"]["f"]).values())


class JvmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.directory = Path(cls.temp.name)
        compile_runner(cls.directory)

    def run_program(self, source, expected, method="main", args=(), optimized=True,
                    exception=None, class_name="Example"):
        analysis = check(source)
        self.assertEqual(analysis["errors"], [])
        program = generate(analysis)
        if optimized:
            program = optimize(program)
        artifact = self.directory / (class_name + ".class")
        write_class(artifact, emit_class(program, class_name))
        result = subprocess.run(java_command(self.directory, class_name, method, args),
                                capture_output=True, text=True, timeout=10)
        if exception:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(exception, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), expected)
        return artifact

    def test_user_fixtures(self):
        sqrt = (FIXTURES / "sqrt.txt").read_text()
        reverse = (FIXTURES / "reverse.txt").read_text()
        for optimized in (True, False):
            for number, expected in [(0, 0), (1, 1), (27, 5), (144, 12)]:
                with self.subTest(number=number, optimized=optimized):
                    self.run_program(sqrt, str(expected), args=(str(number),), optimized=optimized)
            for array, expected in [
                ((9,), "[9]"), ((1, 2, 3, 4), "[4, 3, 2, 1]"),
                ((1, -2, 3, 4, 5), "[5, 4, 3, -2, 1]"),
            ]:
                with self.subTest(array=array, optimized=optimized):
                    self.run_program(reverse, expected, args=(",".join(map(str, array)), str(len(array))),
                                     optimized=optimized)

    def test_array_copy_growth_and_entry_initialization(self):
        source = """grow(a:int[]) returns r:int[] uses b, empty:int[] {
            b = a;
            b[3] = 17;
            r[0] = a[0];
            r[1] = length(b);
            r[2] = b[2];
            r[3] = b[3];
            r[4] = length(empty);
        }
        main() returns r:int[] uses later {
            n = length(later);
            later[0] = 42;
            r = grow(later);
            r[5] = n;
        }"""
        artifact = self.run_program(source, "[42, 4, 0, 17, 0, 0]")
        out = subprocess.check_output(["javap", "-s", "-classpath",
                                       os.pathsep.join(map(str, (self.directory, JAR))),
                                       artifact.stem], text=True)
        self.assertIn("public final class Example", out)
        self.assertIn("public static ImmutableIntArray grow(ImmutableIntArray);", out)
        self.assertIn("(LImmutableIntArray;)LImmutableIntArray;", out)

    def test_tuple_abi_forward_calls_and_recursion(self):
        source = """main() returns p:int,q:int,t:int {
            p,q,t = split(fact(5));
            p,q = swap(p,q);
        }
        swap(x:int,y:int) returns a:int,b:int { a=y; b=x; }
        split(v:int) returns x:int,y:int,z:int { x=v/8; y=v-x; z=x+y; }
        fact(n:int) returns f:int { if(n==0) f=1; else f=n * fact(n-1); }"""
        artifact = self.run_program(source, "[105, 15, 120]")
        out = subprocess.check_output(["javap", "-s", "-classpath", str(self.directory),
                                       artifact.stem], text=True)
        self.assertIn("public static int[] main();", out)
        self.assertIn("descriptor: ()[I", out)

    def test_short_circuit_and_integer_semantics(self):
        source = """main() returns r:int {
            if (not 1 == 2 and (true or 1/0 > 0) and (false -> 1/0 == 0))
                r = 2147483647 + 1 + (-9 / 4);
            else r = 0;
            assert false;
            assume false;
        }"""
        for optimized in (True, False):
            self.run_program(source, "2147483646", optimized=optimized)
            self.run_program("main() returns r:int if (true) r = 11;", "11", optimized=optimized)

    def test_runtime_exceptions_survive_optimization(self):
        for source, exception in [
            ("main() returns r:int { z = 1/0; r=7; }", "ArithmeticException"),
            ("main() returns r:int uses a:int[] { z=a[0]; r=7; }", "ArrayIndexOutOfBoundsException"),
            ("main() returns r:int[] { r[-1]=0; }", "ArrayIndexOutOfBoundsException"),
        ]:
            for optimized in (True, False):
                self.run_program(source, "", exception=exception, optimized=optimized)

    def test_cli_compile_and_run(self):
        with tempfile.TemporaryDirectory() as output:
            artifact = Path(output) / "Root.class"
            result = subprocess.run([sys.executable, "-m", "funny", "compile",
                                     str(FIXTURES / "sqrt.txt"), "-o", str(artifact)],
                                    cwd=ROOT, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(artifact.read_bytes()[:4], b"\xca\xfe\xba\xbe")
        result = subprocess.run([sys.executable, "-m", "funny", "run",
                                 str(FIXTURES / "reverse.txt"), "--args", "[[4, 9], 2]"],
                                cwd=ROOT, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "[9, 4]")

    def test_official_course_examples(self):
        for name, ok, detail in check_examples(self.directory):
            with self.subTest(fixture=str(name)):
                self.assertTrue(ok, detail)


if __name__ == "__main__":
    unittest.main()
