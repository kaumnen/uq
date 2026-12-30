#!/usr/bin/env python3
"""Check that -i changes only what has to change: keep.py BINARY [SECONDS] [SEED] [FILE...]

First the examples below, then random edits of mutated yaml. The real yq reads what `-i` wrote and what
`-i --reformat` wrote, both need to have the same data and the same comments."""
import collections, json, os, random, re, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
import fetch
from fuzz import mutate, seeds
from fuzz_query import DOCS

VALUES = """# Default values.
replicaCount:   1

image:
  repository: nginx
  tag: "1.0"   # set by ci
  # pullSecrets:
  #   - name: foo

service:
    type: ClusterIP
    port: 80

resources: {}
  # limits:
  #   cpu: 100m

env:
- name: A
  value: "x"

- name: B   # b
  value: 'y'

args: [ "a","b" ]
list: [
  one,  # 1
  two   # 2
]
text: |
    some
    text

last: ~
"""

# expression: lines that go, lines that come, in the order of the file
EXAMPLES = [
    (".", "", ""),
    (".replicaCount = 2", "replicaCount:   1", "replicaCount:   2"),
    ('.image.tag = "2.0"', '  tag: "1.0"   # set by ci', '  tag: "2.0"   # set by ci'),
    ('.image.tag = "1.0"', "", ""),
    (".image.pull = true", "", "  pull: true"),
    ("del(.image.repository)", "  repository: nginx", ""),
    ("del(.replicaCount)", "replicaCount:   1\n", ""),
    ("del(.last)", "\nlast: ~", ""),
    ('.resources.limits.cpu = "1"', "resources: {}", 'resources:\n  limits:\n    cpu: "1"'),
    ('.env[0].value = "z"', '  value: "x"', '  value: "z"'),
    ('.env += {"name": "C"}', "", "\n- name: C"),
    ("del(.env[1])", "\n- name: B   # b\n  value: 'y'", ""),
    ("del(.env[0].name)", '- name: A\n  value: "x"', '- value: "x"'),
    ('.args += "c"', 'args: [ "a","b" ]', 'args: [ "a","b","c" ]'),
    ("del(.args[0])", 'args: [ "a","b" ]', 'args: [ "b" ]'),
    ('.list += "three"', "  two   # 2", "  two,   # 2\n  three"),
    ("del(.list[1])", "  one,  # 1\n  two   # 2", "  one  # 1"),
    ("del(.list[0])", "  one,  # 1", ""),
    ('.text = "other\\ntext\\n"', "    some", "    other"),
    ('.image = "x"', 'image:\n  repository: nginx\n  tag: "1.0"   # set by ci\n  # pullSecrets:\n  #   - name: foo', "image: x"),
    (".image tag = \"!x\"", "image:", "image: !x"),
    (".image anchor = \"x\"", "image:", "image: &x"),
    ('.last = [1, {"a": 2}]', "last: ~", "last:\n- 1\n- a: 2"),
    (".new = 1", "", "new: 1"),
    ('.service.type line_comment = "hi"', "    type: ClusterIP", "    type: ClusterIP # hi"),
    ('.image.tag line_comment = ""', '  tag: "1.0"   # set by ci', '  tag: "1.0"'),
    ('(.service | key) head_comment = "hi"', "", "# hi"),
    ('(.service | key) = "svc"', "service:", "svc:"),
    ('... comments = ""', "# Default values.\n  tag: \"1.0\"   # set by ci\n  # pullSecrets:\n  #   - name: foo\n  # limits:\n"
     "  #   cpu: 100m\n- name: B   # b\n  one,  # 1\n  two   # 2", '  tag: "1.0"\n- name: B\n  one,\n  two'),
]

WORDS = ["1", "2.5", "true", "null", '"x"', '"a b"', '"12"', '"a: b"', '"# c"', '""', '"no"', '"x\\ny\\n"', '"x\\n\\n"', '" y"', "[]", "{}", "[1, 2]",
         '{"k": "v"}', '{"k": {"l": [1, {"m": null}]}}', '[["x"], [{"n": 1}]]']
# `K` is a key of the document, `V` a value. After the bar: twice is the same as once
EDITS = """
.K = V | yes
.K.new = V | yes
.K.K = V | yes
.K[0] = V | yes
.[0] = V | yes
.K += [V]
.K += V
.K = [V] + .K
.new = V | yes
del(.K) | yes
del(.K.K) | yes
del(.K[0])
del(.[0])
del(.K, .K) | yes
(.. | select(has("K"))).K = V | yes
(.. | select(has("K"))).new = V | yes
del(.. | select(has("K")) | .K)
(.. | select(tag == "!!seq")) += V
(.. | select(tag == "!!str")) = V
(.. | select(tag == "!!int")) += 1
(.. | select(tag == "!!str")) |= . + "z"
del(.. | select(tag == "!!int"))
del(.. | select(. == null))
del(.. | select(tag == "!!seq") | .[1])
del(.. | select(tag == "!!seq") | .[-1])
. * {"K": V} | yes
. * {"K": {"K": V, "new": V}} | yes
{"new": V} * .
.K = .K
.new = .K
.K |= sort
.K |= reverse
.K |= unique
.[] |= sort_keys(.)
sort_keys(..) | yes
with_entries(.key |= "x" + .)
with_entries(select(.key != "K")) | yes
to_entries
.K |= map(select(. != V))
.K |= map(V)
.. style = ""
.K style = "double" | yes
.K style = "flow" | yes
.. style = "single"
.K tag = "!t" | yes
.K anchor = "t" | yes
explode(.)
... comments = "" | yes
.K line_comment = "new"
.K head_comment = "new"
.K foot_comment = "new"
(.K | key) line_comment = "new"
(.K | key) head_comment = "new\\nlines"
(.K | key) = "renamed"
.K = "new" | .K line_comment = "why" | yes
select(has("K")) | yes
.
.K
""".strip().split("\n")


# file, expression, result
FILES = [
    ("a:   1\nb: |\n    x", ".c = 1", "a:   1\nb: |-\n    x\nc: 1"),
    ("a:\n    - b: >2 # c\n          x\n          y", '.a += {"b": 1}', "a:\n    - b: >2- # c\n          x\n          y\n    - b: 1"),
    ("a: |\n    x\n---\nb:   |\n    x", ".c = 1", "a: |\n    x\nc: 1\n---\nb:   |-\n    x\nc: 1"),
    ("# x\nkind: A\na:   1\n---\n# y\nkind: B\nb:   2\n---\nkind: C\nc:   3\n", 'select(.kind != "B")', "# x\nkind: A\na:   1\n---\nkind: C\nc:   3\n"),
    ("# x\nkind: A\na:   1\n---\n# y\nkind: B\nb:   2\n---\nkind: C\nc:   3\n", 'select(.kind != "A")', "# y\nkind: B\nb:   2\n---\nkind: C\nc:   3\n"),
    ("---\nkind: A\na:   1\n---\nkind: B\nb:   2\n", 'select(.kind != "B")', "---\nkind: A\na:   1\n"),
    ("a:   1\r\nb:   2\r\n", ".c = {\"d\": 3}", "a:   1\r\nb:   2\r\nc:\r\n  d: 3\r\n"),
    ("a:   1\nb:   2", ".c = 3", "a:   1\nb:   2\nc: 3"),
    ("a:   1\nb:   2", '.b = "x\ny\n"', "a:   1\nb:   |\n  x\n  y\n"),
    ("a:   1\nb:   |\n      x\n", '.b = "z\n"', "a:   1\nb:   |\n      z\n"),
    ("a:\n    - 1\n    # two\n    - 2\n", "del(.a[1])", "a:\n    - 1\n"),
    ("a:\n    - b: 1\n      c:   2\n", '.a[0].d = 3', "a:\n    - b: 1\n      c:   2\n      d: 3\n"),
    ("a:\n    - b: 1\n      c:   2\n", '.a += {"b": 4, "c": 5}', "a:\n    - b: 1\n      c:   2\n    - b: 4\n      c: 5\n"),
    ("b:   1\n\n# about a\na:   2\n", "sort_keys(.)", "# about a\na:   2\n\nb:   1\n"),
    ('{"a":1,"b":[1,2]}\n', ".b += 3", '{"a":1,"b":[1,2,3]}\n'),
    ('{\n   "a": 1,\n   "b": 2\n}\n', '.c = "x"', '{\n   "a": 1,\n   "b": 2,\n   "c": "x"\n}\n'),
    ('{\n   "a": 1,\n   "b": 2\n}\n', "del(.b)", '{\n   "a": 1\n}\n'),
    ("a:   &x {b:   1}\nc:   *x\n", ".a.b = 2", "a:   &x {b:   2}\nc:   *x\n"),
    ("a: # why\n    b:   1\n", ".a.b = 2", "a: # why\n    b:   2\n"),
    ("a: 1 # x\nb:   2 # y\n", '... comments=""', "a: 1\nb:   2\n"),
    ("a: 1 # x\nb:   2\n", "del(.a)", "b:   2\n"),
    ("# x\n\na:   1\nb:   2\n", '... comments=""', "\na:   1\nb:   2\n"),
    # comments further left stay, go-yaml counts them as part of the block above
    ("a:\n  k: 1\n  # in a\n# the end\n", ".a = 5", "a: 5\n# the end\n"),
    ("x:\n  a:\n    k:   1\n  # b: 2\n\ny:   1\n", '.x.a = {"z": 1}', "x:\n  a:\n    z: 1\n  # b: 2\n\ny:   1\n"),
    ("x:\n  a:\n    k:   1\n  # b: 2\n\ny:   1\n", ".x.a = 5", "x:\n  a: 5\n  # b: 2\n\ny:   1\n"),
    ("a:   1\nl:\n  - - x\n# the end", '.l = [["y"]]', "a:   1\nl:\n  - - y\n# the end"),
    ("a:   1\nl:\n  - - x\n  - - y\n# the end\n", "del(.l[1])", "a:   1\nl:\n  - - x\n# the end\n"),
    ("a:   1\nl:\n  - - x\n# the end\n", ".l += 2", "a:   1\nl:\n  - - x\n  - 2\n# the end\n"),
    # what merges a map keeps it when that is inside of a list now
    ("a: &a\n  x: 1 # one\nb:\n  <<: *a\n  y: 2\nc: *a\n", ".a = [.a]", "a: &a\n  - x: 1 # one\nb:\n  x: 1\n  y: 2\nc: *a\n"),
    ("a: &a 5\nb:\n  <<: *a\n", ".c = 1", "a: &a 5\nb:\n  <<: *a\nc: 1\n"),
    ("l:\n# one\n- &a\n  k: 1\n- 2\n", '.l[0] = {"k": 3}', "l:\n# one\n- &a\n  k: 3\n- 2\n"),
    ("m:\n  - - x\n  - - n: 1\n# xyz\n# the end", '.m = [["x"], [{"n": 1}]]', "m:\n  - - x\n  - - n: 1\n# xyz\n# the end"),
    ("x:\n  a:\n    k:   1\n  # b: 2\ny:   1\n", '.x.a = {"z": 1}', "x:\n  a:\n    z: 1\n  # b: 2\ny:   1\n"),
    ("x:\n  a:\n    k:   1\n\n  # b: 2\ny:   1\n", ".x.a = 7", "x:\n  a: 7\n\n  # b: 2\ny:   1\n"),
    ("x:\n  a:\n    k:   1\n    # in a\n# the end", '.x.a.k = {"z": 1}', "x:\n  a:\n    k:\n      z: 1\n    # in a\n# the end"),
    ("x:\n  l:\n    - m: 1\n    # in x\n# the end\n", '.x.l = [{"m": 1}]', "x:\n  l:\n    - m: 1\n    # in x\n# the end\n"),
    ("b:   1 # one\na:   1\nb:   2 # two\n", "sort_keys(.)", "a:   1\nb:   1 # one\nb:   2 # two\n"),
    ("a: 1\nb:\n ? c:\n    - 1\n    - 2", '.b = "x"', "a: 1\nb: x\n"),
    ("args:\n- a\n# - b\n\nx:   1\n", '.args = {"c": 1}', "args:\n  c: 1\n# - b\n\nx:   1\n"),
    # an alias that has no anchor above it now
    ("c: &x 0\nd: &x {k: 1}\ne:   *x\n", ".a = .c", "c: &x 0\nd: &x {k: 1}\ne:   *x\na: 0\n"),
    ("c: &x 0\ne:\n  a:   *x\nd: &x\n  k: 1\nb:   *x\n", ".aa = .e | sort_keys(.)", "aa:\n  a: &x 0\nb: &x\n  k: 1\nc: &x 0\nd: &x\n  k: 1\ne:\n  a:   &x 0\n"),
    ("c: &x 0\ne:\n  a:   *x\nd: &x\n  k: 1\na: [*x]\n", ".aa = .e | sort_keys(.)", "a: [&x {k: 1}]\naa:\n  a: &x 0\nc: *x\nd: &x\n  k: 1\ne:\n  a:   0\n"),
    ("a:\n  b: &x {k:   1}\nc:   *x\n", ".a.d = .a.b | .a.d.k = 2", "a:\n  b: &x {k:   1}\n  d: {k: 2}\nc:   *x\n"),
    ("s:\n  a:\n    b: &x {k:   1}\nc:   *x\n", ".s.d = .s.a | .s.d.b.k = 2", "s:\n  a:\n    b: &x {k:   1}\n  d:\n    b: {k: 2}\nc:   *x\n"),
    ("s:\n  b:\n    b: &x {k: 1}\nc: *x\n", ".s.a = .s.b | .s.a.b.k = 2 | sort_keys(..) | .s.a.z = .c", "c: &x {k: 1}\ns:\n  a:\n    b: &x {k: 2}\n    z: &x {k: 1}\n  b:\n    b: *x\n"),
    ("a: &x\n  b:   *x\nc: 1\n", ". * {\"c\": 2}", "a: &x\n  b:   *x\nc: 2\n"),
    ("a: &x\n  k:   1 # one\n  l: # two\n    - 2\nb:\n  - {c: *x,   d: 1}\n  -   {e:  1}\n", "del(.a)", "b:\n  - c: &x\n      k: 1 # one\n      l: # two\n        - 2\n    d: 1\n  -   {e:  1}\n"),
    ("a:\n  l: # two\n    m:   2\nb:   {c: 0}\n", ".b.c = .a", "a:\n  l: # two\n    m:   2\nb:\n  c:\n    l: # two\n      m: 2\n"),
    ("a:\n  l:\n    m:   2\nb:   {c: 0}\n", ".b.c = .a", "a:\n  l:\n    m:   2\nb:   {c: {l: {m: 2}}}\n"),
    ("a: &x 1\ne: &y # note\n  b:   *x\n  f: &z\n    - 1\n", ".e.c = .e", "a: &x 1\ne: &y\n  b: *x # note\n  f: &z\n    - 1\n  c:\n    b: *x # note\n    f: &z\n      - 1\n    c:\n      b: *x # note\n      f: &z\n        - 1\n"),
    ("b:\n  c:   1\n  f: &x {g:   1}\ne: *x\n", ".b.f.f = .b", "b:\n  c:   1\n  f: &x {g:   1, f: {c: 1, f: {g: 1, f: {c: 1}}}}\ne: *x\n"),
    ("e: {b:   1}\n", ".e.c = .e", "e: {b:   1, c: {b: 1, c: {b: 1}}}\n"),
    ("e: &y # note\n  b: 1 # one\n  f: &z {k:   1}\ng: 1\n", ". * {\"g\": {\"h\": 1}} | .e = .e", "e: &y # note\n  b: 1 # one\n  f: &z {k:   1}\ng:\n  h: 1\n"),
    ("a: &x 1 # one\nb:   *x # two\nc: *x\n", "del(.a)", "b:   &x 1 # two\nc: *x\n"),
    ("a: &x\n  k: 1 # in\n  l:\n  - 1\nb: *x\nc: [*x, 2]\n", "del(.a)", "b: &x\n  k: 1 # in\n  l:\n  - 1\nc: [*x, 2]\n"),
    ("a: &x\n  k: 1\nc: [*x, {d: *x}]\n", "del(.a)", "c: [&x {k: 1}, {d: *x}]\n"),
    ("a: &x {k: 1, c: 5}\nb:\n  # head\n  <<: *x # line\n  c:   2\n", "del(.a)", "b:\n  # head\n  k: 1 # line\n  c:   2\n"),
    ("a: &x {k: 1}\nz: &z\n  <<: *x\n  l: 2\nb:\n  <<: [*z, *x]\n  c: 2\n", "del(.z)", "a: &x {k: 1}\nb:\n  k: 1\n  l: 2\n  c: 2\n"),
    ("b: &x\n  k: &y 1\na: *x\nc: *y\n", "sort_keys(.)", "a: &x\n  k: &y 1\nb: *x\nc: *y\n"),
    ("b: &x\n  k: &y 1\na:\n  <<: *x\nc: *y\n", "sort_keys(.)", "a:\n  k: 1\nb: &x\n  k: &y 1\nc: *y\n"),
    ("b: &x\n  k: 1\na: *x\n", "sort_keys(.) | .b.k = 5", "a: &x\n  k: 5\nb: *x\n"),
    ("a: &x 1\nb: *x\nc: &x 2\nd: *x\n", "del(.c)", "a: &x 1\nb: *x\nd: &x 2\n"),
    ("a: &x 1\nb: *x\n", '.a anchor = "y"', "a: &y 1\nb: *y\n"),
    ("a: &x 1\nb: *x\n", '.a anchor = ""', "a: 1\nb: &x 1\n"),
    ("a: &x 1\nb: &y 2\nc: *x\n", '.c alias = "y"', "a: &x 1\nb: &y 2\nc: *y\n"),
    ("l:\n- &x a\n- *x\n- *x\n", "del(.l[0])", "l:\n- &x a\n- *x\n"),
    ("a: &x 1\n---\nb: *x\n", ".c = 1", "a: &x 1\nc: 1\n---\nb: *x\nc: 1\n"),
    ("a: &x 1\n---\nb: *x\n---\nc: *x\n", "del(.a)", "{}\n---\nb: &x 1\n---\nc: *x\n"),
    # each document stays one
    ("a: 1\n---\nb: 1\n---\nc:   1\n", 'with_entries(select(.key != "b"))', "a: 1\n---\n{}\n---\nc: 1\n"),
]


def run(binary, args, text=None, cwd=None, timeout=20):
    r = subprocess.run([binary, *args], input=text, capture_output=True, cwd=cwd, env={"PATH": "/usr/bin:/bin"}, timeout=timeout)
    return r.returncode, r.stdout, r.stderr


def edit(uq, flags, expr, text):
    with tempfile.TemporaryDirectory() as cwd:
        path = os.path.join(cwd, "a.yaml")
        with open(path, "wb") as f:
            f.write(text)
        code, _, err = run(uq, ["-i", *flags, expr, "a.yaml"], cwd=cwd)
        with open(path, "rb") as f:
            return code, f.read(), err


def with_cr(text):
    return text.replace(b"\n", b"\r\n")


def difference(a, b):
    with tempfile.TemporaryDirectory() as cwd:
        for name, text in (("a", a), ("b", b)):
            with open(os.path.join(cwd, name), "w") as f:
                f.write(text)
        lines = subprocess.run(["diff", "a", "b"], cwd=cwd, capture_output=True, text=True).stdout.split("\n")
    return ["\n".join(line[2:] for line in lines if line.startswith(sign)) for sign in "<>"]


def examples(uq):
    failed = 0
    for expr, gone, come in EXAMPLES:
        code, out, err = edit(uq, [], expr, VALUES.encode())
        got = difference(VALUES, out.decode())
        # an empty line is as good as the next one
        if code or [x.strip("\n") for x in got] != [gone.strip("\n"), come.strip("\n")]:
            failed += 1
            print(f"{expr}\n  want {gone!r} -> {come!r}\n  got  {got[0]!r} -> {got[1]!r} {err.decode()}")
    for text, expr, want in FILES:
        code, out, err = edit(uq, [], expr, text.encode())
        if code or out != want.encode():
            failed += 1
            print(f"{expr} on {text!r}\n  want {want.encode()!r}\n  got  {out!r} {err.decode()}")
    both = [(VALUES, expr) for expr, _, _ in EXAMPLES] + [(text, expr) for text, expr, _ in FILES if "\r" not in text]
    for text, expr in both:
        want, got = with_cr(edit(uq, [], expr, text.encode())[1]), edit(uq, [], expr, with_cr(text.encode()))[1]
        if got != want:
            failed += 1
            print(f"{expr} with \\r\\n\n  want {want!r}\n  got  {got!r}")
    n = len(EXAMPLES) + len(FILES) + len(both)
    print(f"{n - failed} of {n} examples are right")
    return failed


# an edit of the text below, and the comments that have to stay
BLOCKS = ["a:\n  b:\n    c: 1\n", "a:\n  b:\n    - 1\n    - 2\n", "a:\n  b:\n    - c: 1\n      d: 2\n", "a:\n  b:\n  - 1\n"]
STAYS = {".a = 5": ["# 0"], '.a = {"b": {"c": 1}}': ["# 0"], "del(.a.b)": ["# 0"], ".a.b = 7": ["# 0", "# 2"],
         '.a.b = {"n": 1}': ["# 0", "# 2"], '. * {"a": {"b": {"c": 3}}}': ["# 0", "# 2"], "del(.a.b[0])": ["# 0", "# 2"],
         ".a.b[0] = 5": ["# 0", "# 2"], ".a.b += [3]": ["# 0", "# 2", "# 4", "# 6"], ".new = 1": ["# 0", "# 2", "# 4", "# 6"],
         "sort_keys(..)": ["# 0", "# 2", "# 4", "# 6"]}


def below(uq, rnd, n):
    """Comments below a block stay when they are not inside of what is replaced."""
    failed = 0
    for _ in range(n):
        lines = [rnd.choice(["", "# 0", "  # 2", "    # 4", "      # 6"]) for _ in range(rnd.randint(1, 3))]
        text = rnd.choice(BLOCKS) + "\n".join(lines) + rnd.choice(["", "\n", "\nz: 1\n", "\n\nz: 1\n"])
        expr, stays = rnd.choice(list(STAYS.items()))
        code, out, _ = edit(uq, [], expr, text.encode())
        if not code and any(out.decode().count(x) != text.count(x) for x in stays):
            failed += 1
            print(f"lost: {expr} on {text!r}\n  {out!r}")
    print(f"{n - failed} of {n} edits leave the comments below")
    return failed


def make(rnd, texts):
    text = mutate(rnd.choice(texts), rnd) if rnd.random() < .6 else rnd.choice(texts)
    kind = rnd.random()
    if kind < .1:
        text = text.rstrip("\n")
    elif kind < .2:
        text = re.sub("^( +)", r"\1\1", text, flags=re.M)
    elif kind < .3:
        text = re.sub("\n(?=[a-z])", "\n\n", text)
    elif kind < .35:
        text = text.replace("\r", "").replace("\n", "\r\n")
    names = re.findall(r"^[\s-]*([A-Za-z_]\w*):", text, re.M) or ["a"]
    expr, _, twice = rnd.choice(EDITS).partition(" | yes")
    expr = re.sub(r"\bK\b", lambda _: rnd.choice(names), expr)
    return re.sub(r"\bV\b", lambda _: rnd.choice(WORDS), expr), text.encode(), expr != "." and "| yes" in twice + " | yes" and _ != ""


def read(yq, text):
    """Data and comments, as yq sees them."""
    code, data, _ = run(yq, ["-o", "json", ".", "-"], text)
    if code:
        return "error"
    # it misses comments when the lines end with \r\n, and mixes them up without a line break at the end
    text = text.replace(b"\r\n", b"\n") + b"\n"
    _, notes, _ = run(yq, ["-N", "... | (head_comment, line_comment, foot_comment)", "-"], text)
    lines = [line.strip("# \t\r") for line in notes.decode("utf-8", "replace").split("\n")]
    return data, sorted(line for line in lines if line)


def only_inner_notes_gone(old, new):
    """A comment that is inside of the new block now goes with it the next time. New lines can get another indent then."""
    left, above = [line.split() for line in new.split(b"\n") if line.strip()], b""
    for line in old.split(b"\n"):
        if left and line.split() == left[0]:
            left.pop(0)
        # below `- a` it can be at the start of the line
        elif line.strip() and not re.match(rb"[ \t]+#" if above[:1] != b"-" else rb"[ \t]*#", line):
            return False
        above = above if re.match(rb"\s*(#|$)", line) else line
    return not left


def check(uq, yq, job):
    expr, text, twice = job
    plain = text.replace(b"\r\n", b"\n")
    # `\r\r\n` is printed as a whole
    if text not in (plain, b"") and b"\r" not in plain and text == with_cr(plain):
        out, text = edit(uq, [], expr, text)[1], plain
        want = with_cr(edit(uq, [], expr, text)[1])
        if out != want:
            return "wrong", f"with \\r\\n {out!r}\n  and not {want!r}"
    code, out, err = edit(uq, [], expr, text)
    whole = edit(uq, ["--reformat"], expr, text)
    if code != whole[0]:
        return "wrong", f"exit {code} {err!r}, with --reformat {whole[0]} {whole[2]!r}"
    if code:
        return "error", ""
    if expr == "." and out != text and out != whole[1]:
        return "wrong", f"nothing to change, but it is {out!r}"
    if out == whole[1]:
        tidy = edit(uq, ["--reformat"], ".", text)[1] == text
        if not tidy and os.environ.get("SHOW"):
            print(f"whole: {expr} on {text!r}\n    {out!r}")
        return "tidy" if tidy else "whole", ""
    # a single text gets no quotes, with these it stays what it is
    got, want = read(yq, out), read(yq, edit(uq, ["--reformat", "-r=false"], expr, text)[1])
    if want == "error":
        return "error", ""
    # a whole print turns an empty value in brackets into '', and without --- it makes one document out of two
    same = got[0].replace(b"null", b'""') == want[0].replace(b"null", b'""')
    if got == "error" or not same and got[0] != run(yq, ["-o", "json", expr, "-"], text)[1]:
        return "wrong", f"{out!r}\n  has other data than {whole[1]!r}"
    if out == text and "comment" not in expr:
        return "same", ""
    # it also loses comments sometimes, but these were there before
    more = [line for line in got[1] if line not in want[1] and line.encode() not in text and line not in expr]
    # and sometimes it glues them together, or keeps the old one next to a key
    known = read(yq, text)[1] if want[1] != got[1] else []
    lost = [line for line in want[1] if line.encode() not in out and (line in known or line in expr)]
    if more or lost and "line_comment" not in expr:
        return "comments", f"{out!r}\n  has other comments than {whole[1]!r}"
    # a key that is there twice can get other quotes, and go-yaml reads `a: &x # note` as a comment of the next line
    keys = [re.findall(rb"^([^\s#-][^:\n]*):", part, re.M) for part in re.split(rb"^---", out, flags=re.M)]
    if twice and all(len(set(k)) == len(k) for k in keys) and not re.search(rb"&[^ \n]+[ \t]+#", out):
        again = edit(uq, [], expr, out)[1]
        once = edit(uq, ["--reformat"], expr, whole[1])[1]
        if again.split() != out.split() and not only_inner_notes_gone(out, again) and once == whole[1]:
            return "twice", f"{out!r}\n  and once more {again!r}"
    return "same", ""


def fuzz(uq, yq, seconds, seed, files):
    rnd, count, wrong = random.Random(seed), collections.Counter(), []
    texts = seeds(files, rnd) + ([] if files else DOCS * 20 + [VALUES] * 40)
    end = time.time() + seconds
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        while time.time() < end and len(wrong) < 10:
            jobs = [make(rnd, texts) for _ in range(200)]
            for job, (kind, why) in zip(jobs, pool.map(lambda job: check(uq, yq, job), jobs)):
                count[kind] += 1
                if why:
                    wrong.append((kind, job, why))
    for kind, job, why in wrong[:10]:
        print(f"{kind}: {job[0]} on {job[1]!r}\n  {why}")
    print(f"seed {seed}: " + ", ".join(f"{n} {kind}" for kind, n in count.most_common()))
    return len(wrong)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    uq, yq = os.path.abspath(sys.argv[1]), os.path.abspath(fetch.yq())
    seconds, seed = float((sys.argv[2:] or ["30"])[0]), int((sys.argv[3:] or ["1"])[0])
    failed = examples(uq) + below(uq, random.Random(seed), 1000)
    sys.exit(1 if failed + fuzz(uq, yq, seconds, seed, sys.argv[4:]) else 0)


if __name__ == "__main__":
    main()
