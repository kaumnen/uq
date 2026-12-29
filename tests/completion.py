#!/usr/bin/env python3
"""Press tab in real shells: completion.py BINARY [--all] [SHELL...]

SHELL is a name or a path, by default all that are installed. With --all a missing one is an error."""
import json, os, re, select, shlex, shutil, subprocess, sys, tempfile, time

SHELLS = ["bash", "zsh", "fish", "pwsh"] if os.name != "nt" else ["pwsh", "powershell"]
FILES = ["compose.yaml", "query.uq", "two words.yml", "charts/values.yaml"]
# what is typed after uq, and the only word that fits
ONE = [
    ("--outp", "--output-format"), ("--header-pre", "--header-preprocess=false"), ("-o nes", "nestedtext"), ("-ishel", None),
    ("--output-format=nes", "--output-format=nestedtext"), ("--output-format nes", "nestedtext"), ("-onest", "-onestedtext"),
    ("-io she", "shell"), ("-p she", None), ("-f ex", "extract"), ("--front-matter=pro", "--front-matter=process"),
    ("--unwrap-scalar=f", "--unwrap-scalar=false"), ("-r=f", "-r=false"), ("eval", "eval-all"), ("-n eval", "eval-all"),
    ("-s x eval", "eval-all"), (". eval", None), ("-- eval", None), ("compos", "compose.yaml"), (".a compos", "compose.yaml"),
    ("-i '.a = \"b c\"' compos", "compose.yaml"), ("-o json compos", "compose.yaml"), ("eval-all . query.uq compos", "compose.yaml"),
    ("-- compos", "compose.yaml"), (". two", "two words.yml"), (". cha", "charts/"), (". charts/v", "charts/values.yaml"),
    ("--from-file que", "query.uq"), ("--from-file=que", "--from-file=query.uq"), ("completion fi", "fish"), ("mcp --re", "--read-only"),
    ("mcp --root cha", "charts/"), ("mcp --root que", None),
]
# some of many words, and some that may not be there
MANY = [
    ("", ["eval-all", "completion", "compose.yaml", "query.uq"], ["--indent"]), ("comp", ["completion", "compose.yaml"], ["eval-all"]),
    ("-", ["-i", "-o", "--inplace", "--xml-strict-mode"], ["compose.yaml"]), ("--lua", ["--lua-prefix", "--lua-globals"], ["--indent"]),
    ("-o js", ["json", "jsonc"], ["yaml", "compose.yaml"]), ("-o ", ["yaml", "shell"], ["compose.yaml"]),
    ("--output-format=js", ["json", "jsonc"], ["yaml"]), ("--csv-auto-parse=", ["true", "false"], ["yaml"]),
    (". ", ["compose.yaml", "query.uq"], ["eval-all", "mcp"]),
]


class Terminal:
    """bash and zsh only complete in a terminal"""

    def __init__(self, shell, setup, cwd, env):
        import fcntl, pty, struct, termios
        pid, self.fd = pty.fork()
        if pid == 0:
            os.chdir(cwd)
            os.execve(shell[0], shell, env)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 200, 200, 0, 0))
        self.send(setup + "\nshow() { printf 'S''TART'; printf '<%s>' \"$@\"; echo; }\n")
        self.ask("")

    def send(self, text):
        os.write(self.fd, text.encode())

    def read(self, done, seconds):
        """what is on the screen as soon as `done` likes it"""
        out, text, end = b"", "", time.time() + seconds
        while not done(text) and select.select([self.fd], [], [], max(0, end - time.time()))[0]:
            out += os.read(self.fd, 65536)
            text = re.sub(r"\x1b\[[?>=]?[\d;]*[a-zA-Z]|\x1b[=>]|\x1b\][^\x07]*\x07|\x07", "", out.decode(errors="replace"))
        return text

    def ask(self, keys):
        self.send(keys + "echo DO''NE\n")
        text = self.read(lambda t: "DONE\r" in t, 20)
        if "DONE\r" not in text:
            sys.exit(f"no answer to {keys!r}: {text!r}")
        return text

    def one(self, typed):
        out = self.ask(f"show {typed}\t\n")
        return re.findall("<([^>]*)>", out.split("START")[-1].split("\n")[0])

    def many(self, typed, some):
        self.send(f"show {typed}\t")
        # the list is below the line
        found = lambda t: set(t.split("\n", 1)[-1].split()) if "\n" in t else set()
        text = self.read(lambda t: found(t) >= set(some), 5)
        self.ask("\x15")
        return found(text)


def words(typed):
    """the finished words, and the one at the cursor"""
    done = shlex.split(typed + "|")
    return done[:-1], done[-1][:-1]


def in_terminal(t, name, bad, old=False):
    for typed, want in ONE:
        if old and not want:
            continue  # bash 3 has no compopt, it offers files
        before, word = words(typed)
        got = t.one(typed)
        # zsh takes the slash away when the line ends there
        if [x.rstrip("/") for x in got] != before + [(want or word).rstrip("/")]:
            bad(name, typed, want, got[len(before):])
    for typed, some, none in MANY:
        got = t.many(typed, some)
        if not got >= set(some) or got & set(none):
            bad(name, typed, some, sorted(got))


def compare(name, answers, bad):
    """for shells that say what they would offer"""
    # Windows PowerShell 5 doesn't ask for words that start with a single dash
    silent = lambda typed: name == "powershell" and re.fullmatch("-([^-].*)?", typed.split(" ")[-1])
    for (typed, want), got in zip(ONE, answers):
        if silent(typed) or (want is None and name.startswith("p")):
            continue  # PowerShell offers files by itself when there is nothing
        if got != ([want] if want else []):
            bad(name, typed, want, got)
    for (typed, some, none), got in zip(MANY, answers[len(ONE):]):
        if silent(typed):
            continue
        full = [f"{typed.split('=')[0]}={x}" if "=" in typed else x for x in some]
        if not set(got) >= set(full) or set(got) & set(none):
            bad(name, typed, some, got)


def fish(shell, cwd, env, script):
    os.makedirs(f"{env['HOME']}/.config/fish/completions")
    with open(f"{env['HOME']}/.config/fish/completions/uq.fish", "wb") as f:
        f.write(script)
    code = "".join(f"complete -C {shlex.quote('uq ' + c[0])}; echo ==\n" for c in ONE + MANY)
    p = subprocess.run([shell, "-c", code], cwd=cwd, env=env, stdout=subprocess.PIPE, timeout=60, check=True)
    return [[l.split("\t")[0] for l in part.split("\n") if l] for part in p.stdout.decode().split("==\n")]


def powershell(shell, cwd, env, script):
    code = """
$ErrorActionPreference = 'Stop'
uq completion powershell | Out-String | Invoke-Expression
$all = foreach ($line in (Get-Content -Raw lines.json | ConvertFrom-Json)) {
    $found = [System.Management.Automation.CommandCompletion]::CompleteInput($line, $line.Length, $null).CompletionMatches
    , @($found | ForEach-Object { $_.CompletionText })
}
ConvertTo-Json -Compress -Depth 5 @($all)
"""
    with open(f"{cwd}/lines.json", "w") as f:
        json.dump(["uq " + c[0] for c in ONE + MANY], f)
    p = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", code], cwd=cwd, env=env, stdout=subprocess.PIPE, timeout=120, check=True)
    os.remove(f"{cwd}/lines.json")
    out = []
    for found in json.loads(p.stdout):
        plain = [re.sub(r"^(--?[\w-]+=)?\.[/\\]", r"\1", x.strip("'")).replace("\\", "/") for x in found or []]
        out.append([x + "/" if x == "charts" else x for x in plain])
    return out


def main():
    args = [a for a in sys.argv[1:] if a != "--all"]
    if not args:
        sys.exit(__doc__)
    binary, wrong = os.path.abspath(args[0]), []

    def bad(*what):
        wrong.append(what)
        print("%s: uq %s\n  want %s\n  got  %s" % what)

    for shell in args[1:] or SHELLS:
        path = shutil.which(shell)
        if not path:
            print(f"{shell}: not installed")
            wrong += ["missing"] if "--all" in sys.argv else []
            continue
        kind, start = os.path.basename(path).lower().removesuffix(".exe"), time.time()
        with tempfile.TemporaryDirectory() as tmp:
            home, cwd, bin = f"{tmp}/home", f"{tmp}/work", f"{tmp}/bin"
            for name in FILES:
                os.makedirs(os.path.dirname(f"{cwd}/{name}"), exist_ok=True)
                open(f"{cwd}/{name}", "w").close()
            os.mkdir(home)
            os.mkdir(bin)
            shutil.copy(binary, f"{bin}/uq{'.exe' if os.name == 'nt' else ''}")
            env = {**os.environ, "HOME": home, "PATH": bin + os.pathsep + os.environ["PATH"], "TERM": "xterm", "PS1": "> ", "ZDOTDIR": home,
                   "XDG_CONFIG_HOME": f"{home}/.config", "XDG_DATA_HOME": f"{home}/.data", "XDG_CACHE_HOME": f"{home}/.cache"}
            script = subprocess.run([binary, "completion", kind], stdout=subprocess.PIPE, check=True).stdout
            if kind == "bash":
                setup = "bind 'set show-all-if-ambiguous on'; bind 'set completion-query-items 0'; bind 'set page-completions off'\n"
                setup += "eval \"$(uq completion bash)\"; complete -o default -F _uq show"
                old = subprocess.run([path, "-c", "echo $BASH_VERSINFO"], stdout=subprocess.PIPE, check=True).stdout < b"4"
                in_terminal(Terminal([path, "--norc", "--noprofile", "-i"], setup, cwd, env), shell, bad, old)
            elif kind == "zsh":
                setup = "PS1='> '; LISTMAX=0; unsetopt list_ambiguous; autoload -Uz compinit; compinit -D -u; "
                in_terminal(Terminal([path, "-f", "-i"], setup + 'eval "$(uq completion zsh)"; compdef _uq show', cwd, env), shell, bad)
                with open(f"{home}/_uq", "wb") as f:
                    f.write(script)
                t = Terminal([path, "-f", "-i"], f"fpath=({home} $fpath); {setup} compdef _uq show", cwd, env)
                in_terminal(t, f"{shell} with $fpath", bad)
            else:
                compare(kind, (fish if kind == "fish" else powershell)(path, cwd, env, script), bad)
        print(f"{shell}: {len(ONE) + len(MANY)} cases, {time.time() - start:.1f} s")
    print(f"{len(wrong)} wrong")
    sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
