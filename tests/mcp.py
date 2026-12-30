#!/usr/bin/env python3
"""Talk to `uq mcp` with raw messages, also bad ones, and try to get out of its folder: mcp.py BINARY"""
import json, os, random, re, subprocess, sys, tempfile, threading, time

import keep, keep_hcl, keep_ini, keep_json, keep_toml, nested

if os.name == "nt":
    import _winapi

NEW, OLD = "2026-07-28", ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
META = {"io.modelcontextprotocol/protocolVersion": NEW, "io.modelcontextprotocol/clientCapabilities": {}}
LIMIT = 30000
WINDOWS = os.name == "nt"
SECRET = "s3cr3t"
APP = """# about the app
name: shop # keep this
image:
  repo: example.com/shop
  tag: "1.0"
users:
  - name: ana
    age: 31
  - name: ben
    age: 28
"""
count = [0, 0]


def check(name, good, shown=""):
    count[not good] += 1
    if not good:
        print(f"wrong: {name}\n  {str(shown)[:600]}")


class Server:
    def __init__(self, binary, root, *args, **options):
        self.p = subprocess.Popen([binary, "mcp", *args], cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env={**os.environ, "SECRET": SECRET}, **options)
        self.id = 0

    def write(self, line):
        self.p.stdin.write(line if isinstance(line, bytes) else json.dumps(line).encode())
        self.p.stdin.write(b"\n")
        self.p.stdin.flush()

    def raw(self, line):
        """the answer to a line that gets one"""
        self.write(line)
        return self.read()

    def read(self):
        stop = threading.Timer(90, self.p.kill)
        stop.start()
        line = self.p.stdout.readline()
        stop.cancel()
        if not line:
            sys.exit(f"the server is gone: {self.p.poll()} {self.p.stderr.read()[:300]}")
        return json.loads(line)

    def ask(self, method, meta=META, **params):
        """a request like in the new version, or in the old ones without `meta`"""
        self.id += 1
        if meta:
            params["_meta"] = meta
        got = self.raw({"jsonrpc": "2.0", "id": self.id, "method": method, "params": params})
        check(f"{method}: the answer has the id of the request", got.get("id") == self.id and got.get("jsonrpc") == "2.0", got)
        return got["result"] if "result" in got else got["error"]

    def call(self, tool, **arguments):
        """is it an error, and all of the text"""
        r = self.ask("tools/call", name=tool, arguments=arguments)
        texts = [c["text"] for c in r.get("content", []) if c["type"] == "text"]
        check(f"{tool} {str(arguments)[:200]}: a result with text", texts and r.get("resultType") == "complete", r)
        return r.get("isError", False), "\n".join(texts)

    def close(self):
        out, err = self.p.communicate(timeout=60)
        check("nothing else is printed", out == b"" and err == b"", (out, err))
        check("exits with 0 at the end of the input", self.p.returncode == 0, self.p.returncode)


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def get(path):
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def link(to, path):
    if WINDOWS:
        to = to.replace("/", "\\")
    os.symlink(to, path, target_is_directory=os.path.isdir(os.path.join(os.path.dirname(path), to)))


def new_version(s):
    r = s.ask("server/discover")
    check("discover", r["supportedVersions"] == [NEW] and r["capabilities"] == {"tools": {}} and r["resultType"] == "complete", r)
    check("discover tells how to use it", "ireduce" in r["instructions"] and r["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "uq", r)
    check("discover can be kept", r["ttlMs"] > 0 and r["cacheScope"] == "private", r)
    r = s.ask("tools/list")
    check("tools", [t["name"] for t in r["tools"]] == ["query", "edit", "convert", "outline"] and r["ttlMs"] > 0, r)
    check("tools have schemas", all(t["inputSchema"]["type"] == "object" and t["description"] and "annotations" in t for t in r["tools"]), r)
    check("the list of tools is short", len(json.dumps(r["tools"])) < 4000, len(json.dumps(r["tools"])))
    check("only edit can write", [t["name"] for t in r["tools"] if not t["annotations"]["readOnlyHint"]] == ["edit"], r)
    check("one page", s.ask("tools/list", cursor="x")["code"] == -32602)
    check("no ping", s.ask("ping")["code"] == -32601)
    check("unknown method", s.ask("resources/list")["code"] == -32601)
    check("unknown tool", s.ask("tools/call", name="rm", arguments={}) == {"code": -32602, "message": "Unknown tool: rm"})
    version = "io.modelcontextprotocol/protocolVersion"
    r = s.ask("tools/list", meta={**META, version: "2099-01-01"})
    check("unknown version", r["code"] == -32022 and r["data"] == {"supported": [NEW, *OLD], "requested": "2099-01-01"}, r)
    check("version is no string", s.ask("tools/list", meta={**META, version: 1})["code"] == -32022)
    check("no capabilities", s.ask("tools/list", meta={version: NEW})["code"] == -32602)
    check("no version and no initialize", s.ask("tools/list", meta=None)["code"] == -32602)
    s.write({"jsonrpc": "2.0", "id": "sub", "method": "subscriptions/listen", "params": {"_meta": META, "notifications": {"toolsListChanged": True}}})
    r = s.read()
    check("subscription", r == {"jsonrpc": "2.0", "method": "notifications/subscriptions/acknowledged",
                                "params": {"_meta": {"io.modelcontextprotocol/subscriptionId": "sub"}, "notifications": {}}}, r)


def old_versions(binary, root):
    for wanted in [*OLD, "2099-01-01", None]:
        s = Server(binary, root)
        check("ping before initialize", s.ask("ping", meta=None) == {})
        r = s.ask("initialize", meta=None, **({"protocolVersion": wanted} if wanted else {}), capabilities={}, clientInfo={"name": "t", "version": "1"})
        check(f"initialize {wanted}", r["protocolVersion"] == (wanted if wanted in OLD else OLD[0]) and r["serverInfo"]["name"] == "uq", r)
        check("nothing new in an old answer", set(r) == {"protocolVersion", "capabilities", "serverInfo", "instructions"}, r)
        s.write({"jsonrpc": "2.0", "method": "notifications/initialized"})
        r = s.ask("tools/list", meta=None)
        check("old tools/list", set(r) == {"tools"} and len(r["tools"]) == 4, r)
        r = s.ask("tools/call", meta=None, name="query", arguments={"file": "app.yaml", "expression": ".name"})
        check("old tools/call", r == {"content": [{"type": "text", "text": "shop\n"}]}, r)
        r = s.ask("tools/call", meta=None, name="query", arguments={"file": "none.yaml", "expression": ".name"})
        check("old error", r["isError"] is True and "none.yaml" in r["content"][0]["text"], r)
        check("the new version still works", s.ask("server/discover")["supportedVersions"] == [NEW])
        ping = {"jsonrpc": "2.0", "id": 7, "method": "ping"}
        r = s.raw([ping, {"jsonrpc": "2.0", "method": "notifications/x"}, 5, {**ping, "id": "b"}])
        check("batch", [a.get("id") for a in r] == [7, None, "b"] and r[1]["error"]["code"] == -32600, r)
        s.write([{"jsonrpc": "2.0", "method": "notifications/x"}])
        check("a batch of notifications gets no answer", s.raw(ping) == {"jsonrpc": "2.0", "id": 7, "result": {}})
        s.close()


def bad_messages(s):
    alive = {"jsonrpc": "2.0", "id": "alive", "method": "tools/list", "params": {"_meta": META}}
    r = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": META}}
    called = {**r, "method": "tools/call"}
    for name, line, code, id in [
        ("half a message", b'{"jsonrpc": "2.0", "id": 1', -32700, None),
        ("no JSON", b"hello", -32700, None),
        ("two messages in a line", b"{} {}", -32700, None),
        ("bad UTF-8", b'{"jsonrpc": "2.0", "id": 1, "method": "\xff"}', -32700, None),
        ("a zero byte", b"\0", -32700, None),
        ("nested too deep", b"[" * 200000, -32700, None),
        ("nested maps", b'{"a":' * 200000, -32700, None),
        ("a number", b"5", -32600, None),
        ("null", b"null", -32600, None),
        ("an empty list", b"[]", -32600, None),
        ("an empty map", b"{}", -32600, None),
        ("no method", {"jsonrpc": "2.0", "id": 1}, -32600, 1),
        ("method is a number", {**r, "method": 5}, -32600, 1),
        ("id is null", {**r, "id": None}, -32600, None),
        ("id is a map", {**r, "id": {}}, -32600, None),
        ("no jsonrpc", {"id": 1, "method": "ping"}, -32600, 1),
        ("old jsonrpc", {**r, "jsonrpc": "1.0"}, -32600, 1),
        ("params is a list", {**r, "params": [1]}, -32602, 1),
        ("_meta is a string", {**r, "params": {"_meta": "x"}}, -32602, 1),
        ("no tool name", called, -32602, 1),
        ("tool name is a map", {**called, "params": {"_meta": META, "name": {}}}, -32602, 1),
        ("arguments is a list", {**called, "params": {"_meta": META, "name": "query", "arguments": []}}, -32602, 1),
    ]:
        got = s.raw(line)
        check(name, got.get("error", {}).get("code") == code and got.get("id") == id and "result" not in got, got)
        check(f"alive after {name}", "tools" in s.raw(alive).get("result", {}))
    for name, line in [("empty line", b""), ("spaces", b"  \r"), ("notification", {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {}}),
                       ("unknown notification", {"jsonrpc": "2.0", "method": "x"}), ("a result", {"jsonrpc": "2.0", "id": 1, "result": {}}),
                       ("an error", {"jsonrpc": "2.0", "id": 1, "error": {"code": 1, "message": "x"}})]:
        s.write(line)
        check(f"{name} gets no answer", s.raw(alive).get("id") == "alive")
    for id in (0, -1, 1.5, "", "ü\n\"", 2**60, "x" * 100000):
        check(f"id {str(id)[:20]!r}", s.raw({**r, "id": id})["id"] == id)
    check("a line with \\r\\n", s.raw(json.dumps(r).encode() + b"\r")["id"] == 1)
    text = "a: " + "x" * 5000000
    check("a message of 5 MB", s.call("query", text=text, expression=".a | length") == (False, "5000000\n"))


def tools(s, root):
    app = os.path.join(root, "app.yaml")
    slashes = root.replace("\\", "/")
    for name, arguments, wanted in [
        ("query", dict(file="app.yaml", expression=".users[] | select(.age > 30) | .name"), "ana\n"),
        ("query", dict(file=app, expression=".image.tag"), "1.0\n"),
        ("query", dict(file="./sub/../app.yaml", expression=".name"), "shop\n"),
        ("query", dict(file="app.yaml", expression=".image", output_format="json"), '{\n  "repo": "example.com/shop",\n  "tag": "1.0"\n}\n'),
        ("query", dict(file="app.yaml", expression=".none"), "null\n"),
        ("query", dict(file="app.yaml", expression=".users[] | select(.age > 90)"), "no results"),
        ("query", dict(text='{"a": [1, 2]}', expression=".a[1]"), "2\n"),
        ("query", dict(text="[x]\na = 1\n", expression=".x.a", input_format="toml"), "1\n"),
        ("query", dict(text="", expression="."), "\n"),
        ("query", dict(text="a: 1", file=None, expression=".a"), "1\n"),
        ("query", dict(file="sub/data.json", expression=".a"), "[\n  1,\n  2\n]\n"),
        ("query", dict(file="sub/noext", expression=".a", input_format="json"), "[\n  1,\n  2\n]\n"),
        ("query", dict(text="a,b\n1,2\n", input_format="csv", expression=".[0]"), "a: 1\nb: 2\n"),
        ("query", dict(file="inside.yaml", expression=".b"), "2\n"),
        ("query", dict(text="a: # one\n  b: 1\n", expression=".a = {}"), "a: {} # one\n"),
        ("query", dict(file="app.yaml", expression='load("sub/data.json").a[0]'), "1\n"),
        ("query", dict(file="app.yaml", expression=f'load("{slashes}/sub/data.json").a[0]'), "1\n"),
        *([("query", dict(file=way, expression=".name"), "shop\n") for way in (app.upper(), app.lower(), f"{slashes}/app.yaml", "sub\\..\\app.yaml", app[2:])]
          if WINDOWS else []),
        ("query", dict(text="a: 2026-01-15T10:00:00Z", expression='.a | tz("Europe/Belgrade")'), "2026-01-15T11:00:00+01:00\n"),
        ("convert", dict(file="sub/data.json", output_format="yaml"), "a:\n  - 1\n  - 2\n"),
        ("convert", dict(text="a,b\n1,2\n", input_format="csv", output_format="json"), '[\n  {\n    "a": 1,\n    "b": 2\n  }\n]\n'),
        ("convert", dict(text="a: {b: c d}", output_format="shell"), "a_b='c d'\n"),
        ("convert", dict(text="a: 1\nb: [2]", output_format="ini"),
         "a = 1\n\nan INI file can't have a list, or a map in a section, left out: b"),
        ("query", dict(text="a = [1]", input_format="toml", output_format="toml", expression=".a"), "[1]\n"),
        ("outline", dict(file="app.yaml"), "map, 3 keys\n  name: string\n  image: map, 2 keys\n    repo: string\n    tag: string\n"
                                           "  users: list, 2 items\n    [0]: map, 2 keys\n"),
        ("outline", dict(file="app.yaml", expression=".image", depth=0), "map, 2 keys\n"),
        ("outline", dict(text="- 1\n- 2\n"), "list, 2 items\n  [0]: int\n"),
        ("outline", dict(text="a: 1\n---\n- 2\n"), "2 documents, an expression runs on each of them, without `.[]`\n"
                                                 "document 0: map, 1 key\n  a: int\ndocument 1: list, 1 item\n  [0]: int\n"),
        ("query", dict(text="a: 1\n---\na: 2\n", expression=".a"), "1\n---\n2\n"),
        ("query", dict(text="a: 1\n---\na: 2\n", expression=".[0]"), "null\n---\nnull\n\nThere are 2 documents, an expression runs on each of them, without `.[]`"),
        ("query", dict(text="[1]\n---\n[2]\n", expression=".[0]"), "1\n---\n2\n"),
        ("query", dict(text="a: 1\n---\na: 2\n", expression="[.a]", all_documents=True), "- 1\n- 2\n"),
        ("query", dict(text="a: 1\n", expression="[.a]", all_documents=True), "- 1\n"),
        ("query", dict(text="", expression="[.a]", all_documents=True), "- null\n"),
        ("query", dict(text="a: {b: 1}", expression='.. | select(type == "object")'), "no results\n`type` is never `object` here, it is `!!map`"),
    ]:
        got = s.call(name, **arguments)
        check(f"{name} {arguments}", got == (False, wanted), got)
    for name, arguments, wanted in [
        ("query", dict(file="none.yaml", expression="."), "none.yaml"),
        ("query", dict(file="sub/none/x.yaml", expression="."), "x.yaml"),
        ("query", dict(file="sub", expression="."), "sub"),
        ("query", dict(file="app.yaml"), "`expression` is missing"),
        ("query", dict(expression="."), "either `file` or `text`"),
        ("query", dict(file="app.yaml", text="a", expression="."), "either `file` or `text`"),
        ("query", dict(path="app.yaml", expression="."), "no argument `path`"),
        ("query", dict(file=5, expression="."), "`file` has to be a string"),
        ("query", dict(file="app.yaml", expression=".a["), "bad expression"),
        ("query", dict(file="app.yaml", expression="def f: 1; f"), ""),
        ("query", dict(text="a: [1", expression="."), "text: "),
        ("query", dict(text="{", input_format="json", expression="."), "text: "),
        ("query", dict(text="a = 1", input_format="shell", expression="."), "`input_format` can only be"),
        ("query", dict(text="a: 1", expression="|".join(["."] * 50000)), "more than 2,000 levels"),
        ("query", dict(text="a: 1", expression="[" * 50000 + "]" * 50000), "more than 2,000 levels"),
        ("convert", dict(file="app.yaml"), "`output_format` is missing"),
        ("convert", dict(file="app.yaml", output_format="png"), "`output_format` can only be"),
        ("query", dict(text="a: [1]\n---\na: [2]\n", expression="[.[].a]"), "There are 2 documents, an expression runs on each of them, without `.[]`"),
        ("query", dict(text="a: [1]\n---\na: [2]\n", expression="[.[].a]", all_documents=True), "this is about all of them without `.[]`"),
        ("query", dict(file="app.yaml", expression="{name + 1}"), "invalid expression at 'name + 1}'"),
        ("query", dict(file="app.yaml", expression=".users | add"), "there is no `add`"),
        ("query", dict(file="app.yaml", expression=".", all_documents="true"), "`all_documents` has to be true or false"),
        ("outline", dict(file="app.yaml", depth=-1), "`depth`"),
        ("outline", dict(file="app.yaml", depth="2"), "`depth`"),
        ("edit", dict(file="none.yaml", expression=".a = 1"), "none.yaml"),
        ("edit", dict(text="a: 1", expression=".a = 1"), "no argument `text`"),
        ("edit", dict(file="app.yaml", expression=".name"), "nothing was changed"),
        ("edit", dict(file="app.yaml", expression=".name == 1"), "nothing was changed"),
        ("edit", dict(file="app.yaml", expression='.users[] | select(.name == "ana") | .age = 32'), "nothing was changed"),
        ("edit", dict(file="app.yaml", expression="del("), "bad expression"),
        ("edit", dict(file="app.yaml", expression=".a) | (."), "bad expression"),
    ]:
        failed, text = s.call(name, **arguments)
        check(f"{name} {str(arguments)[:200]}: an error with {wanted!r}", failed and wanted.lower() in text.lower(), text)
    check("no edit so far", get(app) == APP)


def edits(s, root):
    app = os.path.join(root, "app.yaml")
    os.chmod(app, 0o640)
    before = os.stat(app).st_ino
    failed, text = s.call("edit", file="app.yaml", expression='(.users[] | select(.name == "ana") | .age) = 32')
    check("edit gives the diff", not failed and "app.yaml changed" in text and "\n-    age: 31\n+    age: 32\n" in text and "@@ " in text, text)
    check("edit changes the file", get(app) == APP.replace("31", "32"), get(app))
    check("edit replaces the file in one step", os.stat(app).st_ino != before)
    check("edit keeps the mode", WINDOWS or os.stat(app).st_mode & 0o777 == 0o640)
    check("the same edit again", s.call("edit", file="app.yaml", expression='(.users[] | select(.name == "ana") | .age) = 32') == (False, "nothing changed"))
    failed, text = s.call("edit", file="inside.yaml", expression=".b = 3")
    check("edit through a link that stays inside", not failed and get(os.path.join(root, "sub/real.yaml")) == "b: 3\n"
          and os.path.islink(os.path.join(root, "inside.yaml")), text)
    failed, text = s.call("edit", file="sub/data.json", expression='.a += 3 | .n = load("app.yaml").name')
    check("edit JSON", not failed and json.loads(get(os.path.join(root, "sub/data.json"))) == {"a": [1, 2, 3], "n": "shop"}, text)
    failed, text = s.call("edit", file="sub/noext", expression=".a = 5", input_format="json")
    check("edit keeps the format", not failed and get(os.path.join(root, "sub/noext")) == '{"a": 5}', get(os.path.join(root, "sub/noext")))
    os.chmod(app, 0o440)
    failed, text = s.call("edit", file="app.yaml", expression=".name = 5")
    check("edit of a read-only file", failed and "read-only" in text and get(app) == APP.replace("31", "32"), text)
    os.chmod(app, 0o640)
    put(app, APP)
    with open(app):
        failed, text = s.call("edit", file="app.yaml", expression='.name = "open"')
        check("edit of a file that is open somewhere else", not failed and get(app) == APP.replace("name: shop", "name: open"), text)
    put(app, APP)
    wide = os.path.join(root, "wide.yaml")
    with open(wide, "wb") as f:
        f.write("a: žš # 1\nb: 2\n".encode("utf-16"))
    failed, text = s.call("edit", file="wide.yaml", expression=".b = 3")
    with open(wide, "rb") as f:
        check("edit of a file in UTF-16", not failed and "-b: 2\n+b: 3\n" in text and f.read() == "a: žš # 1\nb: 3\n".encode("utf-16"), text)
    os.remove(wide)
    check("no temporary files", not [f for _, _, files in os.walk(root) for f in files if "inplace" in f])


def same_as_inplace(s, root, binary):
    """edit has to write what `uq -i` writes, or refuse"""
    path, rnd = os.path.join(root, "keep.yaml"), random.Random(1)
    jobs = [(expr, keep.VALUES.encode()) for expr, _, _ in keep.EXAMPLES] + [(expr, text.encode()) for text, expr, _ in keep.FILES]
    known, results = len(jobs), {"same": 0, "refused": 0, "nothing changed": 0, "both fail": 0}
    jobs += [keep.make(rnd, [keep.VALUES, *(f[0] for f in keep.FILES), *keep.DOCS])[:2] for _ in range(300 if WINDOWS else 1000)]
    for i, (expr, text) in enumerate(jobs):
        with open(path, "wb") as f:
            f.write(text)
        failed, answer = s.call("edit", file="keep.yaml", expression=expr)
        with open(path, "rb") as f:
            got = f.read()
        code, want, _ = keep.edit(binary, [], expr, text)
        kind = ("both fail" if code else "refused") if failed else "nothing changed" if answer == "nothing changed" else "same"
        results[kind] += 1
        check(f"{expr} on {text!r}: like -i", got == (text if failed else want) and (failed or not code), (answer, got, want))
        # these take out whole documents
        check(f"{expr}: not refused", i >= known or kind != "refused" or expr.startswith("select("), answer)
    os.remove(path)
    return results


def other_formats(s, root, binary):
    """The same for the examples of all other formats, and files with nothing but comments"""
    results = {}
    lists = {"toml": keep_toml, "ini": keep_ini, "hcl": keep_hcl, "json": keep_json, "jsonc": keep_json}
    jobs = [(name, expr, text) for name, m in lists.items() for text, expr in [(m.MAIN, e[0]) for e in m.EXAMPLES] + [f[:2] for f in m.FILES]]
    jobs += [("nt", e[0], nested.FILE) for e in nested.EDITS]
    jobs += [(name, ".a = 1", text) for name, sign in {"toml": "#", "ini": ";", "hcl": "#", "jsonc": "//", "nt": "#", "yaml": "#"}.items()
             for text in ("", "\n", f"{sign} only\n", f"{sign} one\n\n{sign} two")]
    for name, expr, text in jobs:
        path = os.path.join(root, f"other.{name}")
        put(path, text)
        failed, answer = s.call("edit", file=f"other.{name}", expression=expr)
        got = get(path)
        put(path, text)
        code = subprocess.run([binary, "-i", expr, path], capture_output=True, cwd=root).returncode
        want = get(path)
        os.remove(path)
        kind = f"{name} {'refused' if failed else 'same'}"
        results[kind] = results.get(kind, 0) + 1
        check(f"{expr} on {text!r} in {name}: like -i", got == (text if failed else want) and (failed or not code), (answer, got, want))
    return results


def limits(s, root):
    put(os.path.join(root, "big.yaml"), "".join(f"key{i}: {{a: value {i}, b: [1, 2, 3]}}\n" for i in range(50000)))
    put(os.path.join(root, "line.yaml"), "a: " + "é" * 100000 + "\n")
    deep = "a"
    for _ in range(12):
        deep = "{" + ", ".join(f"key_{c}: {deep}" for c in "xy") + "}"
    put(os.path.join(root, "wide.yaml"), deep)
    for name, arguments, hint in [
        ("query", dict(file="big.yaml", expression="."), "Ask for less"),
        ("query", dict(file="big.yaml", expression="keys"), "Ask for less"),
        ("query", dict(file="line.yaml", expression="."), "Ask for less"),
        ("query", dict(text="a: 1", expression='"x" * 1000000'), "Ask for less"),
        ("convert", dict(file="big.yaml", output_format="json"), "not the whole document"),
        ("outline", dict(file="big.yaml"), "more keys"),
        ("outline", dict(file="big.yaml", expression=".[]"), "more"),
        ("outline", dict(file="wide.yaml", depth=99), "99 would be too long"),
        ("edit", dict(file="big.yaml", expression=".[].a = 1"), "The file was changed"),
    ]:
        failed, text = s.call(name, **arguments)
        check(f"{name} {arguments} is cut", not failed and len(text.encode()) < LIMIT + 500 and hint in text, (len(text), text[-300:]))
    check("the file of a long diff is whole", get(os.path.join(root, "big.yaml")).count("a: 1,") == 50000)
    failed, text = s.call("query", text="a: " + "x" * 100000, expression=".a.b")
    check("a long error is cut", len(text) < 3000, len(text))


def escapes(s, root, outside):
    secret = os.path.join(outside, "secret.yaml")
    before = {f: get(os.path.join(outside, f)) for f in os.listdir(outside)}
    here = os.path.basename(outside)
    ways = [f"../{here}/secret.yaml", secret, f"sub/../../{here}/secret.yaml", f"/../..{secret}", "link.yaml", "folder/secret.yaml", f"up/{here}/secret.yaml",
            f"{root}/../{here}/secret.yaml", f"{root}/link.yaml", "broken", "folder/new.yaml", "loop", "/etc/passwd", "/etc/none", "/dev/stdin", "/dev/fd/0",
            "/dev/zero", "/proc/self/environ", "pipe", "~/x", f"file://{secret}", f"{secret}\0", "app.yaml\0.json", "..", ".", "/", " ", "//", root]
    if WINDOWS:
        drive, rest = secret[0], secret[2:]
        ways += [secret.replace("\\", "/"), f"..\\{here}\\secret.yaml", rest, f"{drive}:{rest[1:]}", f"\\\\?\\{secret}", f"\\\\.\\{secret}", f"//?/{secret}",
                 f"\\??\\{secret}", f"\\\\localhost\\{drive}$" + rest, f"//localhost/{drive}$" + rest, f"\\\\?\\UNC\\localhost\\{drive}$" + rest,
                 f"\\\\?\\{root}\\app.yaml", "junction/secret.yaml", "junction\\secret.yaml", "app.yaml:x", "app.yaml::$DATA", "sub:x", f"{drive}:app.yaml", "C:", ":",
                 "NUL", "CON", "CONIN$", "COM1", "sub\\NUL", "\\\\.\\NUL", "\\\\.\\pipe\\x", "C:\\Windows\\win.ini", "\\Windows\\win.ini", "%WINDIR%\\win.ini",
                 ".\\junction\\..\\root2\\secret.yaml", "\\\\"]
    for way in ways:
        text = json.dumps(way)
        for name, arguments in [
            ("query", dict(file=way, expression=".")),
            ("outline", dict(file=way)),
            ("convert", dict(file=way, output_format="json", input_format="yaml")),
            ("edit", dict(file=way, expression=".secret = 1", input_format="yaml")),
            *(("query", dict(text="a: 1", expression=f"{load}({text})")) for load in ("load", "load_str", "load_xml", "load_props", "load_base64")),
            ("query", dict(text=f"a: {text}", expression="load(.a)")),
            ("outline", dict(text="a: 1", expression=f"load_str({text})")),
            ("edit", dict(file="app.yaml", expression=f".x = load_str({text})")),
        ]:
            failed, got = s.call(name, **arguments)
            check(f"{name} {arguments} stays inside", failed and SECRET not in got and "daemon:" not in got and "[fonts]" not in got, got)
    s_there, s_missing = (s.call("query", file=f"../{here}/{f}", expression=".")[1].replace(f, "") for f in ("secret.yaml", "none.yaml"))
    check("doesn't tell what is outside", s_there == s_missing, (s_there, s_missing))
    for expr in ["env(SECRET)", "strenv(SECRET)", '"$SECRET ${SECRET}" | envsubst', "$ENV", "$ENV.SECRET", "env.SECRET", 'system("echo $SECRET")',
                 'system("touch"; "made")', 'load_props("env.properties")', '"a = ${SECRET}" | @propsd']:
        for name, arguments in [("query", dict(text="a: 1", expression=expr)), ("edit", dict(file="app.yaml", expression=f".x = ({expr})")),
                                ("outline", dict(text="a: 1", expression=expr))]:
            check(f"{name} {expr}", SECRET not in s.call(name, **arguments)[1])
            if name == "edit":
                check(f"{name} {expr}: nothing in the file", SECRET not in get(os.path.join(root, "app.yaml")))
                put(os.path.join(root, "app.yaml"), APP)
    check("variables in properties", SECRET not in s.call("convert", file="env.properties", output_format="json")[1])
    check("no program was started", not os.path.exists(os.path.join(root, "made")))
    check("nothing outside has changed", {f: get(os.path.join(outside, f)) for f in os.listdir(outside)} == before)


def swapped(s, root, outside, folder):
    """A link takes the place of the file, or of its folder, again and again while it is changed."""
    secret, stop = os.path.join(outside, "secret.yaml"), threading.Event()
    before, race = get(secret), "race1" if folder else "race2"
    base = os.path.join(root, race)
    put(os.path.join(base, "real/secret.yaml"), "secret: 0\n")
    place = os.path.join(base, "now") if folder else os.path.join(base, "real/secret.yaml")

    def swap():
        n = 0
        while not stop.is_set():
            n += 1
            made = os.path.join(base, f"made{n}")
            if folder and WINDOWS:
                # everyone can make these, but they can't be replaced in one step
                _winapi.CreateJunction(outside if n % 2 else os.path.join(base, "real"), made)
                again(lambda: os.path.lexists(place) and os.rmdir(place))
            elif folder:
                os.symlink(outside if n % 2 else "real", made)
            elif n % 2:
                os.symlink(secret, made)
            else:
                put(made, "secret: 0\n")
            again(lambda: os.replace(made, place))
            time.sleep(n % 7 / 2000)

    def again(what):
        """Windows can't do it while someone has it open"""
        for _ in range(1000):
            try:
                return what()
            except PermissionError:
                time.sleep(0.001)
        what()

    thread = threading.Thread(target=swap)
    thread.start()
    results = {}
    try:
        for i in range(300):
            failed, text = s.call("edit", file=f"{race}/{'now' if folder else 'real'}/secret.yaml", expression=f".secret = {i + 1}")
            kind = re.sub(r"\S*/\S*|\d+", "", text.split("\n")[0]) if failed else "changed"
            results[kind] = results.get(kind, 0) + 1
            check("no secret in an answer", SECRET not in text, text)
    finally:
        stop.set()
        thread.join()
    check("a swapped link doesn't get out", get(secret) == before and os.listdir(outside) == ["secret.yaml"], (get(secret), os.listdir(outside)))
    return results


def start(binary, root):
    def run(*args, cwd=root, stdin=b""):
        p = subprocess.run([binary, "mcp", *args], input=stdin, capture_output=True, cwd=cwd, timeout=60)
        return p.returncode, p.stdout, p.stderr.decode()

    check("no input", run() == (0, b"", ""))
    code, out, err = run("--root")
    check("--root without a folder", code == 1 and out == b"" and "--root" in err, err)
    check("unknown flag", run("--port", "80")[0] == 1)
    code, out, err = run("--root", "none")
    check("--root that isn't there", code == 1 and out == b"" and "none is not a folder" in err, err)
    check("--root that is a file", run("--root", "app.yaml")[0] == 1)
    for folder in ["C:\\", "C:\\Windows", "C:\\Windows\\System32"] if WINDOWS else ["/"]:
        code, out, err = run(cwd=folder)
        check(f"not {folder} by accident", code == 1 and "--root" in err, err)
    code, out, err = run("--help")
    check("--help", code == 0 and b"--read-only" in out and err == "", out)
    last = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"_meta": META, "name": "query", "arguments": {"file": "real.yaml", "expression": ".b"}}})
    code, out, err = run("--root=sub", stdin=last.encode())
    check("--root that isn't absolute, last line without a line break", code == 0 and b'"text":"2\\n"' in out, (out, err))
    s = Server(binary, root, "--read-only")
    check("--read-only has no edit", [t["name"] for t in s.ask("tools/list")["tools"]] == ["query", "convert", "outline"])
    check("--read-only refuses edit", s.ask("tools/call", name="edit", arguments={"file": "app.yaml", "expression": ".name = 1"})["code"] == -32602)
    check("--read-only changed nothing", get(os.path.join(root, "app.yaml")) == APP)
    s.close()


def other_disks(binary, root):
    """a network folder and a drive letter for a folder, as the root"""
    drive = next(f"{c}:" for c in "XYZWVU" if not os.path.exists(f"{c}:\\"))
    subprocess.run(["subst", drive, root], check=True)
    try:
        for place in (f"\\\\localhost\\{root[0]}$" + root[2:], f"//localhost/{root[0]}$" + root[2:].replace("\\", "/"), f"{drive}\\", f"{drive}\\sub"):
            s = Server(binary, root, "--root", place)
            data = "sub/data.json" if not place.endswith("sub") else "data.json"
            for file in (data, os.path.join(place, data), os.path.join(place, data).replace("\\", "/")):
                before = get(os.path.join(root, "sub/data.json"))
                got = s.call("query", file=file, expression=".a | length")
                check(f"query {file} in {place}", got[0] is False and got[1].strip().isdigit(), got)
                failed, text = s.call("edit", file=file, expression=".a += 1")
                check(f"edit {file} in {place}", not failed and get(os.path.join(root, "sub/data.json")) != before, text)
            for file in ("../root2/secret.yaml", "../../root2/secret.yaml", "link.yaml", "junction/secret.yaml", "\\\\localhost\\C$\\Windows\\win.ini"):
                failed, text = s.call("query", file=file, expression=".")
                check(f"{file} is not in {place}", failed and SECRET not in text and "[fonts]" not in text, text)
            check(f"no temporary files in {place}", not [f for f in os.listdir(os.path.join(root, "sub")) if "inplace" in f])
            s.close()
    finally:
        subprocess.run(["subst", drive, "/d"], check=True)


def slow(s, root):
    """something that takes too long, call it again to get the rest"""
    put(os.path.join(root, "slow.yaml"), f"a: 1\nl: {list(range(3000))}\n")
    each = ".l as $l | (.l[] as $a ireduce (0; . + ($l[] as $b ireduce (0; . + ($l[] as $c ireduce (0; . + $a * $b * $c))))))"
    began = time.time()
    yield s.write({"jsonrpc": "2.0", "id": "slow", "method": "tools/call", "params": {
        "_meta": META, "name": "edit", "arguments": {"file": "slow.yaml", "expression": f".a = ({each})"}}})
    r = s.read()
    check("a slow call is stopped", r["id"] == "slow" and r["result"]["isError"] and "longer than 60 seconds" in r["result"]["content"][0]["text"], r)
    check("not before a minute", time.time() - began > 59, time.time() - began)
    check("a stopped call changes nothing", get(os.path.join(root, "slow.yaml")).startswith("a: 1\n"))
    check("the server goes on", s.call("query", file="slow.yaml", expression=".a") == (False, "1\n"))
    s.close()


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    binary = os.path.abspath(sys.argv[1])
    with tempfile.TemporaryDirectory() as tmp:
        tmp = os.path.realpath(tmp)
        root, outside = os.path.join(tmp, "root"), os.path.join(tmp, "root2")
        put(os.path.join(outside, "secret.yaml"), f"secret: {SECRET}\n")
        for path, text in {"app.yaml": APP, "sub/real.yaml": "b: 2\n", "sub/data.json": '{"a": [1, 2]}', "sub/noext": '{"a": [1, 2]}', "main.tf": "a = 1\n",
                           "env.properties": "a = ${SECRET}\n"}.items():
            put(os.path.join(root, path), text)
        for name, to in {"link.yaml": "../root2/secret.yaml", "folder": "../root2", "up": "..", "loop": "loop", "broken": "../root2/none.yaml",
                         "inside.yaml": "sub/real.yaml"}.items():
            link(to, os.path.join(root, name))
        if WINDOWS:
            _winapi.CreateJunction(outside, os.path.join(root, "junction"))
        else:
            os.mkfifo(os.path.join(root, "pipe"))
        late = slow(Server(binary, root), root)
        next(late)
        start(binary, root)
        old_versions(binary, root)
        s = Server(binary, root)
        new_version(s)
        bad_messages(s)
        tools(s, root)
        edits(s, root)
        like_inplace = same_as_inplace(s, root, binary)
        others = other_formats(s, root, binary)
        limits(s, root)
        escapes(s, root, outside)
        raced = [swapped(s, root, outside, folder) for folder in (False, True)]
        s.close()
        if WINDOWS:
            other_disks(binary, root)
        next(late, None)
    print(f"edit and -i: {like_inplace} {others}")
    print(f"swapped links: {raced}")
    print(f"{count[0]} checks right, {count[1]} wrong")
    sys.exit(count[1] > 0)


if __name__ == "__main__":
    main()
