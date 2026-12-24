"""One-time Hub + Multi-Device config flow for Modern Forms Push."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging
import re
from typing import Any, override

from aiomodernforms import ModernFormsConnectionError, ModernFormsDevice
from aiomodernforms_cloud import (
    CloudConfig,
    ModernFormsAuthError,
    ModernFormsCloudAuth,
    ModernFormsCloudClient,
    ModernFormsConnectionError as CloudConnectionError,
)
import probatio
from zeroconf import IPVersion, ServiceStateChange
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo

from homeassistant.components.zeroconf import async_get_async_instance
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_EMAIL, CONF_HOST, CONF_MAC, CONF_PASSWORD
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .const import (
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_COGNITO_USERNAME,
    CONF_DEVICE_NAME,
    CONF_DEVICES,
    CONF_ENABLE_LOCAL_RECONCILE,
    CONF_LOCAL_POLL_INTERVAL,
    CONF_MQTT_HEARTBEAT_INTERVAL,
    CONF_REFRESH_TOKEN,
    CONF_SYNC_CLOUD_DEVICES,
    DEFAULT_ENABLE_LOCAL_RECONCILE,
    DEFAULT_LOCAL_POLL_INTERVAL,
    DEFAULT_MQTT_HEARTBEAT_INTERVAL,
    DEFAULT_ZEROCONF_SCAN_SECONDS,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)
_EASYLINK_SERVICE_TYPE = "_easylink._tcp.local."
_MAC_SUFFIX_RE = re.compile(r"([0-9A-Fa-f]{6,12})$")

ACCOUNT_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_EMAIL): str,
        probatio.Required(CONF_PASSWORD): str,
    }
)
REAUTH_SCHEMA = probatio.Schema({probatio.Required(CONF_PASSWORD): str})


def _extract_mac_suffix(service_name: str) -> str | None:
    short = service_name.removesuffix(f".{_EASYLINK_SERVICE_TYPE}").removesuffix(".")
    if "MF_" in short:
        return short.split("MF_", 1)[1].upper()
    match = _MAC_SUFFIX_RE.search(short.replace(":", "").replace("-", ""))
    if match:
        return match.group(1).upper()
    return None


async def _async_discover_lan_ips(
    hass: HomeAssistant,
    timeout: float = DEFAULT_ZEROCONF_SCAN_SECONDS,
) -> dict[str, str]:
    """Scan ``_easylink._tcp.local.`` via HA's Zeroconf and return ``{MAC_SUFFIX: IP}``."""
    found: dict[str, str] = {}
    service_names: set[str] = set()
    try:
        aiozc = await async_get_async_instance(hass)

        def _on_state_change(
            zeroconf: object,
            service_type: str,
            name: str,
            state_change: ServiceStateChange,
        ) -> None:
            del zeroconf, service_type
            if state_change in (ServiceStateChange.Added, ServiceStateChange.Updated):
                service_names.add(name)

        browser = AsyncServiceBrowser(
            aiozc.zeroconf,
            _EASYLINK_SERVICE_TYPE,
            handlers=[_on_state_change],
        )
        try:
            await asyncio.sleep(timeout)
            for name in sorted(service_names):
                info = AsyncServiceInfo(_EASYLINK_SERVICE_TYPE, name)
                loaded = await info.async_request(aiozc.zeroconf, 1500)
                if not loaded:
                    continue
                ipv4 = [
                    addr
                    for addr in info.parsed_addresses(version=IPVersion.V4Only)
                    if not addr.startswith("127.")
                ]
                if not ipv4:
                    continue
                mac_suffix = _extract_mac_suffix(name)
                if mac_suffix:
                    found[mac_suffix] = ipv4[0]
        finally:
            await browser.async_cancel()
    except Exception as err:
        _LOGGER.debug("Zeroconf scan skipped/failed during setup: %s", err)
    return found


def _match_ip_for_client_id(client_id: str, lan_ips: dict[str, str]) -> str:
    suffix = client_id.replace("MF_", "").replace(":", "").replace("-", "").upper()
    if suffix in lan_ips:
        return lan_ips[suffix]
    for mac_hint, ip in lan_ips.items():
        if suffix.endswith(mac_hint) or mac_hint.endswith(suffix):
            return ip
    return ""


def _device_field_key(client_id: str, name: str) -> str:
    """Return a human-friendly form field label containing both name and ID."""
    if name and name != client_id:
        return f"{name} ({client_id})"
    return client_id


class ModernFormsPushFlowHandler(ConfigFlow, domain=DOMAIN):
    """One-time Hub setup discovering all fans on a Modern Forms account."""

    VERSION = 1

    def __init__(self) -> None:
        self._email: str = ""
        self._refresh_token: str = ""
        self._cognito_username: str = ""
        self._discovered_devices: dict[str, dict[str, str]] = {}
        self._reauth_entry: ConfigEntry | None = None

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow for editing local IPs and polling intervals."""
        return ModernFormsPushOptionsFlow(config_entry)

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: Sign in once to discover all fans and set up shared MQTT push."""
        errors: dict[str, str] = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            password = user_input[CONF_PASSWORD]

            await self.async_set_unique_id(email.lower())
            self._abort_if_unique_id_configured()

            session = async_get_clientsession(self.hass)
            config = CloudConfig()
            auth = ModernFormsCloudAuth(config, session=session)
            client = ModernFormsCloudClient(auth, session=session)
            try:
                tokens = await auth.authenticate(email, password)
                creds = await auth.get_aws_credentials(tokens.id_token)
                cloud_devices = await client.list_devices(email, creds)
            except ModernFormsAuthError:
                errors["base"] = "invalid_auth"
            except CloudConnectionError:
                errors["base"] = "cannot_connect"
            else:
                lan_ips = await _async_discover_lan_ips(self.hass)
                devices: dict[str, dict[str, str]] = {}
                for dev in cloud_devices:
                    devices[dev.client_id] = {
                        CONF_CLIENT_ID: dev.client_id,
                        CONF_DEVICE_NAME: dev.device_name or dev.client_id,
                        CONF_HOST: _match_ip_for_client_id(dev.client_id, lan_ips),
                        CONF_MAC: "",
                    }
                self._email = email
                self._refresh_token = tokens.refresh_token
                self._cognito_username = tokens.cognito_username
                self._discovered_devices = devices

                if not devices:
                    return self.async_create_entry(
                        title=f"Modern Forms ({email})",
                        data={
                            CONF_EMAIL: email,
                            CONF_REFRESH_TOKEN: tokens.refresh_token,
                            CONF_COGNITO_USERNAME: tokens.cognito_username,
                            CONF_DEVICES: {},
                        },
                    )
                return await self.async_step_devices()

        return self.async_show_form(
            step_id="user",
            data_schema=ACCOUNT_SCHEMA,
            errors=errors,
        )

    async def async_step_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2: Review discovered fans and optionally confirm/enter local LAN IPs."""
        errors: dict[str, str] = {}

        if user_input is not None:
            session = async_get_clientsession(self.hass)
            final_devices: dict[str, dict[str, str]] = {}
            for client_id, info in self._discovered_devices.items():
                name = info.get(CONF_DEVICE_NAME, client_id)
                field_key = _device_field_key(client_id, name)
                host = str(user_input.get(field_key) or "").strip()
                mac = info.get(CONF_MAC, "")
                if host:
                    device = ModernFormsDevice(host, session=session)
                    try:
                        device = await device.update()
                    except ModernFormsConnectionError:
                        errors[field_key] = "cannot_connect"
                        continue
                    mac = device.info.mac_address or mac
                    name = device.info.device_name or name
                final_devices[client_id] = {
                    CONF_CLIENT_ID: client_id,
                    CONF_DEVICE_NAME: name,
                    CONF_HOST: host,
                    CONF_MAC: mac,
                }

            if not errors:
                # Password is never stored; only refresh_token is persisted.
                return self.async_create_entry(
                    title=f"Modern Forms ({self._email})",
                    data={
                        CONF_EMAIL: self._email,
                        CONF_REFRESH_TOKEN: self._refresh_token,
                        CONF_COGNITO_USERNAME: self._cognito_username,
                        CONF_DEVICES: final_devices,
                    },
                )

        schema_dict: dict[Any, Any] = {}
        device_lines: list[str] = []
        for client_id, info in self._discovered_devices.items():
            name = info.get(CONF_DEVICE_NAME, client_id)
            field_key = _device_field_key(client_id, name)
            default_ip = (
                str(user_input.get(field_key) or "")
                if user_input is not None
                else info.get(CONF_HOST, "")
            )
            schema_dict[probatio.Optional(field_key, default=default_ip)] = str
            status = f"auto-matched {default_ip}" if default_ip else "no local IP yet (cloud fallback)"
            device_lines.append(f"- {name} (`{client_id}`): {status}")

        return self.async_show_form(
            step_id="devices",
            data_schema=probatio.Schema(schema_dict),
            errors=errors,
            description_placeholders={
                "count": str(len(self._discovered_devices)),
                "devices_list": "\n".join(device_lines),
            },
        )

    @override
    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """Auto-update a matching fan's local IP on an existing Hub entry."""
        host = discovery_info.host
        mac = discovery_info.properties.get(CONF_MAC) or ""
        mac_clean = mac.replace(":", "").replace("-", "").upper()
        name_suffix = _extract_mac_suffix(discovery_info.name) or ""

        for entry in self._async_current_entries():
            devices = dict(entry.data.get(CONF_DEVICES) or {})
            for client_id, info in devices.items():
                cid_suffix = client_id.replace("MF_", "").upper()
                info_mac = (info.get(CONF_MAC) or "").replace(":", "").replace("-", "").upper()
                matched = (
                    (mac_clean and (mac_clean == cid_suffix or mac_clean == info_mac))
                    or (name_suffix and cid_suffix.endswith(name_suffix))
                )
                if matched:
                    if info.get(CONF_HOST) != host or (mac and not info.get(CONF_MAC)):
                        updated_info = dict(info)
                        updated_info[CONF_HOST] = host
                        if mac:
                            updated_info[CONF_MAC] = mac
                        devices[client_id] = updated_info
                        new_data = dict(entry.data)
                        new_data[CONF_DEVICES] = devices
                        self.hass.config_entries.async_update_entry(entry, data=new_data)
                        self.hass.async_create_task(
                            self.hass.config_entries.async_reload(entry.entry_id)
                        )
                    return self.async_abort(reason="already_configured")

        return self.async_abort(reason="no_hub_configured")

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle reauthentication when the Cognito refresh token expires."""
        del entry_data
        self._reauth_entry = self._get_reauth_entry()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Prompt for password to obtain a fresh Cognito refresh token."""
        assert self._reauth_entry is not None
        email: str = self._reauth_entry.data[CONF_EMAIL]
        secret_override: str | None = self._reauth_entry.data.get(CONF_CLIENT_SECRET) or None
        errors: dict[str, str] = {}

        if user_input is not None:
            session = async_get_clientsession(self.hass)
            config = (
                CloudConfig(client_secret=secret_override)
                if secret_override
                else CloudConfig()
            )
            auth = ModernFormsCloudAuth(config, session=session)
            try:
                tokens = await auth.authenticate(email, user_input[CONF_PASSWORD])
            except ModernFormsAuthError:
                errors["base"] = "invalid_auth"
            except CloudConnectionError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    self._reauth_entry,
                    data_updates={
                        CONF_REFRESH_TOKEN: tokens.refresh_token,
                        CONF_COGNITO_USERNAME: tokens.cognito_username,
                    },
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            description_placeholders={"email": email},
            errors=errors,
        )


class ModernFormsPushOptionsFlow(OptionsFlow):
    """Edit fan local IPs, sync newly added cloud devices, and tune polling intervals."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._config_entry = config_entry

    @override
    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show hub options form."""
        devices: dict[str, dict[str, str]] = {
            cid: dict(info)
            for cid, info in (self._config_entry.data.get(CONF_DEVICES) or {}).items()
        }
        errors: dict[str, str] = {}

        if user_input is not None:
            session = async_get_clientsession(self.hass)
            for client_id, info in devices.items():
                field_key = _device_field_key(
                    client_id, info.get(CONF_DEVICE_NAME, client_id)
                )
                host = str(user_input.get(field_key) or "").strip()
                if host:
                    device = ModernFormsDevice(host, session=session)
                    try:
                        device = await device.update()
                    except ModernFormsConnectionError:
                        errors[field_key] = "cannot_connect"
                        continue
                    info[CONF_MAC] = device.info.mac_address or info.get(CONF_MAC, "")
                    info[CONF_DEVICE_NAME] = device.info.device_name or info.get(
                        CONF_DEVICE_NAME, client_id
                    )
                info[CONF_HOST] = host

            if not errors and user_input.get(CONF_SYNC_CLOUD_DEVICES):
                try:
                    secret_override = self._config_entry.data.get(CONF_CLIENT_SECRET) or None
                    config = (
                        CloudConfig(client_secret=secret_override)
                        if secret_override
                        else CloudConfig()
                    )
                    auth = ModernFormsCloudAuth(config, session=session)
                    client = ModernFormsCloudClient(auth, session=session)
                    tokens = await auth.refresh(
                        self._config_entry.data[CONF_REFRESH_TOKEN],
                        username=self._config_entry.data[CONF_COGNITO_USERNAME],
                    )
                    creds = await auth.get_aws_credentials(tokens.id_token)
                    cloud_devices = await client.list_devices(
                        self._config_entry.data[CONF_EMAIL], creds
                    )
                    lan_ips = await _async_discover_lan_ips(self.hass)
                    for dev in cloud_devices:
                        if dev.client_id not in devices:
                            devices[dev.client_id] = {
                                CONF_CLIENT_ID: dev.client_id,
                                CONF_DEVICE_NAME: dev.device_name or dev.client_id,
                                CONF_HOST: _match_ip_for_client_id(
                                    dev.client_id, lan_ips
                                ),
                                CONF_MAC: "",
                            }
                except (ModernFormsAuthError, CloudConnectionError):
                    errors["base"] = "cannot_connect"

            if not errors:
                new_data = dict(self._config_entry.data)
                new_data[CONF_DEVICES] = devices
                self.hass.config_entries.async_update_entry(
                    self._config_entry, data=new_data
                )
                return self.async_create_entry(
                    title="",
                    data={
                        CONF_LOCAL_POLL_INTERVAL: user_input[CONF_LOCAL_POLL_INTERVAL],
                        CONF_MQTT_HEARTBEAT_INTERVAL: user_input[
                            CONF_MQTT_HEARTBEAT_INTERVAL
                        ],
                        CONF_ENABLE_LOCAL_RECONCILE: user_input[
                            CONF_ENABLE_LOCAL_RECONCILE
                        ],
                    },
                )

        options = self._config_entry.options
        schema_dict: dict[Any, Any] = {
            probatio.Optional(
                CONF_LOCAL_POLL_INTERVAL,
                default=options.get(
                    CONF_LOCAL_POLL_INTERVAL, DEFAULT_LOCAL_POLL_INTERVAL
                ),
            ): probatio.All(probatio.Coerce(int), probatio.Range(min=2, max=60)),
            probatio.Optional(
                CONF_MQTT_HEARTBEAT_INTERVAL,
                default=options.get(
                    CONF_MQTT_HEARTBEAT_INTERVAL, DEFAULT_MQTT_HEARTBEAT_INTERVAL
                ),
            ): probatio.All(probatio.Coerce(int), probatio.Range(min=15, max=300)),
            probatio.Optional(
                CONF_ENABLE_LOCAL_RECONCILE,
                default=options.get(
                    CONF_ENABLE_LOCAL_RECONCILE, DEFAULT_ENABLE_LOCAL_RECONCILE
                ),
            ): bool,
            probatio.Optional(CONF_SYNC_CLOUD_DEVICES, default=False): bool,
        }
        for client_id, info in devices.items():
            field_key = _device_field_key(
                client_id, info.get(CONF_DEVICE_NAME, client_id)
            )
            default_ip = (
                str(user_input.get(field_key) or "")
                if user_input is not None
                else info.get(CONF_HOST, "")
            )
            schema_dict[probatio.Optional(field_key, default=default_ip)] = str

        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(schema_dict),
            errors=errors,
        )
