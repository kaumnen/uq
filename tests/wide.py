#!/usr/bin/env python3
"""Files in UTF-16 give the same as in UTF-8, and -i leaves them in UTF-16: wide.py BINARY"""
import codecs, os, subprocess, sys, tempfile

FILES = {
    "a.yaml": ("# é\na:   žš 😀 # ü\nb: [1,2]\n---\nc: 1\n", ".a = \"ő\"", ".b[0]"),
    "crlf.yaml": ("# é\r\na:   žš # ü\r\nb: 2\r\n", ".b = 3", ".a"),
    "a.json": ('{"a":   "žš 😀", "b": [1,2]}\n', ".b[1] = \"ő😀\"", ".a"),
    "a.jsonc": ('{\n  // é\n  "a":   "žš 😀",\n}\n', ".b = 1", ".a"),
    "a.toml": ('a   = "žš 😀" # é\n[t]\nb = [1,2]\n', ".t.b += 3", ".a"),
    "a.ini": ("; é\na   = žš\n[t]\nb = 2\n", ".t.b = \"ő\"", ".a"),
    "a.xml": ('<?xml version="1.0" encoding="utf-16"?>\n<a x="é">žš 😀</a>\n', ".a.b = 1", ".a"),
    "a.csv": ("a,b\nžš,2\n", ".[0].b = \"ő\"", ".[0].a"),
    "a.properties": ("# é\na = žš\nb = 2\n", ".b = 3", ".a"),
    "a.tf": ('a   = "žš 😀" # é\nb {\n  c = 1\n}\n', ".b.c = 2", ".a"),
    "a.lua": ('return {\n\ta = "žš"; -- é\n}\n', ".b = 1", ".a"),
}
count = [0, 0]


def check(name, good, seen=""):
    count[not good] += 1
    if not good:
        print(f"wrong: {name}\n  {seen}")


def run(binary, *args, stdin=None):
    p = subprocess.run([binary, *args], input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL, capture_output=True)
    return p.returncode, p.stdout, p.stderr


def put(name, data):
    with open(name, "wb") as f:
        f.write(data)


def get(name):
    with open(name, "rb") as f:
        return f.read()


def main():
    binary = os.path.abspath(sys.argv[1])
    with tempfile.TemporaryDirectory() as folder:
        os.chdir(folder)
        for mark, code in ((codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF16_BE, "utf-16-be")):
            def wide(text):
                return mark + text.encode(code)

            for name, (text, change, read) in FILES.items():
                for expr in (".", read, change):
                    put(name, text.encode())
                    want = run(binary, expr, name)
                    put(name, wide(text))
                    got = run(binary, expr, name)
                    check(f"{code} {name} {expr}", got == want and want[0] == 0, (got, want))
                put(name, text.encode())
                piped = run(binary, "-p", "auto" if name.endswith("yaml") else os.path.splitext(name)[1][1:], read, "-", stdin=wide(text))
                check(f"{code} {name} from stdin", piped[0] == 0 and piped[1] == run(binary, "-p", "auto" if name.endswith("yaml") else os.path.splitext(name)[1][1:], read, name)[1], piped)
                for expr in (".", change):
                    put(name, text.encode())
                    want = run(binary, "-i", expr, name)
                    new = get(name).decode()
                    put(name, wide(text))
                    got = run(binary, "-i", expr, name)
                    check(f"{code} {name} -i {expr}", got == want == (0, b"", b"") and get(name) == wide(new), (got, want, get(name), new))
            put("a.nt", wide("a: 1\n"))
            check(f"{code} nestedtext", run(binary, ".", "a.nt")[0] == 1)
            put("a.yaml", "a: 1\n".encode())
            put("b.yaml", wide("b: žš\n"))
            put("expr", wide(".b\n"))
            check(f"{code} load", run(binary, 'load("b.yaml").b', "a.yaml")[1] == "žš\n".encode())
            check(f"{code} load_str", run(binary, 'load_str("b.yaml")', "a.yaml")[1] == "b: žš\n\n".encode())
            check(f"{code} second file", run(binary, "ea", ". as $x ireduce ({}; . * $x)", "a.yaml", "b.yaml")[1] == "a: 1\nb: žš\n".encode())
            check(f"{code} expression in a file", run(binary, "--from-file", "expr", "b.yaml")[1] == "žš\n".encode())
            for bad in (wide("a: b")[:-1], wide("a: ") + "😀".encode(code)[:2], wide("a: ") + "😀".encode(code)[2:]):
                put("bad.yaml", bad)
                code_, out, err = run(binary, "-i", ".b = 1", "bad.yaml")
                check(f"{code} {bad}", code_ == 1 and b"invalid UTF-16 at byte " in err and get("bad.yaml") == bad, (code_, out, err))
        os.chdir("/")
    print(f"{count[0]} right, {count[1]} wrong")
    sys.exit(count[1] > 0)


if __name__ == "__main__":
    main()
