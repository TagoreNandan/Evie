import pytest
from typing import Set
from services.computer_control.models import ObservedTarget, Sensitivity
from services.computer_control.actions import discover_capabilities


class TargetBuilder:
    """Helper to build ObservedTarget instances for testing capability discovery."""
    @staticmethod
    def create(role: str, subrole: str = "", actions: Set[str] = None, settable: Set[str] = None,
               enabled: bool = True, is_secure: bool = False) -> ObservedTarget:
        actions_set = set(actions) if actions is not None else {"AXPress"}
        settable_set = set(settable) if settable is not None else set()
        caps = discover_capabilities(role=role, subrole=subrole, actions=actions_set,
                                     settable=settable_set, enabled=enabled, is_secure=is_secure)
        sensitivity = frozenset({Sensitivity.SECURE_FIELD}) if is_secure else frozenset()
        return ObservedTarget(
            index=0,
            obs_id="obs-123",
            role=role,
            subrole=subrole if subrole else None,
            label="Test Element",
            identifier="test-id",
            enabled=enabled,
            actions=tuple(sorted(actions_set)),
            settable=tuple(sorted(settable_set)),
            sensitivity=sensitivity,
            capabilities=caps,
        )


def test_button_capabilities():
    caps = discover_capabilities(role="AXButton", subrole="", actions={"AXPress"})
    assert caps == ("press",)

    target = TargetBuilder.create("AXButton", actions={"AXPress"})
    assert target.capabilities == ("press",)


def test_checkbox_capabilities():
    caps = discover_capabilities(role="AXCheckBox", subrole="", actions={"AXPress"})
    assert "press" in caps
    assert "toggle" in caps

    target = TargetBuilder.create("AXCheckBox", actions={"AXPress"})
    assert "press" in target.capabilities
    assert "toggle" in target.capabilities


def test_textfield_capabilities():
    caps = discover_capabilities(role="AXTextField", subrole="", actions={"AXPress"}, settable={"AXValue", "AXSelectedText"})
    expected = ("focus", "type", "replace", "select", "clear")
    for cap in expected:
        assert cap in caps

    target = TargetBuilder.create("AXTextField", settable={"AXValue"})
    for cap in expected:
        assert cap in target.capabilities

    caps_area = discover_capabilities(role="AXTextArea", subrole="", settable={"AXValue"})
    for cap in expected:
        assert cap in caps_area


def test_tab_capabilities():
    caps = discover_capabilities(role="AXRadioButton", subrole="AXTabButton", actions={"AXPress"})
    assert caps == ("select",)

    caps_tab = discover_capabilities(role="AXTab", subrole="", actions={"AXPress"})
    assert caps_tab == ("select",)


def test_menuitem_capabilities():
    caps = discover_capabilities(role="AXMenuItem", subrole="", actions={"AXPress"})
    assert caps == ("select",)


def test_scrollarea_capabilities():
    caps = discover_capabilities(role="AXScrollArea", subrole="")
    assert caps == ("scroll",)


def test_window_capabilities():
    caps = discover_capabilities(role="AXWindow", subrole="AXStandardWindow", actions={"AXRaise"})
    expected = ("focus", "switch", "close", "minimize")
    for cap in expected:
        assert cap in caps


def test_slider_capabilities():
    caps = discover_capabilities(role="AXSlider", subrole="", actions={"AXIncrement", "AXDecrement"}, settable={"AXValue"})
    expected = ("set", "increment", "decrement")
    for cap in expected:
        assert cap in caps

    target = TargetBuilder.create("AXSlider", actions={"AXIncrement", "AXDecrement"}, settable={"AXValue"})
    for cap in expected:
        assert cap in target.capabilities


def test_unsupported_role():
    caps = discover_capabilities(role="AXUnknownRole", subrole="")
    assert caps == ()

    caps_image = discover_capabilities(role="AXImage", subrole="")
    assert caps_image == ()


def test_disabled_element_blocked_capabilities():
    caps = discover_capabilities(role="AXButton", subrole="", actions={"AXPress"}, enabled=False)
    assert caps == ()

    target = TargetBuilder.create("AXButton", actions={"AXPress"}, enabled=False)
    assert target.capabilities == ()

    caps_slider = discover_capabilities(role="AXSlider", subrole="", actions={"AXIncrement"}, enabled=False)
    assert caps_slider == ()


def test_secure_element_capability_restrictions():
    caps = discover_capabilities(role="AXTextField", subrole="", is_secure=True)
    assert caps == ()

    target = TargetBuilder.create("AXTextField", is_secure=True)
    assert target.capabilities == ()


def test_no_application_specific_branching():
    # Verify that capability discovery depends ONLY on role/subrole/actions/settable/enabled/is_secure
    # and has no app_id or bundle_id parameter.
    import inspect
    sig = inspect.signature(discover_capabilities)
    params = set(sig.parameters.keys())
    assert "app" not in params
    assert "bundle_id" not in params
    assert "app_id" not in params
    assert params == {"role", "subrole", "actions", "settable", "enabled", "is_secure"}
