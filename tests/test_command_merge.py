"""
DECISIONS.md #27: the browser loop joins a bare final command verb with the next final transcript.

Runs ui/command_merge.js under Node with a fake clock (no browser, no microphone). Each scenario is a list of
steps: ["final", text] pushes a final transcript, ["wait", ms] advances the fake clock, ["stop"] cancels.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

RUNNER = r"""
const [modulePath, scenariosJson] = process.argv.slice(-2);     // `node -e` puts arguments after argv[0]
const { createCommandMerger, HOLD_MS, BARE_VERBS } = require(modulePath);
const scenarios = JSON.parse(scenariosJson);
const out = scenarios.map((steps) => {
  let now = 0, timers = [], nextId = 1;
  const sent = [];
  const m = createCommandMerger((t) => sent.push([t, now]), {
    setTimer: (fn, ms) => { const id = nextId++; timers.push({ id, at: now + ms, fn }); return id; },
    clearTimer: (id) => { timers = timers.filter((t) => t.id !== id); },
  });
  for (const [kind, arg] of steps) {
    if (kind === 'final') m.push(arg);
    else if (kind === 'stop') m.cancel();
    else if (kind === 'wait') {
      const until = now + arg;
      for (;;) {
        const due = timers.filter((t) => t.at <= until).sort((a, b) => a.at - b.at)[0];
        if (!due) break;
        timers = timers.filter((t) => t !== due);
        now = due.at;
        due.fn();
      }
      now = until;
    }
  }
  return { sent, pending: m.pending };
});
console.log(JSON.stringify({ out, HOLD_MS, BARE_VERBS }));
"""


def run(*scenarios):
    proc = subprocess.run([NODE, "-e", RUNNER, str(ROOT / "ui" / "command_merge.js"), json.dumps(scenarios)],
                          capture_output=True, text=True, timeout=30, check=True)
    return json.loads(proc.stdout)


def sent(steps):
    return [text for text, _ in run(steps)["out"][0]["sent"]]


def test_contract_constants():
    result = run([])
    assert result["HOLD_MS"] == 1500
    assert result["BARE_VERBS"] == ["click", "press", "type", "open", "switch to"]


@pytest.mark.parametrize("verb, rest, merged", [
    ("click", "1", "click 1"), ("Click.", "one", "click one"), ("press", "enter", "press enter"),
    ("type", "hello there", "type hello there"), ("open", "TextEdit", "open TextEdit"),
    ("switch to", "Finder", "switch to Finder"), ("Switch to", "Safari.", "switch to Safari."),
])
def test_a_bare_verb_merges_with_the_next_final(verb, rest, merged):
    assert sent([["final", verb], ["wait", 400], ["final", rest]]) == [merged]


def test_the_merge_is_sent_at_the_second_final_not_later():
    result = run([["final", "click"], ["wait", 900], ["final", "1"]])["out"][0]
    assert result["sent"] == [["click 1", 900]] and result["pending"] is None


def test_a_lone_verb_is_sent_as_spoken_after_the_hold():
    result = run([["final", "click"], ["wait", 1499]])["out"][0]
    assert result["sent"] == [] and result["pending"] == "click"
    result = run([["final", "click"], ["wait", 1500]])["out"][0]
    assert result["sent"] == [["click", 1500]] and result["pending"] is None


def test_a_final_after_the_hold_is_not_merged():
    assert sent([["final", "click"], ["wait", 1600], ["final", "1"]]) == ["click", "1"]


def test_full_commands_are_sent_immediately_and_unchanged():
    for text in ("click 1", "press enter", "open TextEdit", "scroll down", "type click", "clicker"):
        result = run([["final", text]])["out"][0]
        assert result["sent"] == [[text, 0]], text


def test_a_next_final_that_repeats_the_verb_is_not_doubled():
    assert sent([["final", "click"], ["final", "click 1"]]) == ["click 1"]


def test_a_newer_bare_verb_replaces_the_held_one():
    assert sent([["final", "click"], ["wait", 1000], ["final", "press"], ["wait", 1000], ["final", "enter"]]) == \
        ["press enter"]


def test_stop_drops_a_held_verb_for_good():
    result = run([["final", "click"], ["stop"], ["wait", 5000], ["final", "1"]])["out"][0]
    assert [t for t, _ in result["sent"]] == ["1"] and result["pending"] is None


def test_blank_finals_are_ignored():
    assert sent([["final", "   "], ["final", "click"], ["final", ""], ["wait", 1500]]) == ["click"]


def test_the_page_loads_the_merger_and_routes_finals_through_it():
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    app = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    assert html.index("/static/command_merge.js") < html.index("/static/app.js")
    assert "automationMerger.push(transcript)" in app
    assert "await executeVoiceAutomationCommand(transcript, activeSessionId)" not in app
    assert app.count("automationMerger.cancel()") == 2               # new session and Stop
