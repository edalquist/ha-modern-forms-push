"""Pure helpers for merging AWS IoT shadow updates onto aiomodernforms Device models."""

from __future__ import annotations

from typing import Any

from aiomodernforms.const import (
    INFO_CLIENT_ID,
    INFO_DEVICE_NAME,
    INFO_MAC,
    STATE_ADAPTIVE_LEARNING,
    STATE_DECOMMISSION,
    STATE_FAN_DIRECTION,
    STATE_FAN_POWER,
    STATE_FAN_SLEEP_TIMER,
    STATE_FAN_SPEED,
    STATE_LIGHT_BRIGHTNESS,
    STATE_LIGHT_FIXTURES,
    STATE_LIGHT_POWER,
    STATE_LIGHT_SLEEP_TIMER,
)
from aiomodernforms.models import Device as ModernFormsDeviceState, Generation, State
from aiomodernforms_cloud.models import ShadowState

_TRACKED_STATE_ATTRS = (
    "fan_on",
    "fan_speed",
    "fan_direction",
    "fan_sleep_timer",
    "light_on",
    "light_brightness",
    "light_sleep_timer",
    "adaptive_learning_enabled",
    "decommission",
)


def normalize_client_id(
    info_client_id: str | None,
    mac_address: str | None,
) -> str | None:
    """Resolve the AWS IoT Core ``thingName`` (``MF_<MAC>``) for a local device."""
    if info_client_id:
        return info_client_id.strip()
    if mac_address:
        cleaned = mac_address.replace(":", "").replace("-", "").strip().upper()
        if cleaned:
            return f"MF_{cleaned}"
    return None


def shadow_to_device(
    shadow: ShadowState,
    *,
    client_id: str,
    device_name: str | None = None,
    mac_address: str | None = None,
) -> ModernFormsDeviceState:
    """Construct an ``aiomodernforms.models.Device`` from a cloud ``ShadowState``."""
    raw = dict(shadow.raw)
    info_data = dict(raw)
    info_data.setdefault(INFO_CLIENT_ID, client_id)
    if not info_data.get(INFO_DEVICE_NAME):
        info_data[INFO_DEVICE_NAME] = device_name or client_id
    if not info_data.get(INFO_MAC):
        info_data[INFO_MAC] = mac_address or shadow.mac or ""

    state_data = dict(raw)
    if shadow.fan_on is not None:
        state_data.setdefault(STATE_FAN_POWER, shadow.fan_on)
    if shadow.fan_speed is not None:
        state_data.setdefault(STATE_FAN_SPEED, shadow.fan_speed)
    if shadow.fan_direction is not None:
        state_data.setdefault(STATE_FAN_DIRECTION, shadow.fan_direction)
    if shadow.fan_sleep_timer is not None:
        state_data.setdefault(STATE_FAN_SLEEP_TIMER, shadow.fan_sleep_timer)
    if shadow.light_on is not None:
        state_data.setdefault(STATE_LIGHT_POWER, shadow.light_on)
    if shadow.light_brightness is not None:
        state_data.setdefault(STATE_LIGHT_BRIGHTNESS, shadow.light_brightness)
    if shadow.light_sleep_timer is not None:
        state_data.setdefault(STATE_LIGHT_SLEEP_TIMER, shadow.light_sleep_timer)
    if shadow.adaptive_learning is not None:
        state_data.setdefault(STATE_ADAPTIVE_LEARNING, shadow.adaptive_learning)
    if shadow.decommission is not None:
        state_data.setdefault(STATE_DECOMMISSION, shadow.decommission)

    return ModernFormsDeviceState(state_data=state_data, info_data=info_data)


def apply_shadow_to_device(
    device: ModernFormsDeviceState,
    shadow: ShadowState,
) -> tuple[ModernFormsDeviceState, bool]:
    """Return a new ``Device`` with non-None ``shadow`` fields applied and a change flag.

    Does not mutate ``device`` in place.

    For Gen1/2/3 single-light fans, ``STATE_LIGHT_FIXTURES`` is dropped from the
    rebuilt dict so ``State.from_dict()`` regenerates the single ``Light`` fixture
    with the updated power and brightness. For Gen4 multi-fixture fans, the
    existing ``light_fixtures`` list is preserved until the debounced local
    refresh reconciles individual addressed fixtures.
    """
    state_dict: dict[str, Any] = device.state.to_dict()

    updates: dict[str, Any] = {}
    if shadow.fan_on is not None:
        updates[STATE_FAN_POWER] = shadow.fan_on
    if shadow.fan_speed is not None:
        updates[STATE_FAN_SPEED] = shadow.fan_speed
    if shadow.fan_direction is not None:
        updates[STATE_FAN_DIRECTION] = shadow.fan_direction
    if shadow.fan_sleep_timer is not None:
        updates[STATE_FAN_SLEEP_TIMER] = shadow.fan_sleep_timer
    if shadow.light_on is not None:
        updates[STATE_LIGHT_POWER] = shadow.light_on
    if shadow.light_brightness is not None:
        updates[STATE_LIGHT_BRIGHTNESS] = shadow.light_brightness
    if shadow.light_sleep_timer is not None:
        updates[STATE_LIGHT_SLEEP_TIMER] = shadow.light_sleep_timer
    if shadow.adaptive_learning is not None:
        updates[STATE_ADAPTIVE_LEARNING] = shadow.adaptive_learning
    if shadow.decommission is not None:
        updates[STATE_DECOMMISSION] = shadow.decommission

    if not updates:
        return device, False

    state_dict.update(updates)

    fixtures = device.state.light_fixtures
    is_single_unaddressed = (
        device.generation != Generation.GEN4
        and len(fixtures) == 1
        and fixtures[0].address is None
    )
    if is_single_unaddressed:
        state_dict.pop(STATE_LIGHT_FIXTURES, None)

    new_state = State.from_dict(state_dict)

    changed = any(
        getattr(device.state, attr) != getattr(new_state, attr)
        for attr in _TRACKED_STATE_ATTRS
    )
    if not changed:
        return device, False

    new_device = ModernFormsDeviceState(
        state_data={},
        info_data={},
        generation=device.generation,
    )
    new_device.info = device.info
    new_device.state = new_state
    new_device.generation = device.generation
    return new_device, True
