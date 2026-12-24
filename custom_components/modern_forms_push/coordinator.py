"""Coordinator for a single Modern Forms fan within the shared Hub integration."""

from __future__ import annotations

from datetime import timedelta
import logging
import time
from typing import TYPE_CHECKING, Any, override

from aiomodernforms import (
    ModernFormsDevice,
    ModernFormsError,
    ModernFormsNotSupportedError,
)
from aiomodernforms.models import Device as ModernFormsDeviceState, Generation
from aiomodernforms_cloud.exceptions import (
    ModernFormsAuthError,
    ModernFormsCloudError,
)
from aiomodernforms_cloud.models import ShadowDocument, ShadowState

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_ENABLE_LOCAL_RECONCILE,
    CONF_LOCAL_POLL_INTERVAL,
    CONF_MQTT_HEARTBEAT_INTERVAL,
    DEFAULT_CLOUD_FALLBACK_POLL_INTERVAL,
    DEFAULT_CLOUD_POLL_INTERVAL,
    DEFAULT_ENABLE_LOCAL_RECONCILE,
    DEFAULT_LOCAL_COMMAND_COOLDOWN_SECONDS,
    DEFAULT_LOCAL_POLL_INTERVAL,
    DEFAULT_MQTT_HEARTBEAT_INTERVAL,
    DEFAULT_RECONCILE_DEBOUNCE_SECONDS,
    DOMAIN,
)
from .shadow_merge import (
    apply_shadow_to_device,
    extract_shadow_patch,
    shadow_to_device,
)

if TYPE_CHECKING:
    from .hub import ModernFormsHub

_LOGGER = logging.getLogger(__name__)

type ModernFormsConfigEntry = ConfigEntry[ModernFormsHub]


class ModernFormsDataUpdateCoordinator(DataUpdateCoordinator[ModernFormsDeviceState]):
    """Manages local polling, cloud fallback, and hybrid MQTT push for one fan."""

    config_entry: ModernFormsConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ModernFormsConfigEntry,
        *,
        hub: ModernFormsHub,
        client_id: str,
        device_name: str,
        host: str | None = None,
        mac_address: str | None = None,
    ) -> None:
        """Initialize the coordinator for a single Modern Forms device."""
        self.hub = hub
        self._client_id = client_id
        self._device_name = device_name
        self.host = (host or "").strip() or None
        self._mac_address = mac_address or ""
        self.modern_forms: ModernFormsDevice | None = (
            ModernFormsDevice(self.host, session=async_get_clientsession(hass))
            if self.host
            else None
        )

        options = config_entry.options
        self._local_poll_interval = float(
            options.get(CONF_LOCAL_POLL_INTERVAL, DEFAULT_LOCAL_POLL_INTERVAL)
        )
        self._mqtt_heartbeat_interval = float(
            options.get(CONF_MQTT_HEARTBEAT_INTERVAL, DEFAULT_MQTT_HEARTBEAT_INTERVAL)
        )
        self._enable_local_reconcile = bool(
            options.get(CONF_ENABLE_LOCAL_RECONCILE, DEFAULT_ENABLE_LOCAL_RECONCILE)
        )
        self._cloud_push_active = False
        self._bootstrapped_from_cloud = False
        self._shadow_has_light = False
        self._shutdown = False
        self._last_local_command_ts: float = 0.0
        self._command_cooldown = DEFAULT_LOCAL_COMMAND_COOLDOWN_SECONDS
        self._reconcile_debouncer = Debouncer(
            hass,
            _LOGGER,
            cooldown=DEFAULT_RECONCILE_DEBOUNCE_SECONDS,
            immediate=False,
            function=self.async_request_refresh,
        )

        initial_interval = (
            self._local_poll_interval
            if self.has_local_connection
            else float(DEFAULT_CLOUD_FALLBACK_POLL_INTERVAL)
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"{DOMAIN}_{client_id}",
            update_interval=timedelta(seconds=initial_interval),
        )

    @property
    def client_id(self) -> str:
        """Return the fan's AWS IoT Core ``clientId`` (``MF_<MAC>``)."""
        return self._client_id

    @property
    def device_name(self) -> str:
        """Return the fan's configured/display name."""
        if self.data is not None and self.data.info.device_name:
            return self.data.info.device_name
        return self._device_name

    @property
    def device_identifier(self) -> str:
        """Immutable HA device/entity identifier derived from AWS IoT clientId."""
        return self._client_id.strip().upper()

    @property
    def has_local_connection(self) -> bool:
        """Return True when this fan has a configured local LAN HTTP client."""
        return self.modern_forms is not None

    @property
    def has_light(self) -> bool:
        """Return True when this fan exposes a light kit."""
        if self.data is None:
            return False
        if self.data.info.light_type:
            return True
        if self.data.generation == Generation.GEN4:
            return bool(self.data.state.light_fixtures)
        if not self.has_local_connection or self._bootstrapped_from_cloud:
            return self._shadow_has_light
        return False

    @property
    def cloud_push_active(self) -> bool:
        """Return True when backed by an active MQTT-over-WSS push session."""
        return self._cloud_push_active

    @callback
    def mark_cloud_bootstrap(self, shadow: ShadowState) -> None:
        """Record that initial state came from an AWS IoT shadow document."""
        self._bootstrapped_from_cloud = True
        self._shadow_has_light = shadow.light_on is not None

    @callback
    def note_local_command(self) -> None:
        """Record a local HA command timestamp to suppress brief cloud echo flicker."""
        self._last_local_command_ts = time.monotonic()

    @callback
    def set_cloud_push_active(
        self, active: bool, *, reschedule: bool = True
    ) -> None:
        """Toggle between relaxed heartbeat polling and fast fallback polling."""
        if self._cloud_push_active == active:
            return
        self._cloud_push_active = active
        if self.has_local_connection:
            target_seconds = (
                self._mqtt_heartbeat_interval if active else self._local_poll_interval
            )
        else:
            target_seconds = (
                float(DEFAULT_CLOUD_POLL_INTERVAL)
                if active
                else float(DEFAULT_CLOUD_FALLBACK_POLL_INTERVAL)
            )
        self.update_interval = timedelta(seconds=target_seconds)
        _LOGGER.debug(
            "Fan %s cloud_push_active=%s (local=%s); poll interval now %.1fs",
            self._client_id,
            active,
            self.has_local_connection,
            target_seconds,
        )
        if not active and reschedule and not self._shutdown:
            schedule = getattr(self, "_schedule_refresh", None)
            if callable(schedule):
                schedule()

    async def async_handle_cloud_push(self, doc: ShadowDocument) -> None:
        """Apply an incoming AWS IoT shadow document using the hybrid strategy."""
        if self._shutdown:
            return
        if self.data is None:
            new_dev = shadow_to_device(
                doc.current,
                client_id=self._client_id,
                device_name=self._device_name,
                mac_address=self._mac_address,
            )
            self.mark_cloud_bootstrap(doc.current)
            if self.has_local_connection:
                self.data = new_dev
                self.async_update_listeners()
                if self._enable_local_reconcile:
                    await self._reconcile_debouncer.async_call()
            else:
                self.async_set_updated_data(new_dev)
            return

        patch = extract_shadow_patch(doc)
        if patch is None:
            _LOGGER.debug(
                "Ignoring shadow document with no reported changes for %s",
                self._client_id,
            )
            return

        updated_device, changed = apply_shadow_to_device(self.data, patch)
        if not changed:
            return

        if self.has_local_connection:
            elapsed = time.monotonic() - self._last_local_command_ts
            if self._last_local_command_ts > 0 and elapsed < self._command_cooldown:
                _LOGGER.debug(
                    "Suppressing cloud echo patch for %s (%.2fs after local command)",
                    self._client_id,
                    elapsed,
                )
                if self._enable_local_reconcile:
                    await self._reconcile_debouncer.async_call()
                return

            # Preserve local LAN availability (last_update_success) and poll schedule.
            self.data = updated_device
            self.async_update_listeners()
            if self._enable_local_reconcile:
                await self._reconcile_debouncer.async_call()
            return

        self.async_set_updated_data(updated_device)

    async def _async_apply_desired_shadow(self, desired: dict[str, Any]) -> None:
        if not desired:
            return
        await self.hub.async_update_shadow(self._client_id, desired)
        if self.data is not None:
            patch = ShadowState.from_dict(desired, client_id=self._client_id)
            updated, changed = apply_shadow_to_device(self.data, patch)
            if changed:
                self.async_set_updated_data(updated)

    def _sleep_shadow_payload(
        self, epoch_key: str, relative_key: str, sleep: int
    ) -> dict[str, int]:
        """Encode sleep timer seconds into the appropriate AWS IoT shadow field."""
        if self.data is not None and self.data.has_relative_timers():
            return {relative_key: 0 if sleep <= 0 else sleep}
        if sleep <= 0:
            return {epoch_key: 0}
        return {epoch_key: int(time.time()) + sleep}

    def _sync_local_device_state(self) -> None:
        """Re-sync coordinator.data to modern_forms._device after local commands."""
        if self.modern_forms is None:
            return
        device = getattr(self.modern_forms, "_device", None)
        if device is not None:
            self.data = device

    async def async_control_fan(
        self,
        *,
        on: bool | None = None,
        speed: int | None = None,
        direction: str | None = None,
        wind: bool | None = None,
        wind_speed: int | None = None,
        sleep: int | None = None,
    ) -> None:
        """Control the fan over local LAN if available, else via AWS IoT shadow."""
        if self.modern_forms is not None:
            kwargs: dict[str, Any] = {}
            if on is not None:
                kwargs["on"] = on
            if speed is not None:
                kwargs["speed"] = speed
            if direction is not None:
                kwargs["direction"] = direction
            if wind is not None:
                kwargs["wind"] = wind
            if wind_speed is not None:
                kwargs["wind_speed"] = wind_speed
            if sleep is not None:
                kwargs["sleep"] = sleep
            await self.modern_forms.fan(**kwargs)
            self._sync_local_device_state()
            return

        if wind is not None or wind_speed is not None:
            raise ModernFormsNotSupportedError(
                "Breeze mode controls require a local LAN connection"
            )
        desired: dict[str, Any] = {}
        if on is not None:
            desired["fanOn"] = on
        if speed is not None:
            desired["fanSpeed"] = speed
        if direction is not None:
            desired["fanDirection"] = direction
        if sleep is not None:
            desired.update(
                self._sleep_shadow_payload("fanSleepTimer", "fanTimer", sleep)
            )
        await self._async_apply_desired_shadow(desired)

    async def async_control_light(
        self,
        address: int | None = None,
        *,
        on: bool | None = None,
        brightness: int | None = None,
        color_temp_kelvin: int | None = None,
        sleep: int | None = None,
    ) -> None:
        """Control the light over local LAN if available, else via AWS IoT shadow."""
        if self.modern_forms is not None:
            kwargs: dict[str, Any] = {}
            if on is not None:
                kwargs["on"] = on
            if brightness is not None:
                kwargs["brightness"] = brightness
            if color_temp_kelvin is not None:
                kwargs["color_temp_kelvin"] = color_temp_kelvin
            if sleep is not None:
                kwargs["sleep"] = sleep
            if address is None:
                await self.modern_forms.light(**kwargs)
            else:
                await self.modern_forms.light_fixture(address, **kwargs)
            self._sync_local_device_state()
            return

        if address is not None or color_temp_kelvin is not None:
            raise ModernFormsNotSupportedError(
                "Addressed light fixtures and color temperature require a local LAN connection"
            )
        desired: dict[str, Any] = {}
        if on is not None:
            desired["lightOn"] = on
        if brightness is not None:
            desired["lightBrightness"] = brightness
        if sleep is not None:
            desired.update(
                self._sleep_shadow_payload("lightSleepTimer", "lightTimer", sleep)
            )
        await self._async_apply_desired_shadow(desired)

    async def async_set_away(self, away: bool) -> None:
        """Toggle Away mode over local LAN if available, else via shadow."""
        if self.modern_forms is not None:
            await self.modern_forms.away(away=away)
            self._sync_local_device_state()
            return
        await self._async_apply_desired_shadow({"awayModeEnabled": away})

    async def async_set_adaptive_learning(self, enabled: bool) -> None:
        """Toggle Adaptive Learning over local LAN if available, else via shadow."""
        if self.modern_forms is not None:
            await self.modern_forms.adaptive_learning(adaptive_learning=enabled)
            self._sync_local_device_state()
            return
        await self._async_apply_desired_shadow({"adaptiveLearning": enabled})

    async def async_reboot(self) -> None:
        """Reboot the fan over local LAN."""
        if self.modern_forms is None:
            raise ModernFormsNotSupportedError(
                "Local connection required to reboot device"
            )
        await self.modern_forms.reboot()

    @override
    async def async_shutdown(self) -> None:
        """Cancel any pending local reconcile timer on unload."""
        self._shutdown = True
        self._reconcile_debouncer.async_cancel()
        await super().async_shutdown()

    @override
    async def _async_update_data(self) -> ModernFormsDeviceState:
        """Fetch device state locally when configured, else from AWS IoT shadow."""
        if self.modern_forms is not None:
            try:
                device = await self.modern_forms.update(
                    full_update=not self.last_update_success
                )
            except ModernFormsError as error:
                raise UpdateFailed(f"Invalid response from API: {error}") from error
            self._bootstrapped_from_cloud = False
            return device

        try:
            shadow = await self.hub.async_get_shadow(self._client_id)
        except ModernFormsAuthError as error:
            self.hub.handle_auth_error(error)
            if not self.hub.has_any_local_coordinators:
                raise ConfigEntryAuthFailed(
                    f"Modern Forms cloud authentication failed: {error}"
                ) from error
            raise UpdateFailed(f"Cloud authentication failed: {error}") from error
        except ModernFormsCloudError as error:
            raise UpdateFailed(f"Cloud shadow fetch failed: {error}") from error
        self.mark_cloud_bootstrap(shadow)
        return shadow_to_device(
            shadow,
            client_id=self._client_id,
            device_name=self._device_name,
            mac_address=self._mac_address,
        )
