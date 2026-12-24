"""Shared Modern Forms Hub managing one cloud push connection and all fan coordinators."""

from __future__ import annotations

from collections.abc import Callable
import logging
from typing import Any

from aiomodernforms_cloud import (
    AwsCredentials,
    CloudConfig,
    ModernFormsAuthError,
    ModernFormsCloudAuth,
    ModernFormsCloudClient,
    ModernFormsCloudPushClient,
    ShadowDocument,
    ShadowState,
)

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_HOST, CONF_MAC
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import ssl as ssl_util

from .const import (
    CONF_CLIENT_SECRET,
    CONF_COGNITO_USERNAME,
    CONF_DEVICE_NAME,
    CONF_DEVICES,
    CONF_REFRESH_TOKEN,
)
from .coordinator import ModernFormsDataUpdateCoordinator
from .shadow_merge import shadow_to_device

_LOGGER = logging.getLogger(__name__)

StatusListener = Callable[[], None]


class ModernFormsHub:
    """One-time account hub owning all fan coordinators and shared MQTT push."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.email: str = entry.data[CONF_EMAIL]
        self._refresh_token: str = entry.data[CONF_REFRESH_TOKEN]
        self._cognito_username: str = entry.data[CONF_COGNITO_USERNAME]

        secret_override = entry.data.get(CONF_CLIENT_SECRET) or None
        config = (
            CloudConfig(client_secret=secret_override)
            if secret_override
            else CloudConfig()
        )
        session = async_get_clientsession(hass)
        self._auth = ModernFormsCloudAuth(config, session=session)
        self._cloud_client = ModernFormsCloudClient(self._auth, session=session)
        self._push = ModernFormsCloudPushClient(
            self._auth,
            refresh_token=self._refresh_token,
            cognito_username=self._cognito_username,
            ssl_context=ssl_util.get_default_context(),
        )

        self._cached_creds: AwsCredentials | None = None
        self.coordinators: dict[str, ModernFormsDataUpdateCoordinator] = {}
        self._unsubscribers: dict[str, Callable[[], None]] = {}
        self._status_listeners: list[StatusListener] = []
        self._is_connected = False
        self._last_error: str | None = None

        self._unsub_conn = self._push.register_connection_listener(
            self._on_connection_change
        )
        self._unsub_auth = self._push.register_auth_error_listener(
            self._on_auth_error
        )

    @property
    def is_connected(self) -> bool:
        """Return True when MQTT-over-WSS is actively connected."""
        return self._is_connected

    @property
    def last_error(self) -> str | None:
        """Return the last MQTT/auth error message, if any."""
        return self._last_error

    @property
    def subscribed_devices(self) -> list[str]:
        """Return sorted list of subscribed fan ``clientId``s."""
        return sorted(self.coordinators)

    @callback
    def register_status_listener(self, listener: StatusListener) -> Callable[[], None]:
        """Register a callback notified whenever hub connectivity changes."""
        self._status_listeners.append(listener)

        def _unregister() -> None:
            try:
                self._status_listeners.remove(listener)
            except ValueError:
                pass

        return _unregister

    @callback
    def _notify_status_listeners(self) -> None:
        for listener in list(self._status_listeners):
            listener()

    async def _async_get_credentials(self) -> AwsCredentials:
        if self._cached_creds is not None and not self._cached_creds.is_expiring(
            skew_seconds=120
        ):
            return self._cached_creds
        tokens = await self._auth.refresh(
            self._refresh_token,
            username=self._cognito_username,
        )
        self._refresh_token = tokens.refresh_token
        self._cognito_username = tokens.cognito_username
        self._persist_refresh_token_if_changed()
        self._cached_creds = await self._auth.get_aws_credentials(tokens.id_token)
        return self._cached_creds

    async def async_get_shadow(self, client_id: str) -> ShadowState:
        """Fetch a device's current AWS IoT shadow via REST."""
        creds = await self._async_get_credentials()
        return await self._cloud_client.get_shadow(client_id, creds)

    async def async_update_shadow(
        self, client_id: str, desired: dict[str, Any]
    ) -> ShadowState:
        """Update a device's desired AWS IoT shadow via REST."""
        creds = await self._async_get_credentials()
        return await self._cloud_client.update_shadow(client_id, desired, creds)

    async def async_initialize_devices(self) -> None:
        """Create and prime a coordinator for every device in ``entry.data['devices']``."""
        devices_cfg: dict[str, dict[str, Any]] = dict(
            self.entry.data.get(CONF_DEVICES) or {}
        )
        for client_id, info in devices_cfg.items():
            name = str(info.get(CONF_DEVICE_NAME) or client_id)
            host = info.get(CONF_HOST) or None
            mac = info.get(CONF_MAC) or None
            coordinator = ModernFormsDataUpdateCoordinator(
                self.hass,
                self.entry,
                hub=self,
                client_id=client_id,
                device_name=name,
                host=host,
                mac_address=mac,
            )
            try:
                await coordinator.async_config_entry_first_refresh()
            except Exception as err:
                _LOGGER.warning(
                    "Initial refresh failed for %s (%s): %s; attempting cloud shadow bootstrap",
                    name,
                    client_id,
                    err,
                )
                try:
                    shadow = await self.async_get_shadow(client_id)
                    coordinator.data = shadow_to_device(
                        shadow,
                        client_id=client_id,
                        device_name=name,
                        mac_address=mac,
                    )
                except Exception as cloud_err:
                    _LOGGER.warning(
                        "Cloud shadow bootstrap also failed for %s (%s): %s; skipping until next reload",
                        name,
                        client_id,
                        cloud_err,
                    )
                    await coordinator.async_shutdown()
                    continue

            self.attach_coordinator(coordinator)

    @callback
    def attach_coordinator(self, coordinator: ModernFormsDataUpdateCoordinator) -> None:
        """Register a fan coordinator on the shared MQTT push client."""
        client_id = coordinator.client_id
        if client_id in self._unsubscribers:
            self._unsubscribers.pop(client_id)()

        def _handle_doc(doc: ShadowDocument) -> None:
            self.hass.async_create_task(coordinator.async_handle_cloud_push(doc))

        self.coordinators[client_id] = coordinator
        self._unsubscribers[client_id] = self._push.register_device(
            client_id, _handle_doc
        )
        coordinator.set_cloud_push_active(self._is_connected)
        self._notify_status_listeners()

    @callback
    def detach_coordinator(self, coordinator: ModernFormsDataUpdateCoordinator) -> None:
        """Unsubscribe a fan coordinator and revert it to fallback polling."""
        client_id = coordinator.client_id
        if client_id in self._unsubscribers:
            self._unsubscribers.pop(client_id)()
        self.coordinators.pop(client_id, None)
        coordinator.set_cloud_push_active(False)
        self._notify_status_listeners()

    @callback
    def _on_connection_change(self, connected: bool, error: str | None) -> None:
        self._is_connected = connected
        self._last_error = error
        self._refresh_token = self._push.refresh_token or self._refresh_token
        self._persist_refresh_token_if_changed()
        for coordinator in list(self.coordinators.values()):
            coordinator.set_cloud_push_active(connected)
        self._notify_status_listeners()

    @callback
    def _on_auth_error(self, error: ModernFormsAuthError) -> None:
        _LOGGER.warning(
            "Modern Forms cloud authentication failed (%s); starting reauth while keeping local control active",
            error,
        )
        self._is_connected = False
        self._last_error = str(error)
        for coordinator in list(self.coordinators.values()):
            coordinator.set_cloud_push_active(False)
        self._notify_status_listeners()
        self.entry.async_start_reauth(self.hass)

    @callback
    def _persist_refresh_token_if_changed(self) -> None:
        if (
            self._refresh_token
            and self._refresh_token != self.entry.data.get(CONF_REFRESH_TOKEN)
        ):
            new_data = dict(self.entry.data)
            new_data[CONF_REFRESH_TOKEN] = self._refresh_token
            new_data[CONF_COGNITO_USERNAME] = self._cognito_username
            self.hass.config_entries.async_update_entry(self.entry, data=new_data)

    async def async_start(self) -> None:
        """Start the shared MQTT push supervisor task."""
        await self._push.start()

    async def async_stop(self) -> None:
        """Stop MQTT push and shut down all fan coordinators cleanly."""
        self._unsub_conn()
        self._unsub_auth()
        await self._push.stop()
        self._refresh_token = self._push.refresh_token or self._refresh_token
        self._persist_refresh_token_if_changed()
        self._is_connected = False
        for unsub in list(self._unsubscribers.values()):
            unsub()
        self._unsubscribers.clear()
        for coordinator in list(self.coordinators.values()):
            coordinator.set_cloud_push_active(False)
            await coordinator.async_shutdown()
        self.coordinators.clear()
        self._notify_status_listeners()


# Backwards-compatible alias for any callers importing the previous name.
ModernFormsCloudHub = ModernFormsHub
