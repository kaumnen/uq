#!/usr/bin/env python3
"""Check the comments of TOML files: notes_toml.py BINARY [SECONDS] [SEED]

Random files with comments wherever TOML allows them, also in inline tables. Each comment has to be there once in the TOML, YAML,
JSONC, Lua, HCL and NestedText that uq makes of them, above or behind the key or item it was for (blocks in HCL have less room for them). The data has to be the same as without
comments, and uq has to leave its own output as it is."""
import collections, json, os, random, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from keep import run

SCALARS = ["1", "2.5", "true", "0b11", "07:32", "2020-01-01", "2020-01-01T07:32:00Z", "'a #b'"]


class File:
    def __init__(self, rnd, often):
        self.rnd, self.often, self.n, self.notes = rnd, often, 0, 0

    def new(self, kind):
        self.n += 1
        return f"{kind}{self.n}"

    def note(self, about):
        self.notes += 1
        return f"# {about}_{self.notes}."

    def above(self, key, indent=""):
        out = ""
        while self.rnd.random() < self.often:
            out += self.rnd.choice(["", "", "\n"]) + indent + self.note(f"above_{key}") + "\n" + self.rnd.choice(["", "", "\n"])
        return out

    def behind(self, about):
        return self.rnd.choice(["", " ", "  "]) + self.note(about) if self.rnd.random() < self.often else ""

    def pair(self, depth, indent=""):
        """The key it ends with, and the text."""
        key = self.new("k")
        path = self.new("k") + "." + key if self.rnd.random() < .15 else key
        return key, f"{path} = {self.value(depth, indent, key)}"

    def value(self, depth, indent, key=None):
        kind = self.rnd.random()
        if depth > 2 or kind < .5:
            return self.rnd.choice(SCALARS) if key else f'"{self.new("i")}"'
        opened = f"behind_{key}" if key else "some"
        table, long, inner = kind < .75, self.rnd.random() < .6, indent + "  "
        ends = "{}" if table else "[]"
        parts = []
        for _ in range(self.rnd.randint(0, 3)):
            if table:
                name, text = self.pair(depth + 1, inner if long else indent)
            else:
                text = self.value(depth + 1, inner if long else indent)
                name = text.strip('"') if text.startswith('"') else None
            parts.append((name, text))
        if not long:
            return ends[0] + ", ".join(text for _, text in parts) + ends[1]
        out = ends[0] + (self.behind(opened) if parts else "") + "\n"
        for i, (name, text) in enumerate(parts):
            comma = "," if i < len(parts) - 1 or self.rnd.random() < .7 else ""
            out += self.above(name, inner) if name else ""
            out += inner + text + comma + self.behind(f"behind_{name}" if name else "some") + "\n"
        while parts and self.rnd.random() < self.often:
            out += inner + self.note("some") + "\n"
        return out + indent + ends[1]

    def pairs(self, n):
        out = ""
        for _ in range(n):
            key, text = self.pair(0)
            out += self.above(key) + text + self.behind(f"behind_{key}") + "\n"
        return out

    def text(self):
        # the comments at the top are for the file
        out = f"{self.note('some')}\n\n" if self.rnd.random() < .5 else ""
        out += f"first = 1\n{self.pairs(self.rnd.randint(0, 3))}"
        for _ in range(self.rnd.randint(0, 3)):
            key = self.new("t")
            if self.rnd.random() < .7:
                out += self.above(key) + f"[{key}]" + self.behind(f"behind_{key}") + "\n" + self.pairs(self.rnd.randint(1, 3))
            else:
                for _ in range(self.rnd.randint(1, 2)):
                    out += f"[[{key}]]" + self.behind("some") + "\n" + self.pairs(self.rnd.randint(1, 2))
        return out + (self.note("some") + "\n" if self.rnd.random() < .3 else "")


SIGN = {"toml": "#", "yaml": "#", "hcl": "#", "jsonc": "//", "lua": "--", "nt": "#"}


def misplaced(name, out):
    """Comments that are not next to what they are for."""
    sign, lines = SIGN[name], out.split("\n")
    for i, line in enumerate(lines):
        for where, key in re.findall(r"(above|behind)_(\w+?)_\d+\.", line):
            while (where == "above" or name == "nt") and i < len(lines) - 1 and lines[i].strip(" -\t" if name in ("yaml", "nt") else None).startswith(sign) or not lines[i].strip():
                i += 1
            closed = where == "behind" and name == "toml" and lines[i].strip()[0] in "]}"
            if not closed and not re.search(rf"\b{key}\b", lines[i].split(sign + " ")[0]):
                yield f"{where} {key}: {line.strip()}"


def same(name, a, b):
    """Lua has one kind of table."""
    a, b = (re.sub(rb"\{\s*\}", b"[]", x) if name == "lua" else x for x in (a, b))
    return json.loads(a) == json.loads(b)


def check(uq, job):
    text, plain, count = job
    def write(name, text, *more):
        return run(uq, ["-p", "toml", "-o", name, *more], text.encode())
    data = write("json", text, ".")
    if data[0] or data[1] != write("json", plain, ".")[1]:
        return f"{text}\n-- other data than without comments {data[2]!r}"
    for name in SIGN:
        code, out, err = write(name, text, ".")
        out = out.decode()
        got = collections.Counter(re.findall(r"_(\d+)\.", out))
        want = collections.Counter(str(i) for i in range(1, count + 1))
        why = None
        if code or got != want:
            why = f"lost {dict(want - got)}, more {dict(got - want)} {err!r}"
        elif name != "hcl" and (bad := list(misplaced(name, out))):
            why = f"not where they were: {bad}"
        elif name not in ("hcl", "nt") and not same(name, run(uq, ["-p", name, "-o", "json", "."], out.encode())[1], data[1]):
            why = "other data"
        elif name == "toml" and write("toml", out, ".")[1].decode() != out:
            why = "not the same again"
        elif name == "toml" and write("toml", out, '... comments=""')[1] != write("toml", plain, ".")[1]:
            why = "other lines without comments"
        if why:
            return f"{text}\n-- {name}: {why}\n{out}"


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    uq, seconds, seed = os.path.abspath(sys.argv[1]), float((sys.argv[2:] or ["20"])[0]), int((sys.argv[3:] or ["1"])[0])
    rnd, count, failed, end = random.Random(seed), 0, 0, time.time() + seconds
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        while time.time() < end and failed < 3:
            jobs = []
            for _ in range(200):
                f = File(rnd, rnd.choice([.1, .3]))
                text = f.text()
                jobs.append((text, re.sub(r"[ \t]*# (above|behind|some)\w*\.", "", text), f.notes))
            for why in pool.map(lambda job: check(uq, job), jobs):
                count += 1
                if why:
                    failed += 1
                    if failed <= 3:
                        print(why)
    print(f"seed {seed}: {count} files, {failed} wrong")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
