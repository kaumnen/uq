#!/usr/bin/env python3
"""Check NestedText: nested.py BINARY [SECONDS] [SEED]

The official tests, then random files, right ones and broken ones. The small reader below has to find the same data in them as
uq. Also in what uq prints, in what it makes of JSON and in files after `-i`, where all other lines have to stay."""
import base64, collections, hashlib, json, os, random, re, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from fetch import CACHE, get
from keep import run

TESTS = "https://raw.githubusercontent.com/KenKundert/nestedtext_tests/76222ccdaa4dbcd2a00b0801a343bbec61f0df09/tests.json"
SHA256 = "ab27d0c34d54b46733e2ec7876d4ee9e94ca4bfc29014c53c0b205c9b802955b"

FILE = """# contacts

# the president
president:
    name: Katheryn McDaniel
    address:
        # home
        > 138 Almond Street
        > Topeka, Kansas 20697
    phone:
        cell:   1-210-555-5297
        # work: 1-210-555-3423
    # below phone

    ports:
        [80,443]

    kids:
        -
            name: Joanie
        - Terrance
: # odd key
    > 1

# end
"""

# expression: lines that go, lines that come
EDITS = [
    (".", "", ""),
    ('.president.name = "X"', "    name: Katheryn McDaniel", "    name: X"),
    ('.president.address += "\\nUSA"', "", "        > USA"),
    ('.president.address = "x"', "        > 138 Almond Street\n        > Topeka, Kansas 20697", "        > x"),
    (".president.ports += 8080", "        [80,443]", "        [80, 443, 8080]"),
    ('.president.kids[0].age = "3"', "", "            age: 3"),
    ('.president.kids += {"a": "b"}', "", "        -\n            a: b"),
    ('.president.kids[1] = ["a"]', "        - Terrance", "        -\n            - a"),
    ("del(.president.kids[1])", "        - Terrance", ""),
    ("del(.president.name)", "    name: Katheryn McDaniel", ""),
    ('.a.b = ["", "x\\ny"]', "", "a:\n    b:\n        -\n        -\n            > x\n            > y"),
    ('.a = {} | .b = [] | .c = null', "", "a:\n    {}\nb:\n    []\nc:"),
    ('.["# odd key"] = "2"', "    > 1", "    > 2"),
    ('.president.name line_comment = "hi"', "", "    # hi"),
]

# YAML, NestedText
PRINTED = [
    ("a: 1 # one\n# below\n\nb: [1, ~, yes]\n", "# one\na: 1\n# below\n\nb:\n  - 1\n  -\n  - yes\n"),
    ("'- a': x\n'> b': \"c\\r\\nd\"\n'e: f': ''\n'': {}\n' g': [[]]\n",
     ": - a\n  > x\n: > b\n  > c\n  > d\n: e: f\n  >\n:\n  {}\n:  g\n  -\n    []\n"),
    ('"a\\nb": 1\n"[c": 2\n"d:": 3\n-: 4\n', ": a\n: b\n  > 1\n: [c\n  > 2\nd:: 3\n-: 4\n"),
    ("hello", "> hello\n"),
    ("# only\n", "# only\n"),
    ("a: &x {b: 1}\nc: *x\n", "a:\n  b: 1\nc:\n  b: 1\n"),
    ("{a: 1, a: 2}", None),
    ("[a]: 1\n", None),
]


class Wrong(Exception):
    pass


def read(text):
    """The data, and for each path the lines of its key or item and of all in it."""
    try:
        text = text.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Wrong
    rows, spans = [], {}
    for number, row in enumerate(re.split("\r\n|\r|\n", text)):
        depth = len(row) - len(row.lstrip(" "))
        body = row[depth:]
        if body and body[0] != "#":
            rows.append((depth, body, number))
    at = 0

    def text_at(depth, sign):
        nonlocal at
        out = []
        while at < len(rows) and rows[at][0] == depth and rows[at][1][:2] in (sign, sign + " "):
            out.append(rows[at][1][2:])
            at += 1
        return "\n".join(out)

    def value(depth, path):
        nonlocal at
        body = rows[at][1]
        if body[:2] in (">", "> "):
            return text_at(depth, ">")
        if body[0] in "[{":
            at += 1
            return inline(body)
        out = [] if body[:2] in ("-", "- ") else {}
        while at < len(rows) and rows[at][0] >= depth:
            found, body, first = rows[at]
            if found != depth:
                raise Wrong
            needs = False
            if isinstance(out, list):
                if body[:2] not in ("-", "- "):
                    raise Wrong
                key, rest = len(out), body[2:]
                at += 1
            elif body[:2] in (":", ": "):
                key, rest, needs = text_at(depth, ":"), "", True
            else:
                pair = re.fullmatch(r"([^\s>:#[{-].*?|[>:-](?! ).*?)\s*:(?: (.*))?", body, re.S)
                if not pair or body[:2] in ("-", "- ", ">", "> "):
                    raise Wrong
                key, rest = pair[1], pair[2] or ""
                at += 1
            if not isinstance(out, list) and key in out:
                raise Wrong
            if not rest and at < len(rows) and rows[at][0] > depth:
                rest = value(rows[at][0], path + (key,))
            elif needs:
                raise Wrong
            spans[path + (key,)] = first, rows[at - 1][2]
            if isinstance(out, list):
                out.append(rest)
            else:
                out[key] = rest
        return out

    if not rows:
        return None, spans
    if rows[0][0]:
        raise Wrong
    out = value(0, ())
    if at < len(rows):
        raise Wrong
    return out, spans


def inline(text):
    """A list or a map in one line."""
    at = 0

    def plain(ends):
        nonlocal at
        end = re.compile(f"[{re.escape(ends)}]|$").search(text, at).start()
        at, out = end, text[at:end].strip()
        return out

    def expect(signs):
        nonlocal at
        if text[at:at + 1] not in tuple(signs):
            raise Wrong
        at += 1
        return text[at - 1]

    def value(ends):
        nonlocal at
        at += len(text[at:]) - len(text[at:].lstrip(" \t"))
        if text[at:at + 1] not in ("[", "{"):
            return plain(ends)
        is_map = expect("[{") == "{"
        out = {} if is_map else []
        if text[at:at + 1] == "]}"[is_map]:
            at += 1
        else:
            while True:
                if is_map:
                    key = plain("[]{},:")
                    expect(":")
                    if key in out:
                        raise Wrong
                    out[key] = value("[]{},:")
                else:
                    out.append(value("[]{},"))
                if expect(",]}"[::2] if is_map else ",]") != ",":
                    break
        at += len(text[at:]) - len(text[at:].lstrip(" \t"))
        return out

    out = value("")
    if at < len(text):
        raise Wrong
    return out


WORDS = ["", "a", "b c", "x: y", "- z", "> q", "# no", "[1]", "{", "a, b", "1", "null", "é", "\t", " s ", "k:", ":", "-", ">", "a\nb", "\n", "\n\nq\n", "\"'", "a:b"]
KEYS = ["name", "a", "b", "key one", "c:d", "é", "- x", "> x", ": x", "# x", "[x", "{x", "", "x: y", " x", "x ", "-", ":", ">", "x:", "p\nq", "1", "*", "0"]


def data(rnd, depth=0):
    kind = rnd.random()
    if depth > 3 or depth and kind < .5:
        return rnd.choice(WORDS)
    n = rnd.choice([0, 1, 2, 3, 3, 4, 12 if depth < 2 else 1])
    if kind < .7:
        return [data(rnd, depth + 1) for _ in range(n)]
    keys = rnd.sample(KEYS, min(n, len(KEYS)))
    return {k: data(rnd, depth + 1) for k in keys}


def write(rnd, x, often):
    """A file with `x` in it in one of many layouts."""
    count, step = 0, rnd.choice([1, 2, 3, 4, 4])
    rows = []

    def fits(x, ends):
        if isinstance(x, str):
            return x == x.strip() and not re.search(f"[{re.escape(ends)}\n]", x)
        if isinstance(x, list):
            return all(fits(y, "[]{},") for y in x)
        return all(fits(k, "[]{},:") and fits(v, "[]{},:") for k, v in x.items())

    def one_line(x):
        gap = rnd.choice(["", " "])
        if isinstance(x, str):
            return x
        if isinstance(x, list):
            return "[" + ("," + gap).join(one_line(y) for y in x) + (" " if x == [""] else "") + "]"
        return "{" + ("," + gap).join(f"{k}:{gap}{one_line(v)}" for k, v in x.items()) + "}"

    def note(depth):
        nonlocal count
        while rnd.random() < often:
            if rnd.random() < .4:
                rows.append(rnd.choice(["", "", "  "]))
            count += 1
            rows.append(" " * rnd.choice([depth, depth, depth, 0, depth + step, max(0, depth - step)]) + rnd.choice(["# ", "#", "#   "]) + f"c{count}.")
            if rnd.random() < .3:
                rows.append("")

    def lines(depth, sign, text):
        for i, row in enumerate(text.split("\n")):
            if i:
                note(depth)
            rows.append(" " * depth + sign + (" " + row if row or rnd.random() < .1 else ""))

    def odd(key):
        return not key or key != key.strip() or "\n" in key or ": " in key or key[0] in "#[{" or key[:2] in ("- ", "> ", ": ")

    def put(x, depth):
        """`x` on lines of its own"""
        if isinstance(x, str):
            return lines(depth, ">", x)
        if not x or rnd.random() < .3 and fits(x, ""):
            rows.append(" " * depth + one_line(x))
            return
        for i, (k, v) in enumerate(x.items() if isinstance(x, dict) else enumerate(x)):
            if i:
                note(depth)
            block = isinstance(x, dict) and (odd(k) or rnd.random() < .05)
            if block:
                lines(depth, ":", k)
            else:
                rows.append(" " * depth + (k + (rnd.choice(["", "", " "]) if len(k) > 1 and k[-1] != ":" else "") + ":" if isinstance(x, dict) else "-"))
            if not block and isinstance(v, str) and "\n" not in v and rnd.random() < .9:
                rows[-1] += " " + v if v else ""
                continue
            deeper = depth + step
            note(deeper)
            put(v, deeper)

    note(0)
    put(x, 0)
    note(0)
    end = rnd.choice(["\n", "\n", "\n", "\r\n", "\r"])
    return (end.join(rows) + rnd.choice([end, end, ""])).encode(), count


def broken(rnd, text):
    """`text` with a few mistakes in it"""
    for _ in range(rnd.randint(1, 3)):
        at = rnd.randint(0, len(text))
        text = text[:at] + rnd.choice([b"", b" ", b"  ", b"\n", b":", b": ", b"- ", b"> ", b"[", b"]", b"{", b"}", b",", b"#", b"\t", b"\xc2\xa0", b"\xff"]) \
            + text[at + rnd.choice([0, 0, 1, 2]):]
    return text


def notes(text):
    return collections.Counter(re.findall(r"c\d+\.", text.decode()))


def is_within(some, all):
    rest = iter(all)
    return all is some or [x for x in some if x not in rest] == []


def edit(rnd, x, spans):
    """An expression, what it makes of `x`, the path that changes and whether it has to be there."""
    paths = [p for p in spans if p and "*" not in p]
    if not paths:
        return ".", x, None
    path = rnd.choice(paths)
    ref = "." + "".join(f"[{json.dumps(k, ensure_ascii=False)}]" for k in path)
    out = json.loads(json.dumps(x))
    inner = out
    for k in path[:-1]:
        inner = inner[k]
    new = rnd.choice(["new", "", "n\nm", {"n": "1"}, ["1", ""], {}])
    old = inner[path[-1]]
    kind = rnd.random()
    if kind < .3:
        del inner[path[-1]]
        return f"del({ref})", out, path
    if kind < .5 and isinstance(old, list):
        old.append(new)
        return f"{ref} += [{json.dumps(new)}]", out, path
    if kind < .5 and isinstance(old, dict) and "zz" not in old:
        old["zz"] = new
        return f"{ref}.zz = {json.dumps(new)}", out, path
    inner[path[-1]] = new
    return f"{ref} = {json.dumps(new)}", out, path


def check(uq, job):
    seed, x, text, count = job
    rnd = random.Random(seed)
    try:
        want, spans = read(text)
    except Wrong:
        want, spans = Wrong, {}
    code, out, err = run(uq, ["-p", "nt", "-o", "json", "."], text)
    if code != (1 if want is Wrong else 0) or not code and json.loads(out) != want:
        return f"read as {out!r} {err!r}, not as {want!r}"
    if want is Wrong:
        return ""
    if x is not None and x != want:
        return f"the test wrote {want!r}, not {x!r}"
    # what uq prints
    first = run(uq, ["-p", "nt", "-o", "nt", "."], text)[1]
    if (read(first)[0], notes(first)) != (want, notes(text)):
        return f"printed as\n{first.decode()}"
    if run(uq, ["-p", "nt", "-o", "nt", "."], first)[1] != first:
        return f"printed in another way the second time\n{first.decode()}\n--\n{run(uq, ['-p', 'nt', '-o', 'nt', '.'], first)[1].decode()}"
    yaml = run(uq, ["-p", "nt", "-o", "yaml", "."], text)[1]
    if notes(yaml) != notes(text) and (want is not None and not isinstance(want, str)):
        return f"other comments in YAML\n{yaml.decode()}"
    if json.loads(run(uq, ["-p", "yaml", "-o", "json", "."], yaml)[1] or "null") != want and not isinstance(want, str):
        return f"other data in YAML\n{yaml.decode()}"
    back = run(uq, ["-p", "json", "-o", "nt", "."], out)[1]
    if read(back)[0] != want:
        return f"{out.decode()} printed as\n{back.decode()}"
    # `-i`
    with tempfile.TemporaryDirectory() as cwd:
        name = os.path.join(cwd, "a.nt")
        for _ in range(2):
            expr, new, path = edit(rnd, want, spans)
            with open(name, "wb") as f:
                f.write(text)
            code, _, err = run(uq, ["-i", expr, "a.nt"], cwd=cwd)
            with open(name, "rb") as f:
                got = f.read()
            if code or read(got)[0] != new:
                return f"{expr}: {err!r}\n{got.decode()}"
            if not path and got != text:
                return f"changed by nothing\n{got.decode()}"
            # with `\r` alone all of the file is one line
            if not path or re.search(rb"\r(?!\n)", text):
                continue
            rows, first, last = re.split("\r\n|\r|\n", text.decode("utf-8-sig")), *spans[path]
            stay = [r for i, r in enumerate(rows) if not first <= i <= last and r.strip(" ") and not r.strip(" ").startswith("#")]
            # `[a]` in one line around it changes with it
            if re.search(r"^ *[\[{]", "\n".join(rows[first:last + 1]), re.M) and rows[first].strip(" ")[:1] in ("[", "{"):
                continue
            if not is_within(stay, re.split("\r\n|\r|\n", got.decode("utf-8-sig"))):
                lost[0] += 1
                if os.environ.get("SHOW"):
                    print(f"whole: {expr}\n{text.decode()}\n--\n{got.decode()}\n==")
            tried[0] += 1
            while first and re.match(" *(#|$)", rows[first - 1]):
                first -= 1
            while last + 1 < len(rows) and re.match(" *(#|$)", rows[last + 1]):
                last += 1
            gone = notes("\n".join(rows[first:last + 1]).encode())
            if notes(text) - notes(got) - gone:
                return f"{expr}: lost {notes(text) - notes(got) - gone}\n{got.decode()}"
    return ""


lost, tried = [0], [0]


def official(uq):
    path = os.path.join(CACHE, "nestedtext-tests.json")
    if not os.path.exists(path):
        found = get(TESTS)
        if hashlib.sha256(found).hexdigest() != SHA256:
            sys.exit(f"{TESTS}: wrong checksum")
        os.makedirs(CACHE, exist_ok=True)
        with open(path, "wb") as f:
            f.write(found)
    with open(path, "rb") as f:
        tests = json.load(f)["load_tests"]
    wrong = 0
    for name, test in tests.items():
        code, out, err = run(uq, ["-p", "nt", "-o", "json", "."], base64.b64decode(test["load_in"]))
        mistake = test.get("load_err")
        # they count from 0, for text that is no UTF-8 they have no line
        line = f"in line {mistake['lineno'] + 1}\n" if mistake and "start byte" not in mistake["message"] else ""
        if code != 1 or line not in err.decode() if mistake else code or json.loads(out) != test["load_out"]:
            wrong += 1
            print(f"{name}: {out!r} {err!r}, not {mistake or test['load_out']}")
    print(f"official tests: {len(tests)}, {wrong} wrong")
    return wrong


def examples(uq):
    wrong = 0
    with tempfile.TemporaryDirectory() as cwd:
        name = os.path.join(cwd, "a.nt")
        for text in (b"\n", b"\r\n", b" \r\n\r\n"):
            with open(name, "wb") as f:
                f.write(text)
            run(uq, ["-i", ".", "a.nt"], cwd=cwd)
            with open(name, "rb") as f:
                got = f.read()
            if got != text:
                wrong += 1
                print(f"{text} is {got} after -i")
        for end in ("\n", "\r\n"):
            for expr, gone, new in EDITS:
                with open(name, "wb") as f:
                    f.write(FILE.replace("\n", end).encode())
                run(uq, ["-i", expr, "a.nt"], cwd=cwd)
                with open(name, "rb") as f:
                    got = f.read().decode()
                old, now = (collections.Counter(x for x in s.split(end) if x) for s in (FILE.replace("\n", end), got))
                if (sorted((old - now).elements()), sorted((now - old).elements())) != (sorted(filter(None, gone.split("\n"))), sorted(filter(None, new.split("\n")))):
                    wrong += 1
                    print(f"{expr}\n{got}")
    for yaml, want in PRINTED:
        code, got, _ = run(uq, ["-p", "yaml", "-o", "nt", "."], yaml.encode())
        if (code, got.decode()) != ((1, "") if want is None else (0, want)):
            wrong += 1
            print(f"{yaml!r}\n  want {want!r}\n  got  {got.decode()!r}")
    return wrong


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    uq, seconds, seed = os.path.abspath(sys.argv[1]), float((sys.argv[2:] or ["20"])[0]), int((sys.argv[3:] or ["1"])[0])
    failed = official(uq) + examples(uq)
    rnd, count, end = random.Random(seed), 0, time.time() + seconds
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        while time.time() < end and failed < 5:
            jobs = []
            for _ in range(200):
                x = data(rnd)
                text, n = write(rnd, x, rnd.choice([0, .1, .3]))
                jobs.append((rnd.random(), None, broken(rnd, text), n) if rnd.random() < .3 else (rnd.random(), x, text, n))
            for job, why in zip(jobs, pool.map(lambda job: check(uq, job), jobs)):
                count += 1
                if why:
                    failed += 1
                    if failed <= 5:
                        print(f"{job[2]!r}\n{job[2].decode(errors='replace')}\n-- {why}\n")
    print(f"seed {seed}: {count} files, {tried[0]} edits, {lost[0]} of them changed other lines too, {failed} wrong")
    # a few comments in odd places are in the way
    sys.exit(1 if failed or lost[0] > 10 + tried[0] / 50 else 0)


if __name__ == "__main__":
    main()
