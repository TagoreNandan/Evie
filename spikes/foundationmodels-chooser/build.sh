#!/bin/bash
# Builds the standalone spike CLI. Command Line Tools are enough (no @Generable macro is used).
set -euo pipefail
cd "$(dirname "$0")"
swiftc -O -parse-as-library Chooser.swift -o chooser
echo "BUILT $(pwd)/chooser"
