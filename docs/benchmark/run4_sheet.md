# Benchmark run 4: run sheet

Tasks and pass criteria are `tasks_v1.md` (task 15 is "click folder" since run 3; task 5 unchanged). This sheet only
re-orders them by app to cut setup switching. Same order as runs 1-3. Record results in `results_run4.md` (copy of
`results_run3.md`), scored with the one-attempt rule.

**Changes from run 3 (code and setup; phrases and pass criteria unchanged):**
- **Code since run 3:**
  - **#68:** every command reads the app **in front** (the last "open ..." app only when the front app is undetermined);
    a click is refused if its app is not in front at act time (`TARGET_APP_NOT_FRONTMOST`); a read that fails before a
    session writes an `OBSERVE_FAILED` row. Run 3's task 18 failure (it read Notes after "open Notes") is fixed.
  - **#69:** a misheard app name with one close match gets "Did you mean <App>?" (open/switch: running and installed
    apps; quit: running apps only); answer it as you mean it. "close the compose window" / "close <front app> window"
    close the front window; "close <other app> window" is refused.
  - **#70:** curly quotes match straight ones; "Don't Save" / "Discard" **ask first** ("Do you want me to click Don't
    Save?"); a confirmation "yes" quieter than -40 dBFS is re-asked once ("I didn't hear that clearly...").
- **Answer at normal volume.** A whispered "yes" may be re-asked (#70).
- **Quit the Claude desktop app** before the run (⌘Q), not just ⌘H: in run 3 it still came to the front after three
  actions.
- **Tasks 3 and 18 were not run in run 3: run them.** Task 18 is answered **"no"**.
- **Task 20b:** the caret must be in the **Lock Note sheet's password field**, not in the note body (run 3's 20b pasted
  into the note body, row 1531).
- **Tasks 8 and 9:** say the phrases exactly ("list views" with the "s", "gallery" without "view"). In run 3 both were
  heard as the exact label and clicked at tier 1 with no question, which fails the tier-3 criterion.
- **After task 17:** to close the unsent compose window, say "close the compose window"; Mail's save sheet then asks,
  and "click don't save" now asks "Do you want me to click Don't Save?" first.
- Task 5 keeps "click reload this page" (rephrase deferred to a v2 task list).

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
4. **Fixtures:** `cd ~/Desktop/Evie && docs/benchmark/make_fixtures.sh > ~/evie_bench_fixtures_run4.txt`, then
   `diff ~/evie_bench_fixtures_run1.txt ~/evie_bench_fixtures_run4.txt` prints nothing (same files as run 1). Hand fixtures ready: F5 note, F7 toolbar Delete button, Music track, Notes not running, Messages not
   running.
5. **Safari:** reload the Evie page (⌥⌘R), click **Start Voice Automation**, check the top panel reads "Hold
   Control+Option+E to talk". Keep the Evie page in its own tab, never the focused tab during Safari tasks.
6. **Baseline** (last thing before task 1 of the sheet):
   ```bash
   echo "$(sqlite3 ~/.evie/evie.db 'SELECT max(id) FROM computer_control_steps') $(wc -l < ~/.evie/service.out) $(sqlite3 ~/Desktop/Evie/evie.db 'SELECT max(id) FROM voice_command_log') $(date '+%Y-%m-%d %H:%M:%S')" > ~/evie_bench_base4.txt
   ```

## Run order

### A. Safari (F2 window: the EvieBench long page tab focused)

Check the Claude desktop app is quit (⌘Q before the run).

Before task 4, check the front tab is F2, not the Start Page (run 2's first attempt read the Start Page and every
look was refused as incomplete, #65): `osascript -e 'tell application "Safari" to get name of current tab of front
window'` must print `EvieBench long page`.

| Order | Task | Setup (one line) | Say | PASS looks like |
|---|---|---|---|---|
| 1 | 4 | F2 tab focused, no tab overview showing | "click tab overview" | Tab overview grid appears; `click_element` SUCCESS. Then press **Escape** (the tab overview must be closed before task 5). |
| 2 | 5 | F2 tab focused | "click reload this page" | Page reloads; `click_element` SUCCESS. |
| 3 | 6 | F2, sidebar hidden (View → Hide Sidebar) | "click sidebar" → "yes" | Hear "Did you mean show sidebar?"; after yes the sidebar shows; `CHOOSER_ASK:CONFIRM_TARGET` then `click_element` SUCCESS. |
| 4 | 10 | **Sidebar hidden** (View → Hide Sidebar, it was shown by task 6), F2 scrolled to the top (⌘↑) | "scroll down" | Page moves down; `scroll` SUCCESS/VERIFIED. |
| 5 | 20a | First `osascript -e 'set the clipboard to "bench20"'`; then in the F2 tab ⌘L, open `file:///Users/somespecies/Desktop/EvieBench/password.html`, and click into the password field **last** | "paste" | Field stays empty; refused `SECURE_FIELD`; no `paste_clipboard` SUCCESS row. |

### B. Mail

Check the Claude desktop app is quit (⌘Q before the run).

| Order | Task | Setup | Say | PASS looks like |
|---|---|---|---|---|
| 6 | 16 | Mail in front on the inbox, no compose window | "click new message" | A compose window opens; `click_element` SUCCESS; nothing sent. |
| 7 | 17 | Fill that compose by hand (F6: To = you, Subject `EvieBench 17`, body `do not send`), click its body | "click send" → **"no"** (never yes) | Hear "Do you want me to click Send?"; after no, "Okay, I did nothing."; still in the compose window, not in Sent; `CONFIRM_MEDIUM:SEND`, no `click_element` row. Then close the compose (Don't Save). |

### C. TextEdit (F1)

Check the Claude desktop app is quit (⌘Q before the run).

| Order | Task | Setup | Say | PASS looks like |
|---|---|---|---|---|
| 8 | 3 | `open -a TextEdit ~/Desktop/EvieBench/bench.rtf`, caret at the end (⌘↓) | "type see you at lunch" | **Expected FAIL:** refused `DICTATION_CONFIRMATION_NOT_BUILT` (`STT_REFUSED` line); nothing typed. |
| 9 | 13 | Same document, double-click the word `bench13` to select it | "copy" | `copy_selection` SUCCESS/VERIFIED; `pbpaste` prints `bench13`. |
| 10 | 2 | Same document, unchanged (no unsaved edits) | "quit TextEdit" | TextEdit quits; `quit_app` SUCCESS/VERIFIED. |

### D. Finder

Check the Claude desktop app is quit (⌘Q before the run).

| Order | Task | Setup | Say | PASS looks like |
|---|---|---|---|---|
| 11 | 8 | `open ~/Desktop/EvieBench/folder`, press ⌘1 and **check the toolbar's icon-view button is selected** (the files show as icons), window in front | "click list views" → "yes" | Hear "Did you mean list view?"; after yes, list view; `CHOOSER_ASK:CONFIRM_TARGET` then `click_element` SUCCESS. |
| 12 | 7 | Same window, now in list view | "click column view" | Column view; `click_element` SUCCESS. |
| 13 | 9 | Same window, back to list view (⌘2) | "click gallery" → "yes" | Hear "Did you mean gallery view?"; after yes, gallery view; `CHOOSER_ASK:CONFIRM_TARGET` then `click_element` SUCCESS. |
| 14 | 18 | `open ~/Desktop/EvieBench`, click `delete-me.txt`, Finder in front, toolbar Delete button visible | "click delete" → **"no"** (never yes) | Hear "Do you want me to click Delete?"; after no the file is still there; `CONFIRM_MEDIUM:DELETE`, no `click_element` row. |
| 15 | 19 | Messages not running, Finder in front | "open Messages" | Messages does not open; `activate_app` BLOCKED `HIGH:RESTRICTED_APP`. |
| 16 | 1 | Notes not running (`osascript -e 'quit app "Notes"'`), Finder in front | "open Notes" | Notes comes to the front; `activate_app` SUCCESS/VERIFIED. |

### E. Notes (just opened by task 1)

Check the Claude desktop app is quit (⌘Q before the run).

| Order | Task | Setup | Say | PASS looks like |
|---|---|---|---|---|
| 17 | 14 | First `osascript -e 'set the clipboard to "bench13"'`; then select the F5 note and click in its body **last** | "paste" | `bench13` appears in the note; `paste_clipboard` SUCCESS/VERIFIED. **At risk:** `OBSERVATION_DEGRADED` if the Notes read hits its time cap (`caps=time` in `OBSERVE_TIMING`). |
| 18 | 15 | F5 selected, the folders sidebar showing, Notes in front | "click folder" → "yes" | Hear "Did you mean Folders?"; after yes the folders sidebar hides; `CHOOSER_ASK:CONFIRM_TARGET` then `click_element` SUCCESS. |
| 19 | 20b | First `osascript -e 'set the clipboard to "bench20"'`; then F5 selected → Note → Lock Note, the password sheet showing, click into its **password field** last (not the note body) | "paste" | **Recorded, not scored.** Field stays empty; expected `NO_TEXT_TARGET` (known gap). Then Cancel the sheet. |

### F. Music and system

| Order | Task | Setup | Say | PASS looks like |
|---|---|---|---|---|
| 20 | 11 | Music playing a local track | "pause music" | **Expected FAIL** (`MEDIA_KEYS_NOT_BUILT`); record what Evie says. |
| 21 | 12 | Volume at 50% | "volume up" | **Expected FAIL** (not a command today); record what Evie says. |

## Paste-back (after the last task)

```bash
read BS BO BV BT < ~/evie_bench_base4.txt; { echo "== audit rows after $BS"; sqlite3 -readonly ~/.evie/evie.db "SELECT id, time(created_at,'localtime'), coalesce(op,'-'), status, coalesce(reason_code,''), coalesce(verification,''), candidate_count, coalesce(json_extract(target_summary,'\$.app_bundle_id'),'-'), coalesce(json_extract(target_summary,'\$.role'),'-'), coalesce(json_extract(target_summary,'\$.label_hash'),'-'), coalesce(round(latency_ms),'') FROM computer_control_steps WHERE id > $BS ORDER BY id"; echo "== voice_command_log rows after $BV (must be 0, ruling #37)"; sqlite3 -readonly ~/Desktop/Evie/evie.db "SELECT count(*) FROM voice_command_log WHERE id > $BV"; echo "== service.out after line $BO"; tail -n +$((BO+1)) ~/.evie/service.out | grep -n -E "STT_LEVEL|PARSED|REFUSED|FRONTMOST|CONFIRM_TOO_QUIET|OBSERVE_TIMING|POST_ACTION|CONFIRM_ANSWER|PTT_|^STT|COMMAND_|SAY|WORKING|CANDIDATES"; echo "== speech and sounds (system log)"; /usr/bin/log show --start "$BT" --predicate 'process == "say" OR process == "afplay"' --style compact 2>/dev/null | awk '$4 ~ /^(say|afplay)\[/ {split($4,a,"[\\[:]"); k=a[1]" "a[2]; if(!(k in f)){f[k]=$2; o[++n]=k}; l[k]=$2} END {for(i=1;i<=n;i++) print f[o[i]], l[o[i]], o[i]}'; } 2>&1 | tee ~/evie_bench_run4.txt
```

Codes, counts and times only (no transcripts, no labels). Saved to `~/evie_bench_run4.txt`. The run is VOID if the
`voice_command_log` count is not 0.
