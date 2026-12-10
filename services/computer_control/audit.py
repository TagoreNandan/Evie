"""
Redacted per-attempt audit records for `computer_control_steps` (docs/04 Backend Schema Section 4; docs/07 Section 37).

Pure: builds one record per attempted decision. Observational only - it never influences what executes. Storage
is outside this package (services/computer_control_log.py). Never recorded: AX element references, screenshots,
typed text or text spans, document contents, secure-field anything, or labels of text-entry controls.
"""

import re
from typing import Any, Dict, List, Literal, Optional

from pydantic import Field, model_validator

from services.computer_control.models import (ActionRequest, ActionResult, AppIdentity, ObservedTarget, _Strict,
                                              title_hash)
from services.event_log import reason_code as _code

DecisionSource = Literal["fast_path", "chooser", "plan"]
TEXT_ENTRY_ROLES = frozenset({"AXTextArea", "AXTextField", "AXSecureTextField", "AXComboBox", "AXSearchField"})
_SECRET_WORDS = ("password", "passcode", "token", "secret", "api key", "apikey", "credential", "private key")
_TOKEN_LIKE = re.compile(r"\S{24,}")
MAX_LABEL = 64


class StepAuditRecord(_Strict):
    """One row of computer_control_steps (column names and meanings from the Backend Schema)."""
    session_id: str = Field(..., max_length=64)
    step: int = Field(..., ge=1)
    op: Optional[str] = Field(None, max_length=32)             # NULL for DONE/ASK/BLOCKED/STOP decisions
    decision_source: DecisionSource
    target_summary: Optional[Dict[str, Any]] = None            # role, subrole, safe label, app bundle id (+ key)
    gate_decision: str = Field(..., max_length=120)
    status: Literal["SUCCESS", "FAILED", "BLOCKED", "STALE", "NOT_VERIFIABLE", "CANCELLED", "TIMEOUT"]
    execution: Optional[str] = None
    verification: Optional[str] = None
    mechanism: Optional[str] = Field(None, max_length=64)
    ax_error: Optional[int] = None
    latency_ms: Optional[float] = None
    state_layers: List[str] = Field(default_factory=list)
    tokens_in: Optional[int] = None                            # no model calls in CC-1a
    tokens_out: Optional[int] = None
    cost_usd: Optional[float] = None
    # Phase E gui_control_steps fields (docs/04_Backend_Schema.md)
    candidate_count: Optional[int] = Field(None, ge=0)
    selected_target_index: Optional[int] = Field(None, ge=0)
    selected_capability: Optional[str] = Field(None, max_length=64)
    risk_tier: Optional[str] = Field(None, max_length=32)
    state_changed: Optional[bool] = None
    obs_id: Optional[str] = Field(None, max_length=64)
    # DECISIONS.md #26: the machine code of why this row ended as it did (leading code only, never free text).
    reason_code: Optional[str] = Field(None, max_length=120)

    @model_validator(mode="after")
    def _blocked_rows_say_why(self):
        if self.status == "BLOCKED" and self.reason_code in (None, "UNSPECIFIED"):
            raise ValueError("a BLOCKED audit row must carry a reason code")
        return self


def _reason_code(*reasons: Optional[str]) -> Optional[str]:
    """The first available reason, reduced to its leading machine code; None when no reason was given."""
    for reason in reasons:
        if reason:
            return _code(reason)
    return None


def safe_label(target: Optional[ObservedTarget]) -> Optional[str]:
    """A control's label only if it cannot carry user content or secrets."""
    if target is None or target.label is None or target.is_secure or target.role in TEXT_ENTRY_ROLES:
        return None
    label = " ".join(target.label.split())[:MAX_LABEL]
    lowered = label.lower()
    if any(w in lowered for w in _SECRET_WORDS) or _TOKEN_LIKE.search(label):
        return "[REDACTED]"
    return label


LABEL_HASH_CHARS = 10


def label_hash(target: Optional[ObservedTarget]) -> Optional[str]:
    """DECISIONS.md #66: a short, non-reversible key of the control's label (normalised), so every audited target is
    identifiable across rows even when the label itself is withheld (text fields, secure fields, [REDACTED])."""
    if target is None or not target.label:
        return None
    return title_hash(target.label)[:LABEL_HASH_CHARS]


def target_summary(target: Optional[ObservedTarget], app: Optional[AppIdentity],
                   key: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if target is None and app is None and key is None:
        return None
    summary: Dict[str, Any] = {"app_bundle_id": app.bundle_id if app else None}
    if target is not None:
        summary.update(role=target.role, subrole=target.subrole, label=safe_label(target),
                       label_hash=label_hash(target), secure=target.is_secure or None)
    if key is not None:
        summary["key"] = key                                    # closed enum (PressKeyName) only
    return {k: v for k, v in summary.items() if v is not None}


def record_for_result(request: ActionRequest, result: ActionResult, source: DecisionSource, step: int,
                      app: Optional[AppIdentity], obs: Optional[Any] = None) -> StepAuditRecord:
    target = request.target.target if request.target is not None else None
    key = getattr(request.args, "key", None)
    activated = getattr(request.args, "bundle_id", None)
    summary_app = AppIdentity(bundle_id=activated, pid=0) if activated else app

    candidate_count = None
    if obs is not None:
        if getattr(obs, "targets", None):
            candidate_count = len(obs.targets)
        elif getattr(obs, "nodes", None):
            candidate_count = len(obs.nodes)
        else:
            candidate_count = 0

    selected_target_index = target.index if target is not None else None
    selected_capability = (target.capabilities[0] if (target is not None and getattr(target, "capabilities", None))
                           else (target.actions[0] if (target is not None and getattr(target, "actions", None)) else request.op.value))
    risk_tier = request.gate.risk.value if (request.gate is not None and getattr(request.gate, "risk", None) is not None) else None

    state_changed_val = result.evidence.get("state_changed") if ("state_changed" in result.evidence) else (
        result.status.value == "SUCCESS" or result.verification.value == "VERIFIED" or
        bool(result.evidence.get("ui_changed")) or bool(result.evidence.get("control_state_changed"))
    )

    return StepAuditRecord(
        session_id=request.session_id, step=step, op=request.op.value, decision_source=source,
        target_summary=target_summary(target, summary_app, key),
        gate_decision=f"{request.gate.outcome.value}:{request.gate.risk.value}:{request.gate.reason}",
        status=result.status.value, execution=result.execution.value, verification=result.verification.value,
        mechanism=result.mechanism, ax_error=result.ax_error, latency_ms=result.latency_ms,
        state_layers=sorted(layer.value for layer in result.state_layers),
        candidate_count=candidate_count,
        selected_target_index=selected_target_index,
        selected_capability=selected_capability,
        risk_tier=risk_tier,
        state_changed=bool(state_changed_val),
        obs_id=request.obs_id,
        reason_code=_reason_code(result.reason))


def record_for_decision(session_id: str, step: int, source: DecisionSource, op: Optional[str],
                        target: Optional[ObservedTarget], app: Optional[AppIdentity], state: str,
                        reason: Optional[str], key: Optional[str] = None, obs: Optional[Any] = None,
                        gate: Optional[Any] = None) -> StepAuditRecord:
    """A decision that did not reach the worker: ASK / BLOCKED / DONE / STOP / refused by resolver or gate."""
    status = {"DONE_VERIFIED": "SUCCESS", "DONE_UNVERIFIED": "NOT_VERIFIABLE", "CANCELLED": "CANCELLED",
              "ERROR": "FAILED"}.get(state, "STALE" if reason and "STALE" in reason.upper() else "BLOCKED")

    candidate_count = None
    if obs is not None:
        if getattr(obs, "targets", None):
            candidate_count = len(obs.targets)
        elif getattr(obs, "nodes", None):
            candidate_count = len(obs.nodes)
        else:
            candidate_count = 0

    selected_target_index = target.index if target is not None else None
    selected_capability = (target.capabilities[0] if (target is not None and getattr(target, "capabilities", None))
                           else (target.actions[0] if (target is not None and getattr(target, "actions", None)) else op))
    risk_tier = gate.risk.value if (gate is not None and getattr(gate, "risk", None) is not None) else None
    obs_id = obs.obs_id if obs is not None else None
    gate_dec_str = f"{gate.outcome.value}:{gate.risk.value}:{gate.reason}" if gate is not None \
        else f"DECISION:{state}:{reason or ''}"[:120]

    return StepAuditRecord(
        session_id=session_id, step=step, op=op, decision_source=source,
        target_summary=target_summary(target, app, key),
        gate_decision=gate_dec_str, status=status, execution="NOT_EXECUTED",
        verification="NOT_APPLICABLE",
        candidate_count=candidate_count,
        selected_target_index=selected_target_index,
        selected_capability=selected_capability,
        risk_tier=risk_tier,
        state_changed=False,
        obs_id=obs_id,
        reason_code=_reason_code(reason, gate.reason if gate is not None else None))

