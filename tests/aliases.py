#!/usr/bin/env python3
"""Check aliases after -i: aliases.py BINARY [SECONDS] [SEED]

Random YAML with anchors, aliases and `<<`, and edits that remove anchors, give them other names or move them below their aliases.
The file has to be readable afterwards, with the data that the expression made. When what uq prints can be read, -i has to write
the same data, and it leaves files alone where nothing changes. Only an alias without its anchor makes a print unreadable."""
import json, os, random, re, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor

from keep import run

SPEC = "--yaml-fix-merge-anchor-to-spec"
EDITS = ["del(P)", "del(P)", "del(P, P)", "sort_keys(.)", "sort_keys(..)", 'P anchor = "new"', 'P anchor = ""', "P |= sort_keys(.)", "P", "{\"q\": P}",
         "to_entries | reverse | from_entries", "P = P", ".aa = P | .aa.a = 7", ".zz = P | .zz.a = 7 | sort_keys(.)", "del(P) | .zz = P", ".aa = P | sort_keys(.)", "P = 5", ".zz = 1", "with_entries(select(.key != \"b\"))",
         "del(.. | select(anchor == \"x0\"))", "(.. | select(tag == \"!!int\")) = 7", "del(P[0])", ".zz = [P, P]", "P = [P]", "P = [1] + P", "P |= {\"n\": .}", "P |= [.]", "pick([\"b\", \"a\"])", "omit([\"a\"])"]
# the edit put something else in the place of a merged map, or a map inside of itself
NO_MAP = [b"can only use merge anchors", b"is no map any more", b"tagged as null", b"nodes this deep", b"merges itself"]
# puts a part of the file somewhere else
TAKES = re.compile(r"= .*\.")
NO_ANCHOR = [b"unknown anchor", b"contains itself", b"inside of its own anchor", *NO_MAP]


class File:
    def __init__(self, rnd):
        self.rnd, self.maps, self.others, self.count = rnd, [], [], 0
        self.notes = rnd.choice([.1, .1, .4])

    def anchor(self, kind):
        """The name counts from the next line on, so no alias is inside of its own anchor."""
        if self.rnd.random() > .45:
            return "", lambda: None
        self.count += 1
        # sometimes one that is there already
        name = f"x{self.rnd.randrange(self.count)}" if self.rnd.random() < .1 else f"x{self.count}"
        for names in (self.maps, self.others):
            while name in names:
                names.remove(name)
        return f" &{name}", lambda: (self.maps if kind == "map" else self.others).append(name)

    def flow(self, depth):
        kind = self.rnd.random()
        if self.maps + self.others and kind < .4:
            return "*" + self.rnd.choice(self.maps + self.others) + " "
        if depth > 1 or kind < .7:
            return str(self.rnd.randint(0, 9))
        if kind < .85:
            return "[" + self.comma().join(self.flow(depth + 1) for _ in range(self.rnd.randint(0, 3))) + "]"
        return "{" + self.comma().join(f"{k}: {self.flow(depth + 1)}" for k in self.keys(0)) + "}"

    def comma(self):
        return ",  # note\n" + " " * 30 if self.rnd.random() < self.notes / 2 else ", "

    def keys(self, least):
        keys = self.rnd.sample("abcdef", self.rnd.randint(least, 4))
        return sorted(keys) if self.rnd.random() < .5 else keys

    def value(self, indent, depth):
        """What comes behind a `:` or `-`."""
        kind, step = self.rnd.random(), self.rnd.choice(["  ", "    "])
        if self.maps + self.others and kind < .3:
            return " *" + self.rnd.choice(self.maps + self.others) + self.note() + "\n"
        if depth > 2 or kind < .5:
            name, done = self.anchor("other")
            done()
            return f"{name} {self.rnd.choice(['1', 'text', chr(34) + 'q' + chr(34), 'null', 'true'])}{self.note()}\n"
        if kind < .6:
            name, done = self.anchor("other")
            text = self.flow(0)
            if text.startswith("*"):
                return f" {text}\n"
            done()
            return f"{name} {text}{self.note()}\n"
        if kind < .7:
            name, done = self.anchor("other")
            out = f"{name}{self.note()}\n" + "".join(f"{indent}{step}-{self.value(indent + step, depth + 1)}" for _ in range(self.rnd.randint(1, 3)))
        else:
            name, done = self.anchor("map")
            out = f"{name}{self.note()}\n" + self.map(indent + step, depth + 1)
        done()
        return out

    def note(self):
        return "  # note" if self.rnd.random() < self.notes else ""

    def map(self, indent, depth):
        out, at = [], self.rnd.randint(0, 2)
        for i, key in enumerate(self.keys(1)):
            if i == at and self.maps and self.rnd.random() < .7:
                some = self.rnd.sample(self.maps, min(len(self.maps), self.rnd.randint(1, 2)))
                out.append(f"{indent}<<: " + (f"*{some[0]}" if len(some) == 1 else "[" + ", ".join("*" + x for x in some) + "]") + "\n")
            above = f"{indent}# above\n" if self.rnd.random() < self.notes / 2 else ""
            out.append(f"{above}{indent}{key}:{self.value(indent, depth)}")
        return "".join(out)

    def text(self):
        out = self.map("", 0)
        if self.rnd.random() < .15:
            self.maps, self.others = [], []
            out += "---\n" + self.map("", 0)
        return out


def path(rnd):
    return "." + ".".join(rnd.choice("abcdef") for _ in range(rnd.choice([1, 1, 2])))


def docs(result):
    code, out, _ = result
    return None if code else out


def check(uq, job):
    expr, text = job
    old = docs(run(uq, [SPEC, "-o", "json", "-I0", "explode(.)", "-"], text))
    try:
        want = docs(run(uq, [SPEC, "-o", "json", "-I0", f"({expr}) | explode(.) | explode(.)", "-"], text, timeout=5))
    except subprocess.TimeoutExpired:
        # `.a = .b` with aliases of `a` in `b`: it is inside of itself, that has no end
        if not TAKES.search(expr):
            raise
        want = None
    with tempfile.TemporaryDirectory() as cwd:
        name = os.path.join(cwd, "a.yaml")
        with open(name, "wb") as f:
            f.write(text)
        code, _, err = run(uq, [SPEC, "-i", expr, "a.yaml"], cwd=cwd)
        with open(name, "rb") as f:
            new = f.read()
    if old is None:
        return "not read", ""
    if code:
        if code not in (1, 3) or new != text:
            return "wrong", f"exit {code} {err!r} {new!r}"
        printed = run(uq, [SPEC, expr, "-"], text)
        if " = " in expr and any(x in err for x in NO_MAP):
            return "no map to merge", ""
        # `.a = .b` where `b` is an alias of `a`, or inside of it: nothing has the value any more. Or `b` has one, `a` would be in itself
        if TAKES.search(expr) and (b"without an anchor" in err or b"inside of its own anchor" in err):
            return "refused", ""
        return ("both fail", "") if printed[0] else ("wrong", f"refused: {err!r}")
    got = run(uq, [SPEC, "-o", "json", "-I0", ".", "-"] if want is None else [SPEC, "-o", "json", "-I0", "explode(.)", "-"], new)
    if got[0]:
        return "wrong", f"can't be read: {got[2]!r}\n{new.decode()}"
    if want is None:
        return "no data", ""
    printed = run(uq, [SPEC, expr, "-"], text)[1]
    plain = docs(run(uq, [SPEC, "-o", "json", "-I0", "explode(.)", "-"], printed))
    for one in run(uq, [SPEC, "-0", expr, "-"], text)[1].split(b"\0") if plain is None else []:
        code, _, err = run(uq, [SPEC, "-o", "json", "."], one)
        if code and not any(x in err for x in NO_ANCHOR):
            return "wrong", f"print can't be read: {err!r}\n{one.decode()}"
    # an alias above its anchor is only resolved one step deep in memory, so twice, and also the other way round
    if got[1] == want or got[1] == docs(run(uq, [SPEC, "-o", "json", "-I0", f"explode(.) | ({expr})", "-"], text)):
        return "mended" if plain is None else "same", ""
    # an anchor that got another value counts for all below it
    if plain is not None and got[1] == plain:
        return "same", ""
    return "wrong", f"{new.decode()}\n  has {got[1]!r}\n  not {want!r}\n  printed {plain!r}"


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    uq, seconds, seed = os.path.abspath(sys.argv[1]), float((sys.argv[2:] or ["30"])[0]), int((sys.argv[3:] or ["1"])[0])
    rnd, count, wrong, end = random.Random(seed), {}, [], time.time() + seconds
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        while time.time() < end and len(wrong) < 5:
            jobs = []
            for _ in range(200):
                expr = rnd.choice(EDITS)
                while "P" in expr:
                    expr = expr.replace("P", path(rnd), 1)
                jobs.append((expr, File(rnd).text().encode()))
            for job, (kind, why) in zip(jobs, pool.map(lambda job: check(uq, job), jobs)):
                count[kind] = count.get(kind, 0) + 1
                if why:
                    wrong.append((job, why))
    for (expr, text), why in sorted(wrong, key=lambda x: len(x[0][1]))[:5]:
        print(f"-- {expr} on\n{text.decode()}\n  {why}\n")
    print(f"seed {seed}: " + ", ".join(f"{n} {kind}" for kind, n in sorted(count.items(), key=lambda x: -x[1])))
    sys.exit(1 if wrong else 0)


if __name__ == "__main__":
    main()
