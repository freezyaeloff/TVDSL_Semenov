"""Command line interface for the Funny compiler."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from . import frontend
from .flow import successors
from .ir import generate
from .jvm import emit_class
from .optimize import optimize
from .semantic import check


RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
JAR = RUNTIME / "funny-runtime.jar"


def write_class(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(data)
            file.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def class_name_for(source):
    if source == Path("-"):
        return "Main"
    name = re.sub(r"[^A-Za-z0-9_]", "_", source.stem)
    return name[:1].upper() + name[1:] if name and not name[0].isdigit() else "Funny_" + name


def compile_runner(directory):
    command = ["javac", "-cp", str(JAR), "-d", str(directory), str(RUNTIME / "$FunnyRunner.java")]
    subprocess.run(command, check=True)


def java_command(directory, class_name, method, arguments):
    return ["java", "-Xverify:all", "-cp", os.pathsep.join(map(str, (directory, JAR))),
            "$FunnyRunner", class_name, method, *arguments]


def format_arguments(function, raw):
    arguments = json.loads(raw)
    params = function["params"]
    if not isinstance(arguments, list) or len(arguments) != len(params):
        raise ValueError(f"--args: ожидается JSON-массив из {len(params)} аргументов")

    def integer(value):
        if type(value) is not int or not -(2**31) <= value < 2**31:
            raise ValueError("--args: элементы должны быть целыми числами JVM int")
        return str(value)

    result = []
    for param, value in zip(params, arguments):
        if function["types"][param] == "int":
            result.append(integer(value))
        elif isinstance(value, list):
            result.append(",".join(map(integer, value)))
        else:
            raise ValueError("--args: аргумент типа int[] должен быть JSON-массивом")
    return result


def display(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def parse_args(argv):
    cli = argparse.ArgumentParser(description="Компилятор Funny → JVM")
    commands = cli.add_subparsers(dest="command", required=True)
    descriptions = {
        "tokens": "показать токены",
        "ast": "показать типизированный AST",
        "check": "проверить синтаксис и типы",
        "ir": "показать TAC по базовым блокам",
        "cfg": "показать граф базовых блоков",
        "compile": "собрать файл .class",
        "run": "собрать и вызвать метод на JVM",
    }
    for name, description in descriptions.items():
        cmd = commands.add_parser(name, help=description)
        cmd.add_argument("source", type=Path, help="исходный файл Funny или - для stdin")
        if name == "ast":
            cmd.add_argument("--untyped", action="store_true", help="AST сразу после разбора")
        if name in {"ir", "cfg", "compile", "run"}:
            cmd.add_argument("--no-opt", action="store_true", help="пропустить оптимизацию TAC")
        if name in {"compile", "run"}:
            cmd.add_argument("--class-name", help="переопределить имя JVM-класса")
        if name == "compile":
            cmd.add_argument("-o", "--output", type=Path, default=Path("."),
                             help="каталог назначения или путь к .class")
        if name == "run":
            cmd.add_argument("--method", default="main", help="метод Funny (по умолчанию main)")
            cmd.add_argument("--args", default="[]", help='аргументы JSON, например "[[1, 2], 2]"')
    return cli.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        source = (sys.stdin.read() if args.source == Path("-")
                  else args.source.read_text(encoding="utf-8-sig"))
        if args.command == "tokens":
            display([asdict(token) for token in frontend.tokenize(source)])
            return 0
        if args.command == "ast" and args.untyped:
            display(frontend.parse(source))
            return 0
        result = check(source)
        if args.command == "ast":
            display(result)
        if result["errors"]:
            for error in result["errors"]:
                print(f"{args.source}:{error['line']}:{error['column']}: "
                      f"{error['code']}: {error['message']}", file=sys.stderr)
            return 1
        if args.command in ("ast", "check"):
            return 0

        program = generate(result)
        if not args.no_opt:
            program = optimize(program)
        if args.command == "ir":
            display(program)
            return 0
        if args.command == "cfg":
            display({name: successors(fun) for name, fun in program["functions"].items()})
            return 0

        class_name = args.class_name or class_name_for(args.source)
        if args.command == "compile":
            output = args.output
            if output.suffix == ".class" and not output.is_dir():
                if args.class_name and args.class_name != output.stem:
                    raise ValueError("--class-name должен совпадать с именем файла .class")
                class_name = output.stem
            else:
                output /= class_name + ".class"
            write_class(output, emit_class(program, class_name))
            print(output)
            return 0

        functions = program["functions"]
        if args.method not in functions:
            raise ValueError(f"не найден метод '{args.method}', доступно: {', '.join(functions)}")
        arguments = format_arguments(functions[args.method], args.args)
        with tempfile.TemporaryDirectory(prefix="funny-jvm-") as directory:
            directory = Path(directory)
            write_class(directory / (class_name + ".class"), emit_class(program, class_name))
            compile_runner(directory)
            return subprocess.run(java_command(directory, class_name, args.method, arguments)).returncode
    except frontend.ParseError as error:
        print(f"{args.source}:{error.token.line}:{error.token.column}: "
              f"E_{error.phase.upper()}: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, RecursionError, subprocess.CalledProcessError) as error:
        print(f"{args.source}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
