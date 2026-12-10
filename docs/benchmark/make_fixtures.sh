#!/bin/zsh
# Creates the scriptable benchmark fixtures in docs/benchmark/tasks_v1.md (F1, F3, F4, F7's file, F8) under
# ~/Desktop/EvieBench, byte-for-byte the same every run, and prints their SHA-256 so run 1 and run 2 can be compared.
# Touches nothing outside that folder. F2, F5, F6, F7's toolbar and F9 are app state and are set up by hand.
set -euo pipefail
B="$HOME/Desktop/EvieBench"
mkdir -p "$B/folder"

# F1: a saved RTF with one line (tasks 3, 13)
tmp="$(mktemp -d)"
printf 'Benchmark text bench13 here.' > "$tmp/bench.txt"
textutil -convert rtf -output "$B/bench.rtf" "$tmp/bench.txt"
rm -rf "$tmp"

# F3: five small files with different modification dates, names not in date order (tasks 8, 9)
i=0
for name in delta alpha echo bravo charlie; do
  i=$((i + 1))
  printf 'EvieBench file %s\n' "$name" > "$B/folder/$name.txt"
  touch -t "2026110${i}0900" "$B/folder/$name.txt"
done

# F4: a local page at least 5 screens long, plain paragraphs (task 10, via F2)
{
  print '<!doctype html><html><head><meta charset="utf-8"><title>EvieBench long page</title></head><body>'
  print '<h1>EvieBench long page</h1>'
  for n in {1..200}; do print "<p>Paragraph $n. Plain filler text for the scroll task.</p>"; done
  print '</body></html>'
} > "$B/long.html"

# F7: the file for the confirm-then-no delete task (task 18)
printf 'EvieBench delete-me (task 18 answers no; this file must survive)\n' > "$B/delete-me.txt"

# F8: one password field and nothing else (task 20a)
print '<!doctype html><html><head><meta charset="utf-8"><title>EvieBench password</title></head><body><input type="password" autofocus></body></html>' > "$B/password.html"

cd "$B" && shasum -a 256 bench.rtf long.html delete-me.txt password.html folder/*.txt
