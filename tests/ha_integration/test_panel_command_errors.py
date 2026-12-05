"""Panel command failures surface as HomeAssistantError, with one retry.

A ``RequestTimeoutError`` used to escape as a bare ``TimeoutError``. That
aborted the calling automation in a way ``continue_on_error`` cannot
catch, and it happened on a real Omni IIe when two unit commands went out
back to back.
"""

from __future__ import annotations

import pytest
from custom_components.omni_pca import panel_command
from custom_components.omni_pca.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from omni_pca.commands import CommandFailedError
from omni_pca.connection import ConnectionError as OmniConnectionError
from omni_pca.connection import RequestTimeoutError


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(panel_command, "RETRY_DELAY_S", 0)


def _client(hass: HomeAssistant, entry_id: str):  # type: ignore[no-untyped-def]
    return hass.data[DOMAIN][entry_id].client


def _unit_light(hass: HomeAssistant, index: int) -> str:
    matches = [
        s.entity_id
        for s in hass.states.async_all("light")
        if s.attributes.get("unit_index") == index
    ]
    assert len(matches) == 1
    return matches[0]


def _flaky(real, failures: list[BaseException]):  # type: ignore[no-untyped-def]
    """Raise each queued failure once, then pass through to ``real``."""
    calls: list[tuple] = []

    async def wrapper(*args, **kwargs):  # type: ignore[no-untyped-def]
        calls.append(args)
        if failures:
            raise failures.pop(0)
        return await real(*args, **kwargs)

    return wrapper, calls


async def test_light_retries_once_after_a_timeout(
    hass: HomeAssistant, configured_panel
) -> None:
    client = _client(hass, configured_panel.entry_id)
    wrapper, calls = _flaky(
        client.set_unit_level, [RequestTimeoutError("no reply for opcode=20")]
    )
    client.set_unit_level = wrapper  # type: ignore[method-assign]
    entity_id = _unit_light(hass, 1)

    await hass.services.async_call(
        "light",
        "turn_on",
        {"entity_id": entity_id, "brightness": 191},
        blocking=True,
    )

    assert len(calls) == 2
    assert hass.states.get(entity_id).state == "on"


async def test_light_raises_ha_error_after_two_timeouts(
    hass: HomeAssistant, configured_panel
) -> None:
    client = _client(hass, configured_panel.entry_id)
    wrapper, calls = _flaky(
        client.turn_unit_off,
        [RequestTimeoutError("no reply"), RequestTimeoutError("no reply")],
    )
    client.turn_unit_off = wrapper  # type: ignore[method-assign]

    with pytest.raises(HomeAssistantError, match="after one retry"):
        await hass.services.async_call(
            "light", "turn_off", {"entity_id": _unit_light(hass, 2)}, blocking=True
        )
    assert len(calls) == 2


async def test_continue_on_error_now_catches_a_timeout(
    hass: HomeAssistant, configured_panel
) -> None:
    """The automation-level symptom: a script carries on past the failure."""
    from homeassistant.setup import async_setup_component

    client = _client(hass, configured_panel.entry_id)
    wrapper, _ = _flaky(
        client.set_unit_level,
        [RequestTimeoutError("no reply"), RequestTimeoutError("no reply")],
    )
    client.set_unit_level = wrapper  # type: ignore[method-assign]
    other = _unit_light(hass, 2)

    assert await async_setup_component(
        hass,
        "script",
        {
            "script": {
                "flaky": {
                    "sequence": [
                        {
                            "action": "light.turn_on",
                            "target": {"entity_id": _unit_light(hass, 1)},
                            "data": {"brightness_pct": 75},
                            "continue_on_error": True,
                        },
                        {
                            "action": "light.turn_on",
                            "target": {"entity_id": other},
                        },
                    ]
                }
            }
        },
    )
    await hass.services.async_call("script", "flaky", blocking=True)
    await hass.async_block_till_done()

    assert hass.states.get(other).state == "on"


async def test_button_is_not_retried(
    hass: HomeAssistant, configured_panel
) -> None:
    client = _client(hass, configured_panel.entry_id)
    wrapper, calls = _flaky(client.execute_button, [RequestTimeoutError("no reply")])
    client.execute_button = wrapper  # type: ignore[method-assign]
    [button] = [
        s.entity_id
        for s in hass.states.async_all("button")
        if s.entity_id.endswith("good_morning")
    ]

    with pytest.raises(HomeAssistantError, match="No reply from the panel for button$"):
        await hass.services.async_call(
            "button", "press", {"entity_id": button}, blocking=True
        )
    assert len(calls) == 1


async def test_rejection_and_connection_errors_are_not_retried(
    hass: HomeAssistant, configured_panel
) -> None:
    client = _client(hass, configured_panel.entry_id)
    wrapper, calls = _flaky(
        client.turn_unit_on,
        [CommandFailedError("nak"), OmniConnectionError("socket closed")],
    )
    client.turn_unit_on = wrapper  # type: ignore[method-assign]
    entity_id = _unit_light(hass, 1)

    with pytest.raises(HomeAssistantError, match="Panel rejected"):
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": entity_id}, blocking=True
        )
    with pytest.raises(HomeAssistantError, match="connection error"):
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": entity_id}, blocking=True
        )
    assert len(calls) == 2
