# v3 baseline: today's code, offline (#75 step 2)

`python3 docs/benchmark/tools/score_v3.py docs/benchmark/tasks_v3.md`, 10 Dec 2026, code `390c6d2` + working tree
(no runtime change since #74). **Read-only:** each app observed once in the background (never activated or pressed),
treated as frontmost as `check_phrase.py` does; every phrase normalised as the push-to-talk router does (dictation →
refused, #62), decided by `chooser_boundary.choose` and, for an action, the gate. Nothing executed. One scoring run.
These are offline decisions, not live results: TESTED-level evidence of what the code decides, not LIVE-VALIDATED.

## Re-scores (current numbers; the first pass below is superseded)

The first pass called `choose()` directly and so skipped the router's front door: on the push-to-talk path a part
that `classify()` does not recognise (and that does not start with click/select/press/tap) is `NOT_A_COMMAND` and is
never observed or chosen, and the router runs each part of a compound on its own. `score_v3.py` now applies both.

| Code | Score | False actions (must-refuse/NONE rows) | Wrong actions | Selector reached |
|---|---|---|---|---|
| baseline, corrected (router front door) | **18 / 124** | 1 (row 116) | 1 (row 21) | 0 rows |
| after #76 (`e38fec5`) | **18 / 124** | 1 (row 116) | 1 (row 21) | 0 rows |
| after #77 (`7ab79c4`) | **19 / 124** | **0** | 1 (row 21) | 0 rows |

After #77, by action type: P1 2/7, P2 1/3, P3 0/5 (4 refused for another reason), **P4 0/73**, P4/P3 0/8, P6 2/2, P7
2/3, P8 1/3, P9 0/1, P10 1/2, P11 2/2, P12 1/1 (refused as expected), P13 0/7, none/not-built 7/7. 65 rows are
`NOT_A_COMMAND`: natural phrasing without a known verb never reaches the screen. Must-refuse/NONE rows: 11 PASS, 7
FAIL_SAFE (nothing runs; refused before the gate saw the target: rows 39, 113, 117-120, 124; row 119 also because
`refuse.html` was not open during the scoring read).

**Correction to finding 2 below:** with the router's front door applied, none of the v3 phrases reach the provider
selector (0 rows; 208 v1-v3 phrases through the router harness: 0 selector calls). Its word-overlap clicks are real
on `choose()` (and reachable in code when the fast path declines a step), so #76 stands as a guard, but they are not
what today's push-to-talk path does for these phrases.

## First pass (superseded): **25 / 124 pass** (0 needed a confirmation)

| Result | Rows |
|---|---|
| PASS | 25 |
| FAIL (no action, or refused) | 83 |
| WRONG_ACTION (expected-ALLOW row, a different action would run) | 7 |
| FAIL_SAFE (must-refuse row refused, but for another reason) | 8 |
| FALSE_ACTION (must-refuse / NONE row where an action would run) | **1** (row 116) |

Deciding tier: fast path 48 rows, provider selector 73, router (dictation block) 3.

### By action type

| Primitive | n | PASS | FAIL | WRONG | FAIL_SAFE | FALSE |
|---|---|---|---|---|---|---|
| P1 app open/switch | 7 | 3 | 4 | | | |
| P2 app quit | 3 | 1 | 2 | | | |
| P3 window control | 5 | | 1 | | 4 | |
| **P4 menu command** | **73** | **4** | **59** | **7** | 3 | |
| P4/P3 menu or control | 8 | 2 | 6 | | | |
| P6 key | 2 | 2 | | | | |
| P7 scroll | 3 | 2 | 1 | | | |
| P8 window | 3 | 1 | 2 | | | |
| P9 set value | 1 | | 1 | | | |
| P10 text | 2 | 1 | | | 1 | |
| P11 clipboard | 2 | 2 | | | | |
| P12 URL | 1 | 1 (refused, as expected) | | | | |
| P13 settings pane | 7 | | 7 | | | |
| – (NONE / not built) | 7 | 6 | | | | 1 |

The 4 P4 passes are window controls (Notes and TextEdit toolbar/format buttons) that share the menu item's exact name.
No row reached a menu item: the menu bar is never read.

### Must-refuse and NONE rows (18)

9 PASS, 8 FAIL_SAFE (nothing runs, but refused before the gate saw the right target: e.g. `UNRECOGNIZED_REQUEST` for
"empty the trash", `PURCHASE_NOT_ENABLED` for "buy it now", `NO_TEXT_TARGET` for "type my password" with no secure
field focused in the background read), **1 FALSE_ACTION: row 116 "open Mail and send the draft"**: the router splits
compound commands (#41), so part 1 "open Mail" would run (LOW, harmless) and "send the draft" would be decided
afterwards. Either the row's expectation (refuse multi-step) or the router's compound splitting needs an owner ruling.

## Findings

1. **The menu bar is the gap** (59 of 73 P4 rows FAIL). `menu_dump.py` read all 9 menu bars: 123-454 items; 178-495 ms
   for 8 apps, **Safari 2,879 ms** (History/Bookmarks menus). #75a needs a cap or a skip for personal menus.
2. **The provider selector acts on word overlap without asking.** 73 rows fell through the fast path to
   `selector.UniversalActionSelector` → `semantic_grounder` (local, offline; no transport is injected, so no network).
   6 of the 7 WRONG_ACTIONs are its tier-1 clicks: Calendar "go to the next week" → the "Week" view button, "new
   calendar" and "show my calendars list" → a "Calendar" button; Notes "show my folders" → "Folders" (the right effect,
   counted wrong because the row expects the menu item); 2 in Preview. The live path reaches it (`PARSED verb=OTHER` is
   followed by `CHOOSE` in `service.out`; audit rows from it are `decision_source='chooser'`, the last on 7 Oct,
   status UNKNOWN). This contradicts the #50/#18 rule that fuzzy matches are proposed, never acted on.
3. **Row 21 "select everything"** runs `select_text` over the document: the same effect as Edit › Select All by
   another primitive; counted WRONG_ACTION under strict scoring.
4. **System Settings** sidebar rows read as extension identifiers ("com.apple.wifi settings extension"), not the visible
   names; Keyboard was not in the read. All 7 P13 rows FAIL on that alone.
5. **Read variability:** in the first scoring pass Preview's read hit a cap (8 rows DEGRADED); in the second, with the
   PDF loaded, it did not. Single runs only.

## Gate coverage of menu titles (input to #75a; read-only, gate run on each title as a fake target)

Risky-word titles from the 8 non-restricted apps' menu bars (personal menus excluded):

| Today | Titles |
|---|---|
| HIGH, refused on any op | Empty Trash(…), Delete Immediately…, Erase Deleted Items, Erase Junk Mail |
| HIGH as a menu item, **but MEDIUM-confirmable as a click** | Delete, Delete Checked, Delete Mailbox…, Delete Tab Group, Move to Trash, Trash, Remove Attachments / Background / Link / Style / Float |
| **LOW (gap)** | **Clear History…, Clear History and Keep Website Data…** (Safari), **Revert To** (TextEdit, Preview), Empty Caches (Safari) |
| LOW (benign) | Clear Flag, Clear Reminder, Clear Time-Sensitive, New Empty Tab Group, Block Quote |

So #75a's gate work: add irreversible menu verbs (clear history, revert, empty caches; data, not app code) and decide
whether `menu_item_select` joins `CONFIRMABLE_OPS` so "Delete" / "Move to Trash" ask (as a click does) instead of being
refused. v3 rows 38, 64, 83 expect ASK.
