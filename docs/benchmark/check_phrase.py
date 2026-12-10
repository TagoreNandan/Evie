"""
Read-only phrase check for the benchmark task list (docs/benchmark/tasks_v1.md, DECISIONS.md #54).

    cd ~/Desktop/Evie && python3 docs/benchmark/check_phrase.py com.apple.Safari "click sidebar"

Observes an app that is already running (never launches, activates, focuses or presses anything) and prints what
Evie WOULD decide for the phrase: the chooser's decision (tier 1 action, tier 3 proposal "Did you mean X?", a
question or a refusal) and, for an action, the gate's verdict (ALLOW / ASK "Do you want me to ...?" / BLOCK).
Prints caps= first; a read that hit a cap prints DEGRADED and no decision. Otherwise prints codes, the op and role; a control's own label only for app-chrome roles (buttons, checkboxes, radio and
pop-up buttons), never text fields, static text or values. Needs the terminal app to have Accessibility.
"""
import os
import sys
from typing import Callable, List

sys.path.insert(0, os.getcwd())

CHROME_ROLES = frozenset({"AXButton", "AXCheckBox", "AXRadioButton", "AXMenuButton", "AXPopUpButton"})


def check(bundle: str, phrase: str, observe: Callable) -> List[str]:
    from services.computer_control.chooser import AskDecision, BlockedDecision, ValidatedAction
    from services.computer_control.chooser_boundary import choose
    from services.computer_control.gate import context_for, derive_allowed_apps, evaluate
    from services.computer_control.models import ResolutionMethod, ResolvedTarget

    result = observe(bundle_id=bundle, settle=False)
    obs = result.observation
    if obs is None:
        return [f"status={result.status} reason={result.reason}"]
    # The check runs from a terminal, so the terminal is frontmost; during the task the checked app is. Decide as if
    # it were (otherwise every gate answer is OUTSIDE_ALLOWED_APPS). Evie's own window is still excluded (#57).
    obs = obs.model_copy(update={"frontmost": obs.app})
    caps = ",".join(obs.caps_hit) if obs.caps_hit else "-"
    lines = [f"app={obs.app.bundle_id} targets={len(obs.targets)} windows={len(obs.windows)} "
             f"evie_window_excluded={obs.excluded.get('evie_self_window', 0)} caps={caps}"]
    if obs.caps_hit:
        # An incomplete read (a cap was hit) is degraded: Evie refuses to act on it (OBSERVATION_DEGRADED), so no
        # chooser decision is reported - it would be one Evie never reaches.
        return lines + [f"DEGRADED caps={caps} (Evie would refuse: OBSERVATION_DEGRADED; no decision reported)"]
    d = choose(phrase, obs).decision
    if isinstance(d, ValidatedAction):
        t = obs.targets[d.target_index] if d.target_index is not None else None
        label = f" label={t.label!r}" if t is not None and t.role in CHROME_ROLES else ""
        lines.append(f"decision=ACTION op={d.op.value} role={t.role if t else '-'}{label} tier=1")
        rt = ResolvedTarget(target=t, method=ResolutionMethod.ORDINAL, obs_id=obs.obs_id) if t is not None else None
        allowed = derive_allowed_apps(phrase, obs.frontmost, obs.running_apps) or frozenset({obs.app.bundle_id})
        g = evaluate(context_for(d.op, d.args, rt, obs, allowed))
        lines.append(f"gate={g.outcome.value}:{g.risk.value}:{g.reason}")
    elif isinstance(d, AskDecision):
        tier = " tier=3 (propose-and-confirm)" if d.reason == "CONFIRM_TARGET" else ""
        question = f" question={d.question!r}" if d.reason == "CONFIRM_TARGET" else ""
        lines.append(f"decision=ASK reason={d.reason}{question}{tier}")
    elif isinstance(d, BlockedDecision):
        lines.append(f"decision=BLOCKED reason={d.reason}")
    else:
        lines.append(f"decision={type(d).__name__}")
    return lines


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python3 docs/benchmark/check_phrase.py <bundle id> \"<phrase>\"")
    from services.computer_control.macos_ax import observe_request
    print("\n".join(check(sys.argv[1], sys.argv[2], observe_request)))
