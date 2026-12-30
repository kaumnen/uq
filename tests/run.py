#!/usr/bin/env python3
"""Compare a binary with the recorded yq results: run.py BINARY [ID_FILTER]"""
import collections, json, os, re, shlex, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
UNSUPPORTED = 3  # uq's exit code for "yq can do this, uq can't yet"
WINDOWS = os.name == "nt"
# Git for Windows has an echo.exe
PATH, ECHO = (os.path.dirname(shutil.which("echo") or ""), "echo") if WINDOWS else ("/usr/bin:/bin", "/bin/echo")


def argv(case):
    flags, expr = shlex.split(case.get("flags") or ""), case.get("expr", "")
    dashes = ["--"] if expr.startswith("-") else []
    if case.get("doc2"):
        return ["ea", *flags, *dashes, expr, "sample.yml", "another.yml"]
    if case.get("doc"):
        return [*flags, *dashes, expr, "sample.yml"]
    return [*flags, "-n", *dashes, expr]


def execute(binary, case, examples, timeout=20):
    # some expressions load ../../examples/...
    with tempfile.TemporaryDirectory() as tmp:
        cwd = os.path.join(tmp, "a", "b")
        os.makedirs(cwd)
        os.symlink(examples, os.path.join(tmp, "examples"))
        for key, name in (("doc", "sample.yml"), ("doc2", "another.yml")):
            if case.get(key):
                with open(os.path.join(cwd, name), "w", encoding="utf-8", newline="") as f:
                    f.write(case[key])
        env = {"PATH": PATH, "HOME": tmp, "TZ": "UTC", **(case.get("env") or {})}
        try:
            r = subprocess.run([binary, *argv(case)], cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                               timeout=timeout)
        except subprocess.TimeoutExpired:
            return "timeout", "", ""
        return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


# formats that have no null
FLAT = "(csv|tsv|xml|props|ini|sh)"


def without_notes(want, got):
    """Both without comments, when uq has all that yq has. In properties it has more: those below the last key, and those over
    several lines and behind a value get lines of their own"""
    def parts(s):
        s = re.sub(r"\x1b\[\d*m", "", s)
        lines = [x for x in re.sub(r"<!--.*?-->", lambda m: "\n# " + m[0][4:-3].replace("\n", "\n# ") + "\n", s, flags=re.S).split("\n") if x.strip()]
        note = re.compile(r"\s*#")
        return [x for x in lines if not note.match(x)], re.sub(r"[#\s]", "", "".join(x for x in lines if note.match(x)))

    (ours, more), (theirs, notes) = parts(got), parts(want)
    # with several documents they can be in between
    rest = iter(more)
    return ("\n".join(theirs), "\n".join(ours)) if all(c in rest for c in notes) else (want, got)


def alike(want, got, about, doc):
    """Whether two outputs differ only where uq means to: text like `no` or `22:22` gets quotes, decimals no exponent, infinity
    is `.inf`, numbers from json keep their digits and null has no text in csv and others. `about` has the flags and the expression,
    `doc` the input"""
    def common(s):
        s = re.sub(r"\x1b\[\d*m", "", s)
        # behind other text too
        s = re.sub(r"[+-]?Inf|NaN", lambda m: {"-": "-.inf", "N": ".nan"}.get(m[0][0], ".inf"), s)
        s = re.sub(r"(?<![\w.])\+?(-?)\.?(inf|nan)\b", lambda m: m[1] + m[2].lower(), s, flags=re.I)
        s = re.sub(r"""(\\*["'])(yes|no|on|off|=|[-+]?\d[\d_]*(:[0-5]?\d)+(\.[\d_]*)?)\1""", r"\2", s, flags=re.I)
        long = r"\d{7,}" if "json" in about or "e+" in want else r"\d{7,15}(?!\d)"
        return re.sub(rf"\d\.?\d*e[+-]\d+|{long}(\.\d+)?|0\.0000\d+", lambda m: repr(float(m[0])), s)

    def without_null(s):
        return re.sub(r"""\s+|\\n|["'\\]|~|null""", "", common(s), flags=re.I)

    if common(want) == common(got):
        return True
    if "props" in about:
        if "@props" in about or "to_props" in about:
            # in a text in json or yaml
            want, got = (x.replace("\\n", "\n").replace('"', "") for x in (want, got))
        want, got = without_notes(want, got)
        if common(want) == common(got):
            return True
    # `!!null x` has a text too, what comes after a pipe can look at it
    odd = "!!null" in doc or re.search(FLAT + r".*\|[^=]", about)
    return bool(re.search(FLAT, about) and (odd or without_null(want) == without_null(got)))


# `{a, "b", $c}` and names of operators with an argument as keys, like in jq
SHORT_PAIR = re.compile(r'''\{(?:[^{}\[\]()]*,)?\s*(?:(?:""|\$?[A-Za-z_][\w-]*)\s*[,}]|[A-Za-z_][\w-]*\s*:)''')


def short_pair(expr):
    return SHORT_PAIR.search(re.sub(r'"(?:\\.|[^"\\])*"', '""', expr))


def mended(run, read, text=False):
    """Whether uq prints yaml in another way because what yq prints can't be read again or has other data. `run` gives what yq or
    uq print with more flags, `read` what yq reads in a text as json, both None when that fails. With `text` the results have yaml
    in a text, and `run("json", ...)` is yq with json there"""
    # each result ends with a 0, and text has its quotes
    flags, as_json = ["-0", "-N", "-C=false", "-r=false", "-e=false"], ["-o=json", "-I=0"]
    if text:
        outputs = [run(who, *flags, *as_json) for who in ("json", "yq", "uq")]
    else:
        outputs = [run("yq", *flags, *as_json), run("yq", *flags), run("uq", *flags)]
    if None in outputs:
        return False
    data, theirs, ours = ([x.strip() for x in s.split("\0")] for s in outputs)
    if theirs == ours or not len(data) == len(theirs) == len(ours):
        return False

    def value(s):
        s = json.loads(s) if text and s.startswith('"') else s
        return (read(s) or "").strip()

    return all(a == b or value(a) != (value(d) if text else d) == value(b) for d, a, b in zip(data, theirs, ours))


def verdict(case, code, stdout):
    if code == UNSUPPORTED:
        return "unsupported"
    if (code, stdout) == (case["exit"], case["stdout"]):
        return "same"
    if (code, case["exit"]) == (0, 1) and short_pair(case.get("expr", "")):
        return "different on purpose"
    about, doc = f"{case.get('flags')} {case.get('expr')}", f"{case.get('doc')}{case.get('doc2')}"
    return "different on purpose" if code == case["exit"] and alike(case["stdout"], stdout, about, doc) else "wrong"


def main():
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    binary = os.path.abspath(sys.argv[1])
    wanted = sys.argv[2] if len(sys.argv) == 3 else ""
    with open(os.path.join(HERE, "cases.jsonl"), encoding="utf-8") as f:
        cases = [json.loads(line.replace("/bin/echo", ECHO)) for line in f]
    cases = [c for c in cases if wanted in c["id"]]
    if not cases:
        sys.exit(f"no case id contains {wanted!r}")
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        results = list(pool.map(lambda c: execute(binary, c, os.path.join(HERE, "examples")), cases))
    count = collections.Counter()
    for case, (code, stdout, stderr) in zip(cases, results):
        kind = verdict(case, code, stdout)
        count[kind] += 1
        if kind == "wrong":
            print(f"{case['id']}: {shlex.join(argv(case))}")
            print(f"  yq   exit {case['exit']} {case['stdout']!r}")
            print(f"  uq  exit {code} {stdout!r} {stderr.strip()[:200]}")
        elif kind == "unsupported" and wanted:
            print(f"{case['id']}: unsupported: {stderr.strip()[:200]}")
    print(f"{count['same']} of {len(cases)} same as yq ({100 * count['same'] / len(cases):.1f}%)")
    print(f"{count['unsupported']} unsupported, {count['wrong']} wrong, {count['different on purpose']} different on purpose")
    sys.exit(1 if count["wrong"] else 0)


if __name__ == "__main__":
    main()
