#!/usr/bin/env python3
"""Print src/query/zone_table.blood from IANA's time zones, the newest or VERSION. Needs make and a C compiler.

zones.py [VERSION] > src/query/zone_table.blood
zones.py --new    only say whether there is a newer version"""
import io, os, re, struct, subprocess, sys, tarfile, tempfile, urllib.request

IANA = "https://data.iana.org/time-zones"
TABLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "query", "zone_table.blood")
# each zone with its own history, as Go and Ubuntu do it
MAKE = ["make", "-s", "DATAFORM=main", "PACKRATDATA=backzone", "PACKRATLIST=zone.tab", "zic", "main.zi"]
START = -1_500_000  # hours, before all changes


def get(path):
    with urllib.request.urlopen(f"{IANA}/{path}", timeout=60) as r:
        return r.read()


def compiled(version):
    """name: zoneinfo file"""
    with tempfile.TemporaryDirectory() as tmp:
        # zic of the same version, the one in macOS is from 2022 and gets some zones wrong
        for part in ("tzcode", "tzdata"):
            with tarfile.open(fileobj=io.BytesIO(get(f"releases/{part}{version}.tar.gz"))) as t:
                t.extractall(tmp, filter="data")
        subprocess.run(MAKE, cwd=tmp, check=True, stdout=sys.stderr)
        subprocess.run(["./zic", "-b", "slim", "-d", "out", "main.zi"], cwd=tmp, check=True)
        out, found = os.path.join(tmp, "out"), {}
        for folder, _, names in os.walk(out):
            for name in names:
                path = os.path.join(folder, name)
                with open(path, "rb") as f:
                    found[os.path.relpath(path, out).replace(os.sep, "/")] = f.read()
        return found


def parse(b):
    """kinds, changes and rule of a zoneinfo file"""
    def counts(at):
        assert b[at:at + 4] == b"TZif"
        return struct.unpack_from(">6I", b, at + 20)

    utc, std, leap, change, kind, char = counts(0)
    at = 44 + change * 5 + kind * 6 + char + leap * 8 + std + utc
    utc, std, leap, change, kind, char = counts(at)
    assert not leap
    at += 44
    times = struct.unpack_from(f">{change}q", b, at)
    which = b[at + change * 8:at + change * 9]
    at += change * 9
    names = b[at + kind * 6:at + kind * 6 + char]
    kinds = [(names[n:names.index(b"\0", n)].decode(), offset, bool(summer))
             for offset, summer, n in (struct.unpack_from(">iBB", b, at + i * 6) for i in range(kind))]
    rule = b[at + kind * 6 + char + std + utc:].decode()
    assert rule[0] == rule[-1] == "\n"
    return kinds, list(zip(times, which)), rule[1:-1]


def number(v):
    """5 bits for each letter, low bits first: `0` to `O` end a number, `]` to `|` go on"""
    s = ""
    while v >= 32:
        s += chr(ord("]") + (v & 31))
        v >>= 5
    return s + chr(ord("0") + v)


def pack(kinds, changes, rule):
    out, hour, last, before = "", START, 0, 0
    for at, kind in changes:
        new, rest = divmod(at, 3600)
        assert new >= hour
        out += number((new - hour) * 4 + (rest > 0) * 2 + (kind != before))
        out += number(rest) if rest else ""
        out += number(kind) if kind != before else ""
        hour, last, before = new, kind, last
    assert all(re.fullmatch(r"[\w+-]+", name, re.A) for name, _, _ in kinds) and re.fullmatch(r"[\w+<>,./:-]+", rule, re.A)
    return f"{rule} {','.join(f'{name}{"*" if summer else "="}{offset}' for name, offset, summer in kinds)} {out}".rstrip()


def unpack(line):
    rule, kinds, *out = line.split(" ")
    at, text = 0, "".join(out)

    def read():
        nonlocal at
        v = shift = 0
        while text[at] >= "]":
            v |= (ord(text[at]) - ord("]")) << shift
            at, shift = at + 1, shift + 5
        at += 1
        return v | (ord(text[at - 1]) - ord("0")) << shift

    changes, hour, last, before = [], START, 0, 0
    while at < len(text):
        v = read()
        hour += v >> 2
        rest = read() if v & 2 else 0
        kind = read() if v & 1 else before
        changes.append((hour * 3600 + rest, kind))
        last, before = kind, last
    return [(m[1], int(m[3]), m[2] == "*") for m in (re.fullmatch(r"(.+)([=*])(-?\d+)", k) for k in kinds.split(","))], changes, rule


def main():
    newest = get("tzdb/version").decode().strip()
    if sys.argv[1:] == ["--new"]:
        with open(TABLE, encoding="utf-8") as f:
            ours = re.search(r"tz database (\w+)", f.read())[1]
        print(f"time zones are from {ours}" + ("" if ours == newest else f", {newest} is out: python3 tests/zones.py > src/query/zone_table.blood"))
        sys.exit(ours != newest)
    if len(sys.argv) > 2 or sys.argv[1:] and not re.fullmatch(r"\d{4}[a-z]+", sys.argv[1]):
        sys.exit(__doc__)
    version = (sys.argv[1:] or [newest])[0]
    lines, first = [], {}
    for name, data in sorted(compiled(version).items()):
        assert re.fullmatch(r"[\w+/-]+", name, re.A)
        zone = parse(data)
        line = pack(*zone)
        assert unpack(line) == zone, name
        lines.append(f"{name}={first[line]}" if line in first else f"{name} {line}")
        first.setdefault(line, name)
    print(f'''/// Time zones from the tz database {version}, which is in the public domain. Printed by tests/zones.py, not for editing.
namespace uq

/// A line for each zone: its name, the rule for the time after the last change, then what it can be, `=` before the seconds
/// east of UTC or `*` in summer. Or `name=other`.
/// Last are the changes, in numbers like those in `RE_SETS`: 4 times the hours since the one before, plus 2 when the seconds
/// after the full hour follow, plus 1 when the index of what it is now follows. Without that it is what it was before the last one.
priv const ZONE_TABLE: str = """''')
    print("".join(f"    {line}\n" for line in lines) + '    """')


if __name__ == "__main__":
    main()
