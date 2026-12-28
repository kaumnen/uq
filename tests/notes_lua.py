#!/usr/bin/env python3
"""Check the comments of Lua files: notes_lua.py BINARY [SECONDS] [SEED]

Random files with a comment between any two words or signs. Each comment has to be there once in the Lua and the YAML that uq
makes of them, the data has to be the same as without comments, and uq has to leave its own output as it is."""
import collections, os, random, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from keep import run

# file, result
FILES = [
    ("-- top\nreturn { -- open\n  a = 1, -- one\n  -- b\n  b = {\n    2 -- two\n    -- end\n  }, -- close\n}\n-- last\n",
     "-- top\n-- open\nreturn {\n\t[\"a\"] = 1; -- one\n\t-- b\n\t[\"b\"] = {\n\t\t2, -- two\n\t\t-- end\n\t}; -- close\n};\n-- last\n"),
    ("a = --[[ x\n  y ]] 1; --[==[ z ]==]\n---@type T\n\nb = {--[[]]}", "return {\n\t-- x\n\t-- y\n\t[\"a\"] = 1; -- z\n\t---@type T\n\t[\"b\"] = {\n\t\t--\n\t};\n};\n"),
    ("return {1, --[[two]] 2, 3 --[[three]], --[=[ [[four]] ]=] }", "return {\n\t1,\n\t-- two\n\t2,\n\t3, -- three # [[four]]\n};\n"),
    ("return 1 -- one", "return 1;\n"),
]


def make(rnd):
    """The words of a file, and how it is written."""
    def value(depth):
        if depth < 3 and rnd.random() < .5:
            return table(depth + 1)
        return [rnd.choice(["1", "2.5", '"x"', "'--no'", "[[a\n--b]]", "true", "-3", '"[["'])]

    def table(depth):
        out, kind = ["{"], rnd.choice("list map mixed".split())
        n = rnd.randint(0, 3)
        for i in range(n):
            if kind == "map" or kind == "mixed" and rnd.random() < .5:
                out += rnd.choice([[f"k{i}"], ["[", f'"k {i}"', "]"]]) + ["="]
            out += value(depth)
            if i < n - 1 or rnd.random() < .5:
                out.append(rnd.choice(",;"))
        return out + ["}"]

    if rnd.random() < .6:
        return ["return", *table(0)] + rnd.choice([[], [";"]])
    return [x for i in range(rnd.randint(1, 3)) for x in (f"g{i}", "=", *value(0), *rnd.choice([[], [";"]]))]


def write(rnd, words, often):
    out, count = [], 0
    for word in [*words, ""]:
        gap = rnd.choice([" ", " ", "\n", "\n  "])
        while rnd.random() < often:
            count += 1
            gap += rnd.choice([f"-- c{count}.\n", f"--c{count}.\n", f"--- c{count}.\n\n", f"--[[ c{count}. ]]", f"--[=[\n    c{count}.\n  ]=] ", f"--[[c{count}.]]\n"])
            gap += rnd.choice(["", " ", "\n"])
        # `a --` and `1 -` need no space, `return a` does
        out += [gap, word]
    return "".join(out).lstrip(" "), count


def check(uq, job):
    plain, text, count = job
    wrong = []
    data = run(uq, ["-p", "lua", "-o", "json", "."], plain.encode())
    if data[0]:
        return f"can't read {plain!r}: {data[2]!r}"
    lua = run(uq, ["-p", "lua", "-o", "lua", "."], text.encode())
    yaml = run(uq, ["-p", "lua", "-o", "yaml", "."], text.encode())
    want = collections.Counter(f"c{i}." for i in range(1, count + 1))
    for name, (code, out, err) in (("lua", lua), ("yaml", yaml)):
        got = collections.Counter(re.findall(r"c\d+\.", out.decode()))
        if code or got != want:
            wrong.append(f"{name}: lost {dict(want - got)}, more {dict(got - want)} {err!r}\n{out.decode()}")
        elif run(uq, ["-p", name, "-o", "json", "."], out)[1] != data[1]:
            wrong.append(f"{name}: other data\n{out.decode()}")
        elif name == "lua" and run(uq, ["-p", "lua", "-o", "lua", "."], out)[1] != out:
            wrong.append(f"not the same again\n{out.decode()}\n--\n{run(uq, ['-p', 'lua', '-o', 'lua', '.'], out)[1].decode()}")
        elif name == "lua" and [x.strip() for x in run(uq, ["-p", "lua", "-o", "lua", '... comments=""'], out)[1].split(b"\n")] != [
                x.strip() for x in run(uq, ["-p", "lua", "-o", "lua", "."], plain.encode())[1].split(b"\n")]:
            wrong.append(f"other lines without comments\n{out.decode()}")
    return "\n".join(wrong) and f"{text}\n-- {wrong[0]}"


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    uq, seconds, seed = os.path.abspath(sys.argv[1]), float((sys.argv[2:] or ["20"])[0]), int((sys.argv[3:] or ["1"])[0])
    failed = 0
    for text, want in FILES:
        got = run(uq, ["-p", "lua", "-o", "lua", "."], text.encode())[1].decode()
        if got != want:
            failed += 1
            print(f"{text!r}\n  want {want!r}\n  got  {got!r}")
    rnd, count, end = random.Random(seed), 0, time.time() + seconds
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        while time.time() < end and failed < 5:
            jobs = []
            for _ in range(200):
                words = make(rnd)
                jobs.append((write(rnd, words, 0)[0], *write(rnd, words, rnd.choice([.1, .3]))))
            for why in pool.map(lambda job: check(uq, job), jobs):
                count += 1
                if why:
                    failed += 1
                    if failed <= 5:
                        print(why)
    print(f"seed {seed}: {count} files, {failed} wrong")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
