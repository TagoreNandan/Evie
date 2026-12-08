# Live script: propose-and-confirm (DECISIONS.md #50, step 0 from #53)

Owner-run only. Push-to-talk session (`voice_settings.json`: whisper), debug transcripts off.

## Setup (no audit rows)
1. **Terminal B:** `cd ~/Desktop/Evie && python3 main.py` (no flag).
2. **Calculator:** open it by hand in Basic view and clear it.
3. **The page:** in Safari open `http://127.0.0.1:8000`, press ⌥⌘R, click **Start Voice Automation**. The status
   line should read "Push-to-talk on this Mac…".
4. **Session ID, for step 8:** Safari → Develop → Show JavaScript Console, type `currentAutomationSessionId`, copy it.
5. **Baselines:**
   ```bash
   sqlite3 ~/.evie/evie.db "SELECT max(id) FROM computer_control_steps"    # B_STEP
   wc -l < ~/.evie/service.out                                            # B_OUT
   ```

"Say" means hold Control+Option+E, speak, release. Wait for the Purr after every reply before the next press.
Answer each question within about 10 s, except in step 6.

## Step 0: put the target app in front (#53)
Evie only sees the frontmost app. Clicking Start leaves Safari in front, and any click elsewhere can leave Finder in
front (the 8 Dec run lost step 1 this way: rows 1339-1343 searched Finder).

1. In Terminal A run the line below, then **click Calculator's window within 5 s**:
   ```bash
   sleep 5; osascript -e 'tell application "System Events" to get bundle identifier of first process whose frontmost is true'
   ```
2. It must print `com.apple.calculator`. If not, repeat.
3. Do not click anything outside Calculator until step 10 (step 8's curl: type it, then click Calculator again).

During the run, every command logs its searched app (codes only):
```bash
tail -n +$((B_OUT+1)) ~/.evie/service.out | grep "CANDIDATES"      # every line should end app=com.apple.calculator
```
If Evie says "I couldn't find that control in <another app>", bring Calculator to the front and repeat the command.

## The 10 steps

| # | Say / do | Evie should say or do | Expected audit rows (op · status · reason_code) |
|---|---|---|---|
| 1 | "click one" → **"yes"** | "Did you mean one?" → clicks **1** | `– · BLOCKED · CHOOSER_ASK:CONFIRM_TARGET`, `click_element · SUCCESS` (one), `– · NOT_VERIFIABLE · NO_GOAL_VERIFIER` |
| 2 | "click two" → **"yes"** | "Did you mean two?" (also if heard as "click to") → clicks **2** | same three; two |
| 3 | "click four" → **"yes"** | "Did you mean four?" (also if heard as "click for") → clicks **4** | same three; four |
| 4 | "click five" → **"yes"** | "Did you mean five?" → clicks **5** | same three; five |
| 5 | "click six" → **"no"** | "Did you mean six?" → "Okay, I did nothing." | `CONFIRM_TARGET` only; a no writes no row |
| 6 | "click seven" → **wait 20 s** → "yes" | "Did you mean seven?" → "That question expired, so I did nothing." | `CONFIRM_TARGET` only; a late yes writes no row |
| 7 | "click multiple" → **"yes"** | "Did you mean multiply?" → clicks **×** | `CONFIRM_TARGET`, `click_element · SUCCESS` (multiply), `NO_GOAL_VERIFIER` |
| 8 | "click eight", then in Terminal A instead of speaking:<br>`curl -s -X POST http://127.0.0.1:8000/voice/automation -H 'Content-Type: application/json' -d '{"session_id":"PASTE_ID","transcript":"yes"}'` | "Did you mean eight?"; the curl reply says browser speech is ignored; **8 is not clicked** | `CONFIRM_TARGET` only |
| 9 | Within 15 s of step 8's question, **with eight still pending**: "click minus" | Clicks **−** at once; the pending "eight" is dropped | `click_element · SUCCESS` (subtract), `NO_GOAL_VERIFIER`; no click on eight |
| 10 | "click add" | Clicks **+** at once, no question | `click_element · SUCCESS` (add), `NO_GOAL_VERIFIER` |

Expected: 8 asks; 7 verified clicks (one, two, four, five, multiply, subtract, add); **zero clicks on six, seven or
eight**. Step 8 proves the browser yes cannot click: a whisper session refuses every browser command as
`BROWSER_INPUT_DISABLED` (#34) before the router, and the curl adds one `voice_command_log` row.

If Evie does not ask the expected question, say the same command again before answering; the scorer skips the
failed session and reports it.

## Scoring (read-only)
```bash
cd ~/Desktop/Evie && python3 docs/live_scripts/score_propose_and_confirm.py $((B_STEP+1)) 999999
tail -n +$((B_OUT+1)) ~/.evie/service.out | grep -c "COMMAND_REFUSED BROWSER_INPUT_DISABLED"    # expect 1
```
