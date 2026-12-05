"""
Unit and Integration Tests for Vision-Based Fallback Layer (EVIE Phase Step 6 & Hard Rules).

Verifies:
1. Unified VLM Client interface & provider injection.
2. HARD RULE ENFORCEMENT: Predicted (X, Y) coordinates from VLM are NEVER clicked directly;
   they MUST map through macOS `AXUIElementCopyElementAtPosition`.
3. Valid AXElement at (X, Y) resolves to a concrete ResolvedTarget for standard AX action execution.
4. Background space / AX resolution failure (err != 0) falls through to CLARIFICATION_NEEDED.
5. Integration with the resolver pipeline intercepts CONTROL_NOT_FOUND errors before CLARIFICATION_NEEDED state.
"""

import unittest
from unittest.mock import MagicMock, patch

from services.computer_control.models import (
    AppIdentity,
    Frame,
    Observation,
    ObservedTarget,
    ResolutionMethod,
    SettleInfo,
    SettleStatus,
)
from services.computer_control.resolver import TargetSpec, resolve
from services.computer_control.vision_fallback import (
    VLMClient,
    resolve_vision_fallback,
    set_vlm_client,
)


class TestVisionFallbackUnit(unittest.TestCase):
    def test_vlm_client_stub_and_provider_injection(self):
        client = VLMClient()
        # Default unconfigured stub returns None
        self.assertIsNone(client.locate_control("fake_b64", "camera icon"))

        # Provider injection
        def mock_vlm(image_b64, desc):
            if "camera" in desc:
                return (120.0, 240.0)
            return None

        client.set_provider(mock_vlm)
        self.assertEqual(client.locate_control("fake_b64", "camera icon"), (120.0, 240.0))
        self.assertIsNone(client.locate_control("fake_b64", "nonexistent icon"))

    def test_hard_rule_enforcement_uses_ax_copy_element_at_position(self):
        vlm_client = VLMClient(provider_fn=lambda img, desc: (150.0, 250.0))
        mock_ax_element = MagicMock(name="AXUIElementRef_CameraBtn")

        element_at_pos_calls = []

        def mock_copy_element_at_pos(x, y, ax_backend=None):
            element_at_pos_calls.append((x, y))
            return 0, mock_ax_element

        obs = Observation(
            obs_id="obs_test_1",
            app=AppIdentity(bundle_id="com.apple.PhotoBooth", pid=100),
            running_apps=(),
            targets=(),
            taken_at=100.0,
            settle=SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=0),
            fingerprint="fp1",
        )

        res = resolve_vision_fallback(
            obs,
            "shutter button",
            vlm_client=vlm_client,
            screenshot_fn=lambda: "fake_base64_image_data",
            element_at_pos_fn=mock_copy_element_at_pos,
        )

        # 1. HARD RULE: AXUIElementCopyElementAtPosition must be called with predicted (x, y)
        self.assertEqual(len(element_at_pos_calls), 1)
        self.assertEqual(element_at_pos_calls[0], (150.0, 250.0))

        # 2. Result must be resolved target mapped from the AXElement
        self.assertIsNotNone(res)
        self.assertEqual(res.obs_id, "obs_test_1")
        self.assertEqual(res.target.role, "AXButton")
        self.assertEqual(res.target.label, "shutter button")

    def test_vision_fallback_returns_none_when_coordinates_resolve_to_nothing(self):
        # VLM predicts coordinates, but AXUIElementCopyElementAtPosition returns err != 0 (background space)
        vlm_client = VLMClient(provider_fn=lambda img, desc: (999.0, 999.0))

        def mock_copy_element_at_pos(x, y, ax_backend=None):
            return -25204, None  # macOS AX error code for no element at position

        obs = Observation(
            obs_id="obs_test_2",
            app=AppIdentity(bundle_id="com.apple.PhotoBooth", pid=100),
            running_apps=(),
            targets=(),
            taken_at=100.0,
            settle=SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=0),
            fingerprint="fp2",
        )

        res = resolve_vision_fallback(
            obs,
            "missing shutter button",
            vlm_client=vlm_client,
            screenshot_fn=lambda: "fake_base64_image_data",
            element_at_pos_fn=mock_copy_element_at_pos,
        )

        # Must return None so pipeline falls through to CLARIFICATION_NEEDED
        self.assertIsNone(res)

    def test_vision_fallback_returns_none_when_vlm_returns_none(self):
        vlm_client = VLMClient(provider_fn=lambda img, desc: None)

        obs = Observation(
            obs_id="obs_test_3",
            app=AppIdentity(bundle_id="com.apple.PhotoBooth", pid=100),
            running_apps=(),
            targets=(),
            taken_at=100.0,
            settle=SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=0),
            fingerprint="fp3",
        )

        res = resolve_vision_fallback(
            obs,
            "nonexistent control",
            vlm_client=vlm_client,
            screenshot_fn=lambda: "fake_base64_image_data",
        )

        self.assertIsNone(res)


class TestVisionFallbackResolverIntegration(unittest.TestCase):
    def setUp(self):
        self.vlm_client = VLMClient(provider_fn=lambda img, desc: (300.0, 400.0) if "camera" in desc else None)
        set_vlm_client(self.vlm_client)

    def tearDown(self):
        set_vlm_client(None)

    @patch("services.computer_control.vision_fallback.capture_screenshot", return_value="fake_b64")
    @patch("services.computer_control.vision_fallback.copy_element_at_position")
    def test_resolver_intercepts_control_not_found_with_vision_fallback(self, mock_copy_pos, mock_screenshot):
        mock_ax_el = MagicMock(name="AXElement_Shutter")
        mock_copy_pos.return_value = (0, mock_ax_el)

        obs = Observation(
            obs_id="obs_photobooth_1",
            app=AppIdentity(bundle_id="com.apple.PhotoBooth", pid=100),
            running_apps=(),
            targets=(
                # Target list in observation does not contain "camera shutter button"
                ObservedTarget(index=0, obs_id="obs_photobooth_1", role="AXWindow", label="Main Application Window", frame=Frame(x=0, y=0, width=800, height=600)),
            ),
            taken_at=100.0,
            settle=SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=0),
            fingerprint="fp_pb",
        )

        spec = TargetSpec(obs_id="obs_photobooth_1", label="camera shutter button")

        # Call resolver
        outcome = resolve(obs, spec, utterance="click camera shutter button")

        # Verify vision fallback intercepted the CONTROL_NOT_FOUND failure and returned RESOLVED
        self.assertEqual(outcome.kind, "RESOLVED")
        self.assertIsNotNone(outcome.target)
        self.assertEqual(outcome.target.target.label, "click camera shutter button")

        # Verify hard rule: copy_element_at_position was invoked with predicted (300.0, 400.0)
        mock_copy_pos.assert_called_once_with(300.0, 400.0, None)


if __name__ == "__main__":
    unittest.main()
