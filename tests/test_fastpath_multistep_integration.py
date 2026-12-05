"""
Phase 3 Integration Tests: Universal Multi-Step Goal Execution.

Proves the real production boundary flow:
Goal -> Observe -> Resolve / Select -> Constrained Action Selection -> Safety Gate -> Execute -> Verify -> Re-observe -> Next Step -> DONE.
"""

import pytest
from cc_fixtures import observation, window
from services.computer_control.chooser import AskDecision, BlockedDecision, DoneDecision, RecentAction, ValidatedAction, build_input
from services.computer_control.chooser_boundary import choose, validate_provider_output
from services.computer_control.gate import DEFAULT_POLICY, context_for, evaluate
from services.computer_control.models import (
    ActionStatus,
    AppIdentity,
    Frame,
    GateOutcome,
    Observation,
    ObservedTarget,
    Op,
    ResolutionMethod,
    ResolvedTarget,
    SettleInfo,
    SettleStatus,
)
from services.computer_control.selector import UniversalActionSelector

SETTLE_DEFAULT = SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=100)


def make_target_dict(
    role: str,
    label: str,
    capabilities: tuple = ("press",),
    enabled: bool = True,
    is_secure: bool = False,
    identifier: str = None,
) -> dict:
    d = {
        "role": role,
        "label": label,
        "identifier": identifier or label,
        "enabled": enabled,
        "capabilities": capabilities,
        "actions": ("AXPress",),
        "frame": Frame(x=0.0, y=0.0, width=50.0, height=50.0),
        "window_index": None,
    }
    if is_secure:
        d["sensitivity"] = frozenset({"secure_field"})
    return d


def make_obs(*targets_dict, obs_id: str = "obs-step-1", bundle_id: str = "com.company.UnseenAppFixture") -> Observation:
    app_id = AppIdentity(bundle_id=bundle_id, pid=100)
    return observation(
        targets=targets_dict,
        obs_id=obs_id,
        frontmost=app_id,
        app=app_id,
        running=(app_id,),
    )


# 1. Two-step goal: action 1 -> action 2
def test_1_two_step_goal():
    btn1 = make_target_dict("AXButton", "StepOne", ("press",))
    btn2 = make_target_dict("AXButton", "StepTwo", ("press",))
    obs1 = make_obs(btn1, obs_id="obs-seq-1")
    obs2 = make_obs(btn2, obs_id="obs-seq-2")

    utterance = "click StepOne, then click StepTwo"

    # Turn 1: Step 1
    out1 = choose(utterance, obs1, recent=())
    assert isinstance(out1.decision, ValidatedAction)
    assert out1.decision.op is Op.CLICK_ELEMENT
    assert out1.decision.target_index == 0

    recent_step1 = (RecentAction(step=1, op=Op.CLICK_ELEMENT, status="SUCCESS"),)

    # Turn 2: Step 2 on fresh observation obs2
    out2 = choose(utterance, obs2, recent=recent_step1, step=2)
    assert isinstance(out2.decision, ValidatedAction)
    assert out2.decision.op is Op.CLICK_ELEMENT
    assert out2.decision.target_index == 0

    recent_step2 = (
        RecentAction(step=1, op=Op.CLICK_ELEMENT, status="SUCCESS"),
        RecentAction(step=2, op=Op.CLICK_ELEMENT, status="SUCCESS"),
    )

    # Turn 3: Sequence done
    out3 = choose(utterance, obs2, recent=recent_step2, step=3)
    assert out3.decision.status == "DONE"


# 2. Three-step goal: action 1 -> action 2 -> action 3
def test_2_three_step_goal():
    btn1 = make_target_dict("AXButton", "StepOne", ("press",))
    btn2 = make_target_dict("AXButton", "StepTwo", ("press",))
    btn3 = make_target_dict("AXButton", "StepThree", ("press",))
    obs1 = make_obs(btn1, obs_id="obs-3s-1")
    obs2 = make_obs(btn2, obs_id="obs-3s-2")
    obs3 = make_obs(btn3, obs_id="obs-3s-3")

    utterance = "click StepOne, click StepTwo, then click StepThree"

    # Step 1
    out1 = choose(utterance, obs1, recent=())
    assert isinstance(out1.decision, ValidatedAction) and out1.decision.target_index == 0
    rec1 = (RecentAction(step=1, op=Op.CLICK_ELEMENT, status="SUCCESS"),)

    # Step 2
    out2 = choose(utterance, obs2, recent=rec1, step=2)
    assert isinstance(out2.decision, ValidatedAction) and out2.decision.target_index == 0
    rec2 = rec1 + (RecentAction(step=2, op=Op.CLICK_ELEMENT, status="SUCCESS"),)

    # Step 3
    out3 = choose(utterance, obs3, recent=rec2, step=3)
    assert isinstance(out3.decision, ValidatedAction) and out3.decision.target_index == 0
    rec3 = rec2 + (RecentAction(step=3, op=Op.CLICK_ELEMENT, status="SUCCESS"),)

    # Done
    out4 = choose(utterance, obs3, recent=rec3, step=4)
    assert out4.decision.status == "DONE"


# 3. UI changes after step 1: target for step 2 exists only after step 1
def test_3_ui_changes_after_step_1():
    btn1 = make_target_dict("AXButton", "OpenDialog", ("press",))
    # obs1 has only btn1
    obs1 = make_obs(btn1, obs_id="obs-ui-1")

    btn2 = make_target_dict("AXButton", "ConfirmModal", ("press",))
    # obs2 has btn2 created by step 1
    obs2 = make_obs(btn2, obs_id="obs-ui-2")

    utterance = "click OpenDialog, then click ConfirmModal"

    out1 = choose(utterance, obs1, recent=())
    assert isinstance(out1.decision, ValidatedAction) and out1.decision.target_index == 0

    rec1 = (RecentAction(step=1, op=Op.CLICK_ELEMENT, status="SUCCESS"),)

    out2 = choose(utterance, obs2, recent=rec1, step=2)
    assert isinstance(out2.decision, ValidatedAction) and out2.decision.target_index == 0


# 4. Target changes after step 1: step 2 resolves against fresh observation
def test_4_target_changes_after_step_1_fresh_observation():
    btn_old = make_target_dict("AXButton", "InitialBtn", ("press",))
    btn_new = make_target_dict("AXButton", "NextBtn", ("press",))

    obs1 = make_obs(btn_old, obs_id="obs-fresh-1")
    obs2 = make_obs(btn_new, obs_id="obs-fresh-2")

    utterance = "click InitialBtn, then click NextBtn"

    out1 = choose(utterance, obs1, recent=())
    assert out1.decision.obs_id == "obs-fresh-1"

    rec1 = (RecentAction(step=1, op=Op.CLICK_ELEMENT, status="SUCCESS"),)

    out2 = choose(utterance, obs2, recent=rec1, step=2)
    assert out2.decision.obs_id == "obs-fresh-2"


# 5. Step 2 failure: step 1 remains successful, step 2 fails, goal does not continue
def test_5_step_2_failure_halts():
    btn1 = make_target_dict("AXButton", "StepOne", ("press",))
    # obs2 does not contain StepTwo button
    obs1 = make_obs(btn1, obs_id="obs-fail-1")
    obs2 = make_obs(make_target_dict("AXButton", "Unrelated", ("press",)), obs_id="obs-fail-2")

    utterance = "click StepOne, then click MissingButton"

    out1 = choose(utterance, obs1, recent=())
    assert isinstance(out1.decision, ValidatedAction)

    rec1 = (RecentAction(step=1, op=Op.CLICK_ELEMENT, status="SUCCESS"),)

    out2 = choose(utterance, obs2, recent=rec1, step=2)
    assert isinstance(out2.decision, BlockedDecision)
    assert "CONTROL_NOT_FOUND" in out2.decision.reason


# 6. Step 2 clarification: step 1 remains successful, goal pauses for clarification
def test_6_step_2_clarification_pauses():
    btn1 = make_target_dict("AXButton", "StepOne", ("press",))
    btn2_a = make_target_dict("AXButton", "Submit", ("press",))
    btn2_b = make_target_dict("AXButton", "Submit", ("press",))

    obs1 = make_obs(btn1, obs_id="obs-ask-1")
    obs2 = make_obs(btn2_a, btn2_b, obs_id="obs-ask-2")

    utterance = "click StepOne, then perform custom action on Submit"

    out1 = choose(utterance, obs1, recent=())
    assert isinstance(out1.decision, ValidatedAction)

    rec1 = (RecentAction(step=1, op=Op.CLICK_ELEMENT, status="SUCCESS"),)

    out2 = choose(utterance, obs2, recent=rec1, step=2)
    assert isinstance(out2.decision, AskDecision)
    assert out2.decision.reason == "AMBIGUOUS_TARGET"
    assert out2.decision.candidates == (0, 1)


# 7. Safety block on step 2: step 1 remains successful, step 2 is blocked
def test_7_safety_block_on_step_2():
    btn1 = make_target_dict("AXButton", "StepOne", ("press",))
    btn2 = make_target_dict("AXButton", "DeleteAll", ("press",))

    obs1 = make_obs(btn1, obs_id="obs-gate-1")
    obs2 = make_obs(btn2, obs_id="obs-gate-2")

    utterance = "click StepOne, then run this terminal command"

    out1 = choose(utterance, obs1, recent=())
    assert isinstance(out1.decision, ValidatedAction)

    rec1 = (RecentAction(step=1, op=Op.CLICK_ELEMENT, status="SUCCESS"),)

    out2 = choose(utterance, obs2, recent=rec1, step=2)
    assert isinstance(out2.decision, BlockedDecision)
    assert "COMMANDS_NOT_ENABLED" in out2.decision.reason


# 8. Stale observation: artificially reuse step 1 observation for step 2 -> reject
def test_8_stale_observation_reuse_rejected():
    btn1 = make_target_dict("AXButton", "StepOne", ("press",))
    obs1 = make_obs(btn1, obs_id="obs-stale-1")

    utterance = "click StepOne, then perform custom action on StepOne"

    out1 = choose(utterance, obs1, recent=())
    assert out1.decision.obs_id == "obs-stale-1"

    rec1 = (RecentAction(step=1, op=Op.CLICK_ELEMENT, status="SUCCESS"),)

    # Provider returns old obs_id for step 2
    class StaleProvider:
        def choose(self, ci):
            return {"status": "ACTION", "target_index": 0, "capability": "press", "obs_id": "obs-stale-1"}

    obs2 = make_obs(btn1, obs_id="obs-stale-2")
    checked = validate_provider_output(StaleProvider().choose(build_input("step2", obs2)), chooser_input=build_input("step2", obs2), observation=obs2)
    assert not checked.ok
    assert "WRONG_OBSERVATION" in checked.error


# 9. Single-action regression: one action still completes normally
def test_9_single_action_regression():
    btn = make_target_dict("AXButton", "SingleBtn", ("press",))
    obs = make_obs(btn, obs_id="obs-reg-1")

    utterance = "click SingleBtn"

    out1 = choose(utterance, obs, recent=())
    assert isinstance(out1.decision, ValidatedAction)

    rec1 = (RecentAction(step=1, op=Op.CLICK_ELEMENT, status="SUCCESS"),)

    out2 = choose(utterance, obs, recent=rec1, step=2)
    assert out2.decision.status == "DONE"


# 10. Final verification: goal cannot become DONE before final step verified
def test_10_final_verification_required():
    btn1 = make_target_dict("AXButton", "StepOne", ("press",))
    btn2 = make_target_dict("AXButton", "StepTwo", ("press",))

    obs1 = make_obs(btn1, obs_id="obs-ver-1")
    obs2 = make_obs(btn2, obs_id="obs-ver-2")

    utterance = "click StepOne, then click StepTwo"

    # Only step 1 done -> NOT DONE
    rec1 = (RecentAction(step=1, op=Op.CLICK_ELEMENT, status="SUCCESS"),)
    out = choose(utterance, obs2, recent=rec1, step=2)
    assert not isinstance(out.decision, DoneDecision)
    assert isinstance(out.decision, ValidatedAction)


# 11. No cross-step target leakage: target index from step 1 re-evaluated
def test_11_no_cross_step_target_leakage():
    btn1 = make_target_dict("AXButton", "FirstTarget", ("press",))
    btn2 = make_target_dict("AXButton", "SecondTarget", ("press",))

    obs1 = make_obs(btn1, btn2, obs_id="obs-leak-1")

    # In obs2, btn2 becomes target 0!
    obs2 = make_obs(btn2, obs_id="obs-leak-2")

    utterance = "click FirstTarget, then click SecondTarget"

    out1 = choose(utterance, obs1, recent=())
    assert out1.decision.target_index == 0  # FirstTarget in obs1

    rec1 = (RecentAction(step=1, op=Op.CLICK_ELEMENT, status="SUCCESS"),)

    out2 = choose(utterance, obs2, recent=rec1, step=2)
    assert out2.decision.target_index == 0  # SecondTarget in obs2!


# 12. Production Boundary Test: Step 1 FastPath command shape + Step 2 Phase 2 selector fallback
def test_12_production_boundary_fastpath_step1_selector_step2():
    btn1 = make_target_dict("AXButton", "-", ("press",), identifier="Subtract")
    btn2 = make_target_dict("AXButton", "+", ("press",), identifier="Add")

    obs1 = make_obs(btn1, obs_id="obs-mix-1", bundle_id="com.company.UnseenAppFixture")
    obs2 = make_obs(btn2, obs_id="obs-mix-2", bundle_id="com.company.UnseenAppFixture")

    utterance = "click the minus button, then use the control that adds these numbers"

    # Step 1: FastPath / Grounder matches "click the minus button"
    out1 = choose(utterance, obs1, recent=())
    assert out1.source in ("fast_path", "provider")
    assert isinstance(out1.decision, ValidatedAction)
    assert out1.decision.op is Op.CLICK_ELEMENT
    assert out1.decision.target_index == 0

    rec1 = (RecentAction(step=1, op=Op.CLICK_ELEMENT, status="SUCCESS"),)

    # Step 2: FastPath returns NO_MATCH for "use the control that adds these numbers", invokes UniversalActionSelector fallback!
    out2 = choose(utterance, obs2, recent=rec1, step=2)
    assert out2.source == "provider"
    assert isinstance(out2.decision, ValidatedAction)
    assert out2.decision.op is Op.CLICK_ELEMENT
    assert out2.decision.target_index == 0
