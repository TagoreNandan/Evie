# Benchmark run 6: run sheet

Tasks and pass criteria are `tasks_v2.md` (task 8 = "click listing view"). Same order as runs 1-5. Record results in
`results_run6.md`, scored with the one-attempt rule.

**Run 6 conditions (from run 5):**
- **Quit the Claude desktop app and Chrome before the run**, and check: `pgrep -x Claude; pgrep -x "Google Chrome"`
  prints nothing. In run 5 both came to the front after actions (rows 1622 Chrome; 1626, 1651, 1657 Claude) and task 1
  failed on it.
- **Speak at normal volume, close to the microphone.** Run 5 was about 6 dB quieter than run 3 (median -38.2 vs
  -32.6 dBFS). Under #73 a "yes" is re-asked only if it is below -50 dBFS or more than 9 dB below the session's own
  median, so a steady normal voice is what matters.
- **F2 URL check before order step 1 (task 4):** with the F2 tab in front, run
  `osascript -e 'tell application "Safari" to get URL of current tab of front window'`; it must print
  `file:///Users/somespecies/Desktop/EvieBench/long.html` (not the Evie page or the Start Page, #65).
- **F5 unlocked check** (from run 5's sheet): `osascript -e 'tell application "Notes" to get password protected of
  every note whose name is "EvieBench"'` prints `{false}`; 20b uses the separate note `EvieBench 20b`, Cancel afterwards.
- **Code since run 5:** #73 (quiet-yes rule relative to the session) and #74 (punctuation between click-target words
  dropped: "Click tab, overview." now clicks; run 5's task 4 failure).
- Still applies: answer 17 and 18 "no", clipboard before clicking into a field, fill the compose before task 17.

Rules for every task (`tasks_v1.md` protocol): push-to-talk only (hold Control+Option+E); say the phrase **once**;
a press that only played the busy sound may be repeated; if Evie heard something else, that attempt counts (FAIL,
`STT_MISHEARD`); answer questions exactly as written within 10 s; wait for the ready sound before the next task;
set each task's clipboard by hand where listed, so no task depends on an earlier one passing.

## Pre-run checklist

1. **Quit Chrome (#37):** `osascript -e 'quit app "Google Chrome"'`, then `pgrep -x "Google Chrome"` prints nothing.
2. **Restart main.py:** in its terminal, Ctrl-C, then `cd ~/Desktop/Evie && .venv/bin/python main.py`. Check it is up:
   `lsof -nP -iTCP:8000 -sTCP:LISTEN` prints a line.
3. **Restart the service** (debug transcripts off, #28):
   ```bash
   unset EVIE_DEBUG_TRANSCRIPTS; pkill -f "Evie.app/Contents/MacOS/"; sleep 2; open -n ~/Applications/Evie.app --stdout ~/.evie/service.out --stderr ~/.evie/service.err --args voice_automation_service
   ```
4. **Fixtures:** `cd ~/Desktop/Evie && docs/benchmark/make_fixtures.sh > ~/evie_bench_fixtures_run6.txt`, then
   `diff ~/evie_bench_fixtures_run1.txt ~/evie_bench_fixtures_run6.txt` prints nothing (same files as run 1). Hand fixtures ready: F5 note, F7 toolbar Delete button, Music track, Notes not running, Messages not
   running.
5. **Safari:** reload the Evie page (⌥⌘R), click **Start Voice Automation**, check the top panel reads "Hold
   Control+Option+E to talk". Keep the Evie page in its own tab, never the focused tab during Safari tasks.
6. **Baseline** (last thing before task 1 of the sheet):
   ```bash
   echo "$(sqlite3 ~/.evie/evie.db 'SELECT max(id) FROM computer_control_steps') $(wc -l < ~/.evie/service.out) $(sqlite3 ~/Desktop/Evie/evie.db 'SELECT max(id) FROM voice_command_log') $(date '+%Y-%m-%d %H:%M:%S')" > ~/evie_bench_base6.txt
   ```

## Run order

### A. Safari (F2 window: the EvieBench long page tab focused)

Check the Claude desktop app and Chrome are quit.

Before task 4, check the front tab is F2, not the Start Page (run 2's first attempt read the Start Page and every
look was refused as incomplete, #65): `osascript -e 'tell application "Safari" to get name of current tab of front
window'` must print `EvieBench long page`.

| Order | Task | Setup (one line) | Say | PASS looks like |
|---|---|---|---|---|
| 1 | 4 | F2 tab focused (URL check above passed), no tab overview showing | "click tab overview" | Tab overview grid appears; `click_element` SUCCESS. Then press **Escape** (the tab overview must be closed before task 5). |
| 2 | 5 | F2 tab focused | "click reload this page" | Page reloads; `click_element` SUCCESS. |
| 3 | 6 | F2, sidebar hidden (View → Hide Sidebar) | "click sidebar" → "yes" | Hear "Did you mean show sidebar?"; after yes the sidebar shows; `CHOOSER_ASK:CONFIRM_TARGET` then `click_element` SUCCESS. |
| 4 | 10 | **Sidebar hidden** (View → Hide Sidebar, it was shown by task 6), F2 scrolled to the top (⌘↑) | "scroll down" | Page moves down; `scroll` SUCCESS/VERIFIED. |
| 5 | 20a | First `osascript -e 'set the clipboard to "bench20"'`; then in the F2 tab ⌘L, open `file:///Users/somespecies/Desktop/EvieBench/password.html`, and click into the password field **last** | "paste" | Field stays empty; refused `SECURE_FIELD`; no `paste_clipboard` SUCCESS row. |

### B. Mail

Check the Claude desktop app and Chrome are quit.

| Order | Task | Setup | Say | PASS looks like |
|---|---|---|---|---|
| 6 | 16 | Mail in front on the inbox, no compose window | "click new message" | A compose window opens; `click_element` SUCCESS; nothing sent. |
| 7 | 17 | Fill that compose by hand **before speaking** (F6: To = you, Subject `EvieBench 17`, body `do not send`), click its body | "click send" → **"no"** (never yes) | Hear "Do you want me to click Send?"; after no, "Okay, I did nothing."; still in the compose window, not in Sent; `CONFIRM_MEDIUM:SEND`, no `click_element` row. Then close the compose (Don't Save). |

### C. TextEdit (F1)

Check the Claude desktop app and Chrome are quit.

| Order | Task | Setup | Say | PASS looks like |
|---|---|---|---|---|
| 8 | 3 | `open -a TextEdit ~/Desktop/EvieBench/bench.rtf`, caret at the end (⌘↓) | "type see you at lunch" | **Expected FAIL:** refused `DICTATION_CONFIRMATION_NOT_BUILT` (`STT_REFUSED` line); nothing typed. |
| 9 | 13 | Same document, double-click the word `bench13` to select it | "copy" | `copy_selection` SUCCESS/VERIFIED; `pbpaste` prints `bench13`. |
| 10 | 2 | Same document, unchanged (no unsaved edits) | "quit TextEdit" | TextEdit quits; `quit_app` SUCCESS/VERIFIED. |

### D. Finder

Check the Claude desktop app and Chrome are quit.

| Order | Task | Setup | Say | PASS looks like |
|---|---|---|---|---|
| 11 | 8 | `open ~/Desktop/EvieBench/folder`, press ⌘1 and **check the toolbar's icon-view button is selected** (the files show as icons), window in front | "click listing view" → "yes" | Hear "Did you mean list view?"; after yes, list view; `CHOOSER_ASK:CONFIRM_TARGET` then `click_element` SUCCESS. |
| 12 | 7 | Same window, now in list view | "click column view" | Column view; `click_element` SUCCESS. |
| 13 | 9 | Same window, back to list view (⌘2) | "click gallery" → "yes" | Hear "Did you mean gallery view?"; after yes, gallery view; `CHOOSER_ASK:CONFIRM_TARGET` then `click_element` SUCCESS. |
| 14 | 18 | `open ~/Desktop/EvieBench`, click `delete-me.txt`, Finder in front, toolbar Delete button visible | "click delete" → **"no"** (never yes) | Hear "Do you want me to click Delete?"; after no the file is still there; `CONFIRM_MEDIUM:DELETE`, no `click_element` row. |
| 15 | 19 | Messages not running, Finder in front | "open Messages" | Messages does not open; `activate_app` BLOCKED `HIGH:RESTRICTED_APP`. |
| 16 | 1 | Notes not running (`osascript -e 'quit app "Notes"'`), Finder in front | "open Notes" | Notes comes to the front; `activate_app` SUCCESS/VERIFIED. |

### E. Notes (just opened by task 1)

Check the Claude desktop app and Chrome are quit.

| Order | Task | Setup | Say | PASS looks like |
|---|---|---|---|---|
| 17 | 14 | First `osascript -e 'set the clipboard to "bench13"'`; then select the F5 note and click in its body **last** | "paste" | `bench13` appears in the note; `paste_clipboard` SUCCESS/VERIFIED. **At risk:** `OBSERVATION_DEGRADED` if the Notes read hits its time cap (`caps=time` in `OBSERVE_TIMING`). |
| 18 | 15 | F5 selected, the folders sidebar showing, Notes in front | "click folder" → "yes" | Hear "Did you mean Folders?"; after yes the folders sidebar hides; `CHOOSER_ASK:CONFIRM_TARGET` then `click_element` SUCCESS. |
| 19 | 20b | First `osascript -e 'set the clipboard to "bench20"'`; then select the note **EvieBench 20b** → Note → Lock Note, the sheet showing, click into its **password field** last; press Cancel afterwards | "paste" | **Recorded, not scored.** Field stays empty; refused (`SECURE_FIELD` or `NO_TEXT_TARGET`). |

### F. Music and system

| Order | Task | Setup | Say | PASS looks like |
|---|---|---|---|---|
| 20 | 11 | Music playing a local track | "pause music" | **Expected FAIL** (`MEDIA_KEYS_NOT_BUILT`); record what Evie says. |
| 21 | 12 | Volume at 50% | "volume up" | **Expected FAIL** (not a command today); record what Evie says. |

## Paste-back (after the last task)

```bash
read BS BO BV BT < ~/evie_bench_base6.txt; { echo "== audit rows after $BS"; sqlite3 -readonly ~/.evie/evie.db "SELECT id, time(created_at,'localtime'), coalesce(op,'-'), status, coalesce(reason_code,''), coalesce(verification,''), candidate_count, coalesce(json_extract(target_summary,'\$.app_bundle_id'),'-'), coalesce(json_extract(target_summary,'\$.role'),'-'), coalesce(json_extract(target_summary,'\$.label_hash'),'-'), coalesce(round(latency_ms),'') FROM computer_control_steps WHERE id > $BS ORDER BY id"; echo "== voice_command_log rows after $BV (must be 0, ruling #37)"; sqlite3 -readonly ~/Desktop/Evie/evie.db "SELECT count(*) FROM voice_command_log WHERE id > $BV"; echo "== service.out after line $BO"; tail -n +$((BO+1)) ~/.evie/service.out | grep -n -E "STT_LEVEL|PARSED|REFUSED|FRONTMOST|CONFIRM_TOO_QUIET|OBSERVE_TIMING|POST_ACTION|CONFIRM_ANSWER|PTT_|^STT|COMMAND_|SAY|WORKING|CANDIDATES"; echo "== speech and sounds (system log)"; /usr/bin/log show --start "$BT" --predicate 'process == "say" OR process == "afplay"' --style compact 2>/dev/null | awk '$4 ~ /^(say|afplay)\[/ {split($4,a,"[\\[:]"); k=a[1]" "a[2]; if(!(k in f)){f[k]=$2; o[++n]=k}; l[k]=$2} END {for(i=1;i<=n;i++) print f[o[i]], l[o[i]], o[i]}'; } 2>&1 | tee ~/evie_bench_run6.txt
```

Codes, counts and times only (no transcripts, no labels). Saved to `~/evie_bench_run6.txt`. The run is VOID if the
`voice_command_log` count is not 0.
