# #75 PROPOSED: whole-OS primitives and a live-vocabulary intent layer

Status: **PROPOSED, read-only survey. No code until the owner approves.** Code read on 10 Dec at `59a403a`. Every
"exists" below is IMPLEMENTED at most unless a ruling records more; nothing here is measured beyond what is cited.

**Scope note.** The December PRD delivers Level 1 only (CLAUDE.md). Several primitives below (URL/file open, system
settings, window zoom/full screen, media) go beyond the December benchmark. The phasing in §5 keeps December's
measures intact and puts the rest behind rulings.

## 1. Closed primitive set and what exists

Thirteen primitives, each one action on one target from the live vocabulary (or no target). Every one maps onto
existing `Op` values, so the gate, executor and audit stay the same. "Gate" = `actions.is_enabled` in phase CC-2;
"voice" = reachable from a spoken phrase through `fast_path` today.

| # | Primitive | Target comes from | `Op` | Gate | Voice today | Gap |
|---|---|---|---|---|---|---|
| P1 | APP open / switch | running + installed apps | `activate_app` | LOW, on | yes (+ #69 near-miss) | none |
| P2 | APP quit | running apps | `quit_app` | LOW, on | yes | none |
| P3 | PRESS a window control | focused window targets | `click_element` / `press` | LOW (MEDIUM/HIGH by label) | yes (tier 1, #50 propose) | phrasing must name the label |
| P4 | MENU command | **app menu bar (AX)** | `menu_item_select` | LOW, on | **no** | **menu bar never read** (`observer.py:769`, `menu_bar_pruned=True`); no phrase route |
| P5 | SHORTCUT | closed `ShortcutName` set (7) | `press_shortcut` | MEDIUM: refused unless confirmed | "undo", "new tab" only, refused (#40) | most shortcuts are better done as P4 (same command, no keystroke) |
| P6 | KEY (caret) | `PressKeyName` (6 keys) | `press_key` | LOW, on | partly (`KEY_NOT_VALIDATED` for some) | none for Level 1 |
| P7 | SCROLL | scrollable area | `scroll` / `scroll_element` | LOW, on | vertical yes; horizontal `HORIZONTAL_SCROLL_NOT_ENABLED` | horizontal |
| P8 | WINDOW manage | front window | `close_window`, `minimize_window`, `focus_window`, `switch_window` | LOW, on | close yes (#69B); minimize/switch partly | zoom/full screen = P4 (Window/View menu) |
| P9 | SELECT / SET VALUE | tabs, rows, pop-ups, checkboxes, sliders | `select`, `select_tab`, `select_element`, `set_slider*`, `increment`/`decrement` | LOW, on | via "click" only | phrasing like "turn on X", "set X to Y" |
| P10 | TEXT entry | transcript only (hard rule 5) | `set_text` / paste | LOW, on | **refused on PTT** (`DICTATION_CONFIRMATION_NOT_BUILT`, #62) | dictation confirmation (separate ruling) |
| P11 | CLIPBOARD | selection / focused field | `copy_selection`, `paste_clipboard` | LOW, on | copy, paste yes; cut `CUT_NOT_ENABLED` | cut |
| P12 | OPEN URL / FILE | spoken URL; Finder locations | `open_url`, `navigate_url` | **deferred** (no params, UNVALIDATED) | `BROWSER_NOT_ENABLED` | new op params + gate rules (MEDIUM) |
| P13 | SYSTEM SETTING | Settings panes and their controls | `activate_app` + P4/P9 inside Settings | clicks in Settings are MEDIUM confirm (`CONFIRM_BUNDLES`) | open Settings only | open a pane by name (P12 with a settings URL, or P4/P3 on the sidebar) |
| – | MEDIA keys | fixed set | none | none | `MEDIA_KEYS_NOT_BUILT` | NOT BUILT (CLAUDE.md lists it for Level 1) |

**Main finding.** The largest gap is P4. Every macOS app lists its commands in its menu bar, together with the
shortcut each one uses (`AXMenuItemCmdChar`/`Modifiers`). Reading the menu bar would turn "make a new folder", "show
the path bar" and "zoom in" into **an exact or lexical match on a live label, with no hard-coded phrase and no
keystroke**. The menu bar is data (hard rule 5); its titles go through the same matcher and gate as window labels
(`menu_item_select` is a `_LABEL_OPS` member, so destructive and send labels keep their HIGH/MEDIUM rules). The
existing `Op.MENU_ITEM_SELECT` executor path and CLAUDE.md's architecture ("focused window + menu bar") already assume
this read. Only the observer read and the phrase route are missing.

## 2. Intent layer: free phrasing → (primitive, target index) or NONE

The layer sits between hear and gate. It replaces nothing downstream: its only output is the existing decision, i.e.
an `Op` plus a target **index** into this observation, or ASK/BLOCKED/NONE (hard rule 2).

1. **Verb family (rules).** A small generic verb lexicon maps the first clause to a primitive family: open/launch/go
   to/bring up → P1/P12/P13; quit/close app → P2; click/press/hit/choose → P3/P4/P9; show/hide/turn on/off/make →
   P4/P9; scroll/page → P7; minimize/zoom/full screen → P8/P4; copy/paste/cut → P11; type/write → P10. It is data, not
   per-app code (hard rule 1). An unknown verb → the whole vocabulary, tier 3 only.
2. **Live vocabulary (no fixed phrases).** Per observation: window targets (today), **menu-bar items** as paths
   ("View › Show Path Bar", with their shortcut), running/installed apps, and on Settings the sidebar panes as read.
   Capped and stripped to index, role, label/path as today (CLAUDE.md, 40-60 items for tier 3).
3. **Deterministic grounding (tiers 1-2b, extended).**
   - tier 1: exact label/path (today);
   - tier 2: **menu title containment**: every content word of a menu title appears in the phrase, unique hit
     ("make a new folder" ⊇ "New Folder"). This is the TRD's tier 2;
   - tier 2b: near-miss ≥ 0.75 (today, #50) → "Did you mean …?";
   - generic word-equivalence table (data): bigger ↔ zoom in, get rid of ↔ close, etc. Matches through it are
     **proposals**, never acts.
4. **Tier 3 (model) ranks a shortlist, never acts unasked.** Input: phrase + top-K vocabulary items. Output: one index
   or NONE (guided generation). Under #18 it is **propose-and-confirm only** (6/12, never returned NONE). Rules 1-3
   stay in front of it, so every tier-3 path ends in "Did you mean …?" and a push-to-talk "yes".
5. **Gate, confirmations, re-observe: unchanged** (§3).

### Tier-3 engine comparison (against the hard rules)

| | Rules + live vocabulary (tiers 1-2b) | Apple FoundationModels (on-device) | Local open LLM (llama.cpp, 1-3 B quantised) | Claude API |
|---|---|---|---|---|
| Latency | not measured for menus; today's chooser is in the ms range by design | **~2.3 s warm, measured** (#18 spike, 12 cases) | not measured | not measured; network round-trip added |
| RAM in Evie on 8 GB | ~0 extra (peak RSS 393 MB, run 5) | system model, outside our process; not measured | model file + KV cache in our process; **not measured**, competes with whisper | ~0 local |
| Offline | yes | yes (macOS 26+, Apple Intelligence on) | yes | **no** |
| Privacy (rule 6, packet capture) | nothing leaves | nothing leaves | nothing leaves | **phrase and screen/menu labels leave the Mac**: fails the December packet-capture measure |
| Output contract (rule 2) | index by construction | index via `@Generable` | index via grammar-constrained decoding | index via tool schema; validated like every provider |
| Known accuracy | exact: high; lexical: to measure | 6/12, 0 NONE (#18) | none | none (no run) |
| Fit | **primary** | tier 3 (propose-only), already the plan | a fallback only if FM is unavailable; needs a RAM spike first | **excluded for December**; at most an opt-in benchmark provider under rule 8 (paid key, daily cap, network log), like the existing NVIDIA benchmark-only provider |

**Recommendation:** primary = rules + live vocabulary with the menu bar added (P4, tier 2); tier 3 = FoundationModels,
propose-and-confirm only. A local open LLM only after a measured RAM/latency spike shows it fits beside whisper. Claude
API not in the runtime.

## 3. Downstream stays unchanged

No change to `gate.py` risk rules, `CONFIRM_LEXICON`, `DESTRUCTIVE_LEXICON`, `RESTRICTED_BUNDLES`, `CONFIRM_BUNDLES`,
secure-field rules (#61), the executor's re-checks (#68), re-observe after every action (rule 4), the confirmation
window (#50/#54/#73), or audit rows. The intent layer only produces decisions the gate already understands. Two things
need their own later rulings because the gate has no rules for them yet: P12 (`open_url` params + MEDIUM) and
horizontal scroll / cut.

## 4. v3 benchmark corpus

`docs/benchmark/tasks_v3_draft.md`: **124 phrases across 9 apps** (Finder, Safari, Notes, TextEdit, Mail, Calendar,
Preview, System Settings, Messages as the restricted case), 24 global commands and 12 must-refuse/NONE phrases.
Gate mix: 94 ALLOW, 12 ASK, 18 REFUSED or NONE. Primitive P4 (menu) is the expected answer for most app rows. Each row: phrase, expected primitive,
expected target (label or menu path, **to verify against live dumps before freezing**), and the expected gate outcome.
Scored offline on text (fixtures, `--benchmark` rule 6 exception) first: **primitive + target exact = pass**; NONE
expected = pass only if nothing is proposed. Reported separately: false-action count on the 18 must-refuse rows
(target 0), and how many passes needed a confirmation. A live subset is chosen afterwards.

## 5. Proposed order (each step its own ruling, tests first)

1. **Read-only first:** `docs/benchmark/tools/menu_dump.py`: menu-bar titles/paths/shortcut/enabled counts and read
   time for the 9 apps (labels shown on screen only, not logged). Verify every v3 target. Freeze v3.
2. Run v3 offline against today's code to get a baseline (expected low: P4 has no route).
3. #75a: observer reads the menu bar (capped, timed), and menu items become `menu_item_select` targets.
4. #75b: tier 2 menu-title containment + generic verb families.
5. #75c: tier 3 via FoundationModels on the shortlist, propose-and-confirm.
6. Separate rulings: P12 URL/file open, P13 pane open, media keys, cut, horizontal scroll.
