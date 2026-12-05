#!/bin/bash
# FoundationModels chooser spike (week 1 task 7). Run from anywhere; you set up each app state when asked.
# Reads the screen read-only (no clicks, no keys); calls only Apple's on-device model; writes to ./out/.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
cd "$HERE" && ./build.sh >/dev/null
echo "== availability"; ./chooser availability
./chooser availability | grep -q '"available":"true"' || { echo "Model not available: see the reason above."; exit 1; }

echo; read -r -p "Open Photo Booth (camera view showing), then press Return... "
(cd "$REPO" && python3 spikes/foundationmodels-chooser/export_candidates.py com.apple.PhotoBooth photobooth)
echo; read -r -p "In TextEdit: new document, type a word, press Cmd+W so the save sheet (Delete/Cancel/Save) shows, then press Return... "
(cd "$REPO" && python3 spikes/foundationmodels-chooser/export_candidates.py com.apple.TextEdit textedit_sheet)

echo; echo "== eval (each decision = fresh session; first call includes model warm-up)"
./chooser eval cases/real.json | tee out/results.jsonl
