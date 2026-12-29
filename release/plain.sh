#!/bin/sh
# Takes `uq mcp` out of the source, WebAssembly can't start processes.
set -eu
cd "$(dirname "$0")/.."
rm -r src/mcp
cp release/plain.blood src/start.blood
grep -v '^  uq mcp ' src/help.blood > help.tmp
mv help.tmp src/help.blood
