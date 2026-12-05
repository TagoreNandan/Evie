"""
Vision-based fallback layer for locating unlabeled/icon-only controls (EVIE Phase Step 6 & Hard Rules).

When deterministic and semantic accessibility element resolution fails to locate a control (CONTROL_NOT_FOUND),
this module intercepts the failure BEFORE triggering the CLARIFICATION_NEEDED state.

Pipeline & Hard Rule Guarantees:
1. Captures a high-resolution screenshot of the display (using `screencapture -x` or Quartz).
2. Prompts a Unified VLM Client interface (passing base64 image + target description) to predict (X, Y) coordinates.
3. HARD RULE ENFORCEMENT: Model outputs are NEVER used directly for synthetic mouse clicks. The predicted (X, Y)
   coordinates MUST be passed into macOS native `AXUIElementCopyElementAtPosition(system_wide, x, y)` to resolve
   the visual estimate back to a concrete, verifiable macOS Accessibility Element.
4. If a valid AXUIElement is returned at (X, Y), constructs/returns a ResolvedTarget for standard AX action dispatch.
5. If VLM fails, coordinates return nothing/background (AX error != 0), or AX resolution fails, falls through to CLARIFICATION_NEEDED.
"""

import base64
import logging
import os
import subprocess
import sys
import tempfile
from typing import Any, Callable, Dict, Optional, Tuple, Union

logger = logging.getLogger(__name__)

from services.computer_control.models import (
    Frame,
    Observation,
    ObservedTarget,
    ResolutionMethod,
    ResolvedTarget,
)


class VLMClient:
    """
    Unified VLM Client interface.
    Accepts base64 encoded image and target description, returning predicted (X, Y) screen coordinates.
    """

    def __init__(self, provider_fn: Optional[Callable[[str, str], Optional[Tuple[float, float]]]] = None):
        self._provider_fn = provider_fn

    def set_provider(self, provider_fn: Optional[Callable[[str, str], Optional[Tuple[float, float]]]]) -> None:
        self._provider_fn = provider_fn

    def locate_control(self, image_b64: str, target_description: str) -> Optional[Tuple[float, float]]:
        """
        Locates a control from an image and text description.
        Returns (x, y) float coordinates if identified by the vision model, or None if not found.
        """
        if self._provider_fn is not None:
            return self._provider_fn(image_b64, target_description)
        logger.info("VLMClient: Default stub provider invoked for '%s' (unconfigured)", target_description)
        return None


_GLOBAL_VLM_CLIENT: Optional[VLMClient] = None


def get_vlm_client() -> VLMClient:
    global _GLOBAL_VLM_CLIENT
    if _GLOBAL_VLM_CLIENT is None:
        _GLOBAL_VLM_CLIENT = VLMClient()
    return _GLOBAL_VLM_CLIENT


def set_vlm_client(client: Optional[VLMClient]) -> None:
    global _GLOBAL_VLM_CLIENT
    _GLOBAL_VLM_CLIENT = client


def capture_screenshot() -> Optional[str]:
    """
    Captures a high-resolution screenshot using native macOS tools (`screencapture -x`).
    Returns base64 encoded PNG data, or None on failure.
    """
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp_path = tmp.name

    try:
        res = subprocess.run(
            ["screencapture", "-x", tmp_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        if res.returncode == 0 and os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 0:
            with open(tmp_path, "rb") as f:
                return base64.b64encode(f.read()).decode("ascii")
    except Exception as e:
        logger.warning("capture_screenshot failed: %s", e)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return None


def copy_element_at_position(x: float, y: float, ax_backend: Any = None) -> Tuple[int, Any]:
    """
    HARD RULE ENFORCEMENT:
    Calls macOS native `AXUIElementCopyElementAtPosition` with system-wide AX element and (X, Y).
    Resolves raw visual coordinates back to a concrete macOS Accessibility Element.
    Returns (error_code, ax_element_ref).
    """
    if ax_backend is not None and hasattr(ax_backend, "copy_element_at_position"):
        return ax_backend.copy_element_at_position(x, y)

    try:
        import ApplicationServices

        system = ApplicationServices.AXUIElementCreateSystemWide()
        ApplicationServices.AXUIElementSetMessagingTimeout(system, 2.0)
        err, element = ApplicationServices.AXUIElementCopyElementAtPosition(system, float(x), float(y), None)
        return int(err), element if err == 0 else None
    except Exception as e:
        logger.warning("copy_element_at_position failed: %s", e)
        return -1, None


def resolve_vision_fallback(
    observation: Optional[Observation],
    target_description: str,
    vlm_client: Optional[VLMClient] = None,
    ax_backend: Any = None,
    screenshot_fn: Optional[Callable[[], Optional[str]]] = None,
    element_at_pos_fn: Optional[Callable[[float, float, Any], Tuple[int, Any]]] = None,
    timeout_s: float = 5.0,
) -> Optional[ResolvedTarget]:
    """
    Executes vision-based fallback resolution for an unresolved control target.

    Enforces the Hard Rule with strict asynchronous timeout (5.0s):
    1. Screenshot captured using native macOS tools.
    2. VLM model predicts (x, y) coordinates.
    3. (x, y) passed into macOS native `AXUIElementCopyElementAtPosition` to resolve AX element.
    4. If AX element resolved, returns a ResolvedTarget with method=ResolutionMethod.SEMANTIC.
    5. If any step fails, times out, or resolves to nothing/background (err != 0), returns None.
    """
    import concurrent.futures

    def _execute() -> Optional[ResolvedTarget]:
        client = vlm_client or get_vlm_client()
        get_image = screenshot_fn or capture_screenshot
        get_ax_el = element_at_pos_fn or copy_element_at_position

        image_b64 = get_image()
        if not image_b64:
            logger.warning("Vision fallback: Screenshot capture returned empty image.")
            return None

        coords = client.locate_control(image_b64, target_description)
        if coords is None:
            logger.info("Vision fallback: VLM model did not locate control '%s'.", target_description)
            return None

        x, y = coords
        err, ax_el = get_ax_el(x, y, ax_backend)

        if err != 0 or ax_el is None:
            logger.info("Vision fallback: AXUIElementCopyElementAtPosition(%f, %f) returned no element (err=%d).", x, y, err)
            return None

        # Check if coordinate hits a non-container target in observation
        matched_target: Optional[ObservedTarget] = None
        if observation and observation.targets:
            candidates = []
            for t in observation.targets:
                if t.role not in ("AXWindow", "AXApplication") and t.frame and (t.frame.x <= x <= t.frame.x + t.frame.width) and (t.frame.y <= y <= t.frame.y + t.frame.height):
                    candidates.append(t)
            if candidates:
                # Pick smallest frame candidate
                candidates.sort(key=lambda c: c.frame.width * c.frame.height if c.frame else 999999.0)
                matched_target = candidates[0]

        if matched_target is None:
            idx = len(observation.targets) if observation and observation.targets else 0
            role = "AXButton"
            label = target_description
            frame = Frame(x=max(0.0, x - 10.0), y=max(0.0, y - 10.0), width=20.0, height=20.0)

            if ax_backend is not None and hasattr(ax_backend, "copy"):
                err_r, r_val = ax_backend.copy(ax_el, "AXRole")
                if err_r == 0 and r_val:
                    role = str(r_val)
                err_l, l_val = ax_backend.copy(ax_el, "AXTitle")
                if err_l == 0 and l_val:
                    label = str(l_val)

            matched_target = ObservedTarget(
                index=idx,
                obs_id=observation.obs_id if observation else "obs_vision",
                role=role,
                label=label,
                frame=frame,
                enabled=True,
                on_screen=True,
            )

        logger.info(
            "Vision fallback SUCCESS: Resolved control '%s' at (%f, %f) via AXUIElementCopyElementAtPosition to role=%s",
            target_description,
            x,
            y,
            matched_target.role,
        )

        return ResolvedTarget(
            target=matched_target,
            method=ResolutionMethod.SEMANTIC,
            obs_id=observation.obs_id if observation else "obs_vision",
        )

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(_execute)
            return future.result(timeout=timeout_s)
    except concurrent.futures.TimeoutError:
        logger.warning("Vision fallback TIMEOUT: VLM call timed out after %.1f s", timeout_s)
        return None
    except Exception as e:
        logger.warning("Vision fallback EXCEPTION: %s", e)
        return None
