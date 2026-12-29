# Tab completion

uq can complete its flags, the names of formats and other values, and files. zsh, fish and PowerShell also show what each flag does.

With Homebrew it is already there for zsh and fish, and for bash with the formula `bash-completion@2`. Homebrew's docs say [how to turn on completion](https://docs.brew.sh/Shell-Completion) if you don't have it for other commands yet.

For all others `uq completion` prints a script. It asks the installed uq what fits, so it stays right after an update.

## zsh

In `~/.zshrc`, below the line with `compinit`:

```zsh
eval "$(uq completion zsh)"
```

If you have no line with `compinit`, put `autoload -U compinit; compinit` above it.

## bash

In `~/.bashrc`, on a Mac in `~/.bash_profile`:

```bash
eval "$(uq completion bash)"
```

## fish

Run this once:

```fish
uq completion fish > ~/.config/fish/completions/uq.fish
```

## PowerShell

In the file that `$PROFILE` names:

```powershell
uq completion powershell | Out-String | Invoke-Expression
```

Windows PowerShell 5 completes nothing after a single dash like `-o`, but `--output-format` works. PowerShell 7 completes both.
