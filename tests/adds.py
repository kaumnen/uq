"""Builds a uq in which reading adds what is not there, as in yq. What is different only in the real one is different on purpose."""
import functools, glob, hashlib, os, shutil, subprocess, sys, tempfile
from fetch import CACHE

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = ".exe" if os.name == "nt" else ""
OFF, ON = "const READING_ADDS: bool = false", "const READING_ADDS: bool = true"


@functools.cache
def binary():
    files = [os.path.join(ROOT, "package.blood"), *sorted(glob.glob(os.path.join(ROOT, "src", "**", "*.blood"), recursive=True))]
    key = hashlib.sha256()
    for f in files:
        with open(f, "rb") as b:
            key.update(f.encode() + b.read())
    out = os.path.join(CACHE, f"uq-adds-{key.hexdigest()[:16]}" + EXE)
    if os.path.exists(out):
        return out
    blood = shutil.which("blood") or os.path.expanduser("~/.blood/bin/blood")
    with tempfile.TemporaryDirectory() as tmp:
        for f in files:
            to = os.path.join(tmp, os.path.relpath(f, ROOT))
            os.makedirs(os.path.dirname(to), exist_ok=True)
            with open(f, encoding="utf-8", newline="") as b:
                text = b.read()
            if os.path.basename(f) == "loose.blood":
                assert text.count(OFF) == 1
                text = text.replace(OFF, ON)
            with open(to, "w", encoding="utf-8", newline="") as b:
                b.write(text)
        new = os.path.join(tmp, "uq-new" + EXE)
        r = subprocess.run([blood, "build", "uq.main", "-o", new], cwd=tmp, capture_output=True, text=True)
        if r.returncode:
            sys.exit(r.stdout + r.stderr)
        for old in glob.glob(os.path.join(CACHE, "uq-adds-*")):
            os.remove(old)
        shutil.move(new, out)
    return out
