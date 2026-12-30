#!/usr/bin/env python3
"""Check the comments of YAML files in other formats: notes_yaml.py BINARY [SECONDS] [SEED] [FORMAT...]

First edits after which the comments or a tag would make the output unreadable at their usual place.
Random files with comments above, behind and below keys and items. Each comment has to be there once in what uq makes of them, those
above and behind a key next to it. The data has to be the same as without comments."""
import collections, json, os, random, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from keep import run

# the sign of a comment, and whether uq can read it back as the same data
FORMATS = {"yaml": ("#", True), "kyaml": ("#", False), "toml": ("#", True), "jsonc": ("//", True), "lua": ("--", True), "hcl": ("#", False), "nt": ("#", False),
           "props": ("#", False), "xml": ("", False)}

FLOW = "a:\n  l: # one\n    - 1\n  k: 2 # two\nb: {c: 0, d: 1}\n"
BLOCK = "a:\n  l: # one\n    - 1\n  k: 2 # two\n"
INSIDE = "{c: {\n    # one\n    l: [1], k: 2, # two\n}, d: 1}\n"
# flags, expression, file, output
EXAMPLES = [
    ([], ".b.c = .a", FLOW, BLOCK + "b:\n  c:\n    l: # one\n      - 1\n    k: 2 # two\n  d: 1\n"),
    ([], ".b.c = .a | .b", FLOW, INSIDE),
    ([], ".b.c = .a | (.b, .a, .b)", FLOW, INSIDE + "l: # one\n  - 1\nk: 2 # two\n" + INSIDE),
    ([], ".b.c = .a | .b", FLOW + "---\n" + FLOW, INSIDE + "---\n" + INSIDE),
    (["-N"], ".b.c = .a | .b", FLOW + "---\n" + FLOW, INSIDE + INSIDE),
    (["-I4"], ".b.c = .a | .b", FLOW, "{c: {\n        # one\n        l: [1], k: 2, # two\n}, d: 1}\n"),
    (["-c"], ".b.c = .a | del(.a)", FLOW, "b:\n  c:\n    l: # one\n    - 1\n    k: 2 # two\n  d: 1\n"),
    (["-P"], ".b.c = .a | .b", FLOW, "c:\n  l: # one\n    - 1\n  k: 2 # two\nd: 1\n"),
    ([], ".b.c = .a | .b | to_yaml", FLOW, INSIDE + "\n"),
    ([], ".b.c = .a | .b | @yaml", FLOW, INSIDE + "\n"),
    # a line further left than the block around it
    ([], ".", "a:\n  b:\n    c: {d: [1] # one\n      , e: 2}\n", "a:\n  b:\n    c: {\n      # one\n      d: [1], e: 2}\n"),
    ([], ".", "a:\n  b: {d: [1] # one\n    , e: 2}\n", "a:\n  b: {d: [1] # one\n, e: 2}\n"),
    # only a block can be below a comment
    ([], '.a tag = "!t"', "a: # one\n  b: 1\n", "# one\na: !t\n  b: 1\n"),
    ([], '.a anchor = "x"', "a: # one\n  b: 1\n", "# one\na: &x\n  b: 1\n"),
    ([], ".a = {}", "a: # one\n  b: 1\n", "a: {} # one\n"),
    ([], '.a[1] line_comment = "one"', "a:\n  - b: 1\n  - c: 1\n  - [2]\n", "a:\n  - b: 1\n  # one\n  - c: 1\n  - [2]\n"),
    ([], '.a[0] foot_comment = "one"', "a:\n  - b: 1\n  - [2]\n", "a:\n  - b: 1\n  # one\n\n  - [2]\n"),
    # it would be null
    ([], ".a.b = .a", "a: {c: 1}\n", "a: {c: 1, b: {c: 1, b: {c: 1}}}\n"),
]


def examples(uq):
    failed = 0
    for flags, expr, text, want in EXAMPLES:
        code, out, err = run(uq, [*flags, expr, "-"], text.encode())
        colored = run(uq, [*flags, "-C", expr, "-"], text.encode())[1].decode()
        # colors can bring empty lines
        if code or out.decode() != want or re.sub(r"\x1b\[\d*m", "", colored).split() != want.split():
            failed += 1
            print(f"{' '.join(flags)} {expr} on {text!r}\n  want {want!r}\n  got  {out.decode()!r} {err.decode()}")
    print(f"{len(EXAMPLES) - failed} of {len(EXAMPLES)} examples are right")
    return failed


class File:
    def __init__(self, rnd, often):
        self.rnd, self.often, self.n, self.notes = rnd, often, 0, 0

    def new(self, kind):
        self.n += 1
        return f"{kind}{self.n}"

    def note(self, about):
        self.notes += 1
        return f"# {about}_{self.notes}."

    def some(self, about, indent):
        out = ""
        while self.rnd.random() < self.often:
            out += indent + self.note(about) + "\n"
        return out

    def behind(self, about):
        return " " + self.note(about) if self.rnd.random() < self.often else ""

    def parts(self, depth, indent):
        """The lines of a map or a list."""
        n, map_ = self.rnd.randint(1, 3), depth == 0 or self.rnd.random() < .6
        out = ""
        for i in range(n):
            name = self.new("k" if map_ else "i")
            out += self.some(f"above_{name}", indent) + indent + (f"{name}:" if map_ else "-")
            if depth < 3 and self.rnd.random() < .45 and map_:
                out += self.behind(f"behind_{name}") + "\n" + self.parts(depth + 1, indent + "  ")
            else:
                value = f'"{name}"' if not map_ else self.rnd.choice(["1", "2.5", "true", "text", "[1, 2]", "{x: 1}"])
                out += f" {value}{self.behind(f'behind_{name}')}\n"
            # below something, with an empty line it is not for the next one
            if self.rnd.random() < self.often:
                out += self.some("some", indent) + "\n"
        return out

    def text(self):
        out = f"{self.note('some')}\n\n" if self.rnd.random() < .5 else ""
        return out + self.parts(0, "") + (self.note("some") + "\n" if self.rnd.random() < .3 else "")


def misplaced(name, out):
    """Comments that are not next to what they are for."""
    sign, lines = FORMATS[name][0], out.split("\n")
    for i, line in enumerate(lines):
        for where, key in re.findall(r"(above|behind)_(\w+?)_\d+\.", line):
            # in formats without comments behind values they are above
            j = i
            while j < len(lines) - 1 and (lines[j].strip().startswith(sign) or not lines[j].strip()):
                j += 1
            closed = where == "behind" and lines[i].strip()[0] in "]}"
            if not closed and not re.search(rf"\b{key}\b", lines[j].split(sign + " ")[0]):
                yield f"{where} {key}: {line.strip()}"


def check(uq, job, names):
    text, plain, count = job
    data = run(uq, ["-o", "json", "."], plain.encode())
    for name in names:
        code, out, err = run(uq, ["-p", "yaml", "-o", name, "."], text.encode())
        out = out.decode()
        got = collections.Counter(re.findall(r"_(\d+)\.", out))
        want = collections.Counter(str(i) for i in range(1, count + 1))
        why = None
        if code or got != want:
            why = f"lost {dict(want - got)}, more {dict(got - want)} {err!r}"
        elif name in ("toml", "jsonc", "lua", "nt", "yaml") and (bad := list(misplaced(name, out))):
            why = f"not where they were: {bad}"
        elif FORMATS[name][1] and json.loads(run(uq, ["-p", name, "-o", "json", "."], out.encode())[1] or "0") != json.loads(data[1]):
            why = "other data"
        if why:
            return name, f"{text}\n-- {name}: {why}\n{out}"


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    uq, seconds, seed = os.path.abspath(sys.argv[1]), float((sys.argv[2:] or ["20"])[0]), int((sys.argv[3:] or ["1"])[0])
    names = sys.argv[4:] or list(FORMATS)
    wrong = examples(uq)
    rnd, count, failed, end = random.Random(seed), 0, collections.Counter(), time.time() + seconds
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        while time.time() < end and sum(failed.values()) < 200:
            jobs = []
            for _ in range(100):
                f = File(rnd, rnd.choice([.1, .3]))
                text = f.text()
                jobs.append((text, re.sub(r"[ \t]*# (above|behind|some)\w*\.", "", text), f.notes))
            for found in pool.map(lambda job: check(uq, job, names), jobs):
                count += 1
                if found:
                    failed[found[0]] += 1
                    if failed[found[0]] == 1:
                        print(found[1])
    print(f"seed {seed}: {count} files, {sum(failed.values())} wrong", dict(failed) or "")
    sys.exit(1 if failed or wrong else 0)


if __name__ == "__main__":
    main()
