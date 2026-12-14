"""Run and report each official Funny example."""

import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from funny.__main__ import compile_runner, java_command, write_class
from funny.ir import generate
from funny.jvm import emit_class
from funny.optimize import optimize
from funny.semantic import check


ROOT = Path(__file__).resolve().parent
COURSE = Path(os.environ.get("FUNNY_COURSE_EXAMPLES", ROOT / "examples"))
OUTPUTS = {
    "good_basic": ("main", (), "7"), "good_parentheses": ("main", (), "-3"),
    "good_precedence": ("main", (), "3"), "good_unary": ("main", (), "1"),
    "good_calls_single": ("main", (), "5"), "good_nested_calls": ("main", (), "8"),
    "good_chain_multi": ("main", (), "9"), "good_multi_return": ("main", (), "1"),
    "good_if_basic": ("abs", ("-4",), "4"), "good_nested_if": ("choose", ("6", "5"), "6"),
    "good_while_basic": ("sum", ("5",), "10"), "good_array_head": ("head", ("7,8",), "7"),
    "good_arrays_read_copy": ("head", ("8,9",), "8"),
    "good_array_update_nested": ("setdiag", ("5,6",), "[1, 3]"),
    "good_array_update_sugar": ("setfirst", ("5,6",), "[42, 6]"),
    "growarray": ("growarray", (), "[42, 0, 0, 17]"),
    "good_length_bounds": ("getlast", ("3,4,5",), "5"),
    "good_length_sum": ("sum2", ("3,4,5",), "8"),
    "good_requires_ensures": ("incpos", ("4",), "5"),
    "good_invariant_sum": ("sum", ("5",), "10"),
    "good_assert_assume": ("safe_div", ("9", "2"), "4"),
    "good_formulas_sorted": ("check_sorted", ("1,2,3",), "1"),
    "good_recursion_fact": ("fact", ("6",), "720"),
    "good_minmax_normalize": ("normalize", ("6,7,1",), "[1, 7, 1]"),
    "sqrt": ("main", ("81",), "9"),
    "reverse": ("main", ("1,2,3,4", "4"), "[4, 3, 2, 1]"),
}
DIAGNOSTICS = {
    "bad_missing_semicolon": "E_SYNTAX",
    "bad_unknown_identifier": "E_UNKNOWN_NAME",
    "bad_arg_count": "E_ARGUMENT_COUNT",
    "bad_unknown_function": "E_UNKNOWN_FUNCTION",
    "bad_multi_in_expr": "E_TUPLE_CONTEXT",
    "bad_tuple_mismatch": "E_TUPLE_CONTEXT",
    "bad_int_condition": "E_TYPE_MISMATCH",
    "bad_missing_paren": "E_SYNTAX",
    "bad_modify_param": "E_READONLY",
    # The original example writes to its parameter n.
    "good_while_nested": "E_READONLY",
    "bad_modify_param_array": "E_READONLY",
    "bad_index_not_int": "E_TYPE_MISMATCH",
    "bad_length_on_int": "E_TYPE_MISMATCH",
    "bad_ensures_unknown": "E_UNKNOWN_NAME",
    "bad_invariant_undeclared": "E_UNKNOWN_NAME",
    "bad_assert_nonpredicate": "E_TYPE_MISMATCH",
    "bad_formula_arity": "E_ARGUMENT_COUNT",
    "bad_arg_mismatch_recursion": "E_ARGUMENT_COUNT",
    "bad_minmax_tuple_use": "E_TUPLE_CONTEXT",
}


def check_examples(directory, course=COURSE):
    paths = sorted(course.glob("step*/*.funny"))
    expected = Counter([*OUTPUTS, *DIAGNOSTICS])
    found = Counter(path.stem for path in paths)
    if found != expected:
        details = []
        if missing := expected - found:
            details.append("отсутствуют " + ", ".join(sorted(missing)))
        if extra := found - expected:
            details.append("лишние файлы " + ", ".join(sorted(extra)))
        raise ValueError(f"{course}: " + "; ".join(details))

    class_name = "CourseExample"
    artifact = directory / (class_name + ".class")
    for path in paths:
        name = path.relative_to(course)
        analysis = check(path.read_text(encoding="utf-8"))
        codes = sorted({error["code"] for error in analysis["errors"]})
        if path.stem in DIAGNOSTICS:
            code = DIAGNOSTICS[path.stem]
            if code in codes:
                yield name, True, f"ожидаемая ошибка {code}"
            else:
                actual = ", ".join(codes) or "ошибок нет"
                yield name, False, f"ожидалась ошибка {code}, получено {actual}"
            continue
        if codes:
            yield name, False, "ошибки компиляции " + ", ".join(codes)
            continue

        method, args, expected_output = OUTPUTS[path.stem]
        program = optimize(generate(analysis))
        write_class(artifact, emit_class(program, class_name))
        try:
            result = subprocess.run(java_command(directory, class_name, method, args),
                                    capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired:
            yield name, False, "запуск JVM превысил 10 секунд"
            continue
        output = result.stdout.strip()
        if result.returncode:
            yield name, False, result.stderr.strip() or f"код JVM {result.returncode}"
        elif output != expected_output:
            yield name, False, f"ожидалось {expected_output!r}, получено {output!r}"
        else:
            yield name, True, f"вывод {output}"


def main():
    passed = failed = 0
    try:
        with tempfile.TemporaryDirectory(prefix="funny-examples-") as directory:
            directory = Path(directory)
            compile_runner(directory)
            for name, ok, detail in check_examples(directory):
                print(f"{'OK' if ok else 'FAIL'} {name.as_posix()} — {detail}")
                passed += int(ok)
                failed += int(not ok)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        return 2
    print(f"Пройдено {passed} из {passed + failed} примеров.")
    return int(failed > 0)


if __name__ == "__main__":
    raise SystemExit(main())
