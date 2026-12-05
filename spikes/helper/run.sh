#!/bin/bash
# Launch the signed spike through LaunchServices (so it is its own responsible process) and print its output.
#   ./run.sh status | ./run.sh tap 15 | ./run.sh hotkey 20
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p out
log="out/$1-$(date +%H%M%S).txt"
open -n -W --stdout "$log" --stderr "$log" build/EvieHelperSpike.app --args "$@"
cat "$log"
