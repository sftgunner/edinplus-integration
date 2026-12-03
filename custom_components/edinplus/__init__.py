"""The eDIN+ (by Mode Lighting) HomeAssistant integration"""
from __future__ import annotations

import asyncio
import logging

import aiohttp

# Import constants
from .const import *

LOGGER = logging.getLogger(__name__)

from homeassistant.const import CONF_DEVICE_ID, CONF_PASSWORD, CONF_TYPE, CONF_USERNAME
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr

from .edinplus import EdinPlusConfig, edinplus_NPU_instance, NPUAccessError, NPUAuthenticationError

# List of platforms to support. There should be a matching .py file for each,
# eg <light.py> and <sensor.py>
PLATFORMS: list[str] = ["sensor","light","switch","button","binary_sensor","scene","select"]


def npu_device_id(hass, npu) -> str:
    """Return the registry ID of the NPU device."""
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, npu._id)})
    if device is None:
        raise RuntimeError(f"NPU device is not registered: {npu._id}")
    return device.id


async def async_setup_entry(hass, entry) -> bool:
    """Set up NPU from config entry."""
    # Build a config and hub instance that is HA-agnostic.
    tcp_port = entry.data.get("tcp_port", DEFAULT_TCP_PORT)  # Default to 26 if not specified
    config = EdinPlusConfig(
        hostname=entry.data["host"],
        username=entry.data.get(CONF_USERNAME, ""),
        password=entry.data.get(CONF_PASSWORD, ""),
        tcp_port=tcp_port,
        tcp_preflight_hold=entry.data.get("tcp_preflight_hold", DEFAULT_TCP_PREFLIGHT_HOLD),
        use_chan_to_scn_proxy=entry.data.get("use_chan_to_scn_proxy", True),
        keep_alive_interval=entry.data.get("keep_alive_interval", DEFAULT_KEEP_ALIVE_INTERVAL),
        keep_alive_timeout=entry.data.get("keep_alive_timeout", DEFAULT_KEEP_ALIVE_TIMEOUT),
        systeminfo_interval=entry.data.get("systeminfo_interval", DEFAULT_SYSTEMINFO_INTERVAL),
        reconnect_delay=entry.data.get("reconnect_delay", DEFAULT_MIN_RECONNECT_DELAY),
        max_reconnect_delay=entry.data.get("max_reconnect_delay", DEFAULT_MAX_RECONNECT_DELAY),
        auto_suggest_areas=entry.data.get("auto_suggest_areas", True),
    )
    edinplus_npu = edinplus_NPU_instance(config)
    edinplus_npu.auth_failure_callback = lambda: entry.async_start_reauth(hass)
    
    LOGGER.info(f"[{entry.data['host']}] Setting up eDIN+ NPU")
    
    # Test connectivity before attempting setup
    LOGGER.debug(f"[{entry.data['host']}] Testing NPU connectivity (HTTP and TCP)")
    try:
        if not await edinplus_npu.async_test_connection():
            raise ConfigEntryNotReady("Cannot connect to the NPU via HTTP and TCP")
        await edinplus_npu.start()
        await edinplus_npu.async_edinplus_check_systeminfo()
        dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, edinplus_npu._id)},
            name=f"NPU {edinplus_npu._hostname}",
            sw_version=edinplus_npu.tcp_version,
            manufacturer=edinplus_npu.manufacturer,
            model=edinplus_npu.model,
            serial_number=edinplus_npu.serial_num,
            configuration_url=f"http://{edinplus_npu._hostname}",
        )
    except (NPUAuthenticationError, NPUAccessError) as exc:
        await edinplus_npu.stop()
        raise ConfigEntryAuthFailed("NPU credentials or administrator access required") from exc
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
        await edinplus_npu.stop()
        raise ConfigEntryNotReady("Cannot retrieve NPU discovery data") from exc
    except asyncio.CancelledError:
        await edinplus_npu.stop()
        raise
    except Exception:
        await edinplus_npu.stop()
        raise
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = edinplus_npu
    LOGGER.info(
        f"[{entry.data['host']}] Discovery completed: {len(edinplus_npu.lights)} lights, "
        f"{len(edinplus_npu.switches)} switches, {len(edinplus_npu.buttons)} buttons, "
        f"{len(edinplus_npu.binary_sensors)} binary sensors, {len(edinplus_npu.scenes)} scenes"
    )
    LOGGER.debug(f"[{entry.data['host']}] TCP monitoring started")

    # Register callback to bridge NPU button events to Home Assistant event bus
    async def _handle_button_event(payload: dict) -> None:
        """Handle button/input events from the NPU and fire them on the HA event bus."""
        device_uuid = payload.get("device_uuid")
        event_type = payload.get("type")
        
        if not device_uuid or not event_type:
            LOGGER.warning(
                f"[{entry.data['host']}] Received incomplete button event: {payload}"
            )
            return
        
        # Look up the device in the device registry by identifiers
        device_registry = dr.async_get(hass)
        device_entry = device_registry.async_get_device(
            identifiers={(DOMAIN, device_uuid)}
        )
        
        if not device_entry:
            LOGGER.debug(
                f"[{entry.data['host']}] Button event for unknown device: {device_uuid}"
            )
            return
        
        # Fire the event on Home Assistant's event bus
        event_data = {
            CONF_DEVICE_ID: device_entry.id,
            CONF_TYPE: event_type,
        }
        hass.bus.fire(EDINPLUS_EVENT, event_data)
        LOGGER.debug(
            f"[{entry.data['host']}] Fired {EDINPLUS_EVENT} event: {event_data}"
        )
    
    # Register the callback with the NPU instance
    edinplus_npu.register_button_event_callback(_handle_button_event)
    LOGGER.debug(f"[{entry.data['host']}] Button event callback registered")

    # This creates each HA object for each platform your device requires (e.g. light, switch)
    # It's done by calling the `async_setup_entry` function in each platform module.
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    LOGGER.info(f"[{entry.data['host']}] eDIN+ integration setup completed successfully")
    return True


async def async_unload_entry(hass, entry) -> bool:
    """Unload a config entry."""
    # Stop background TCP monitoring and close the connection for this hub.
    npu = hass.data[DOMAIN].get(entry.entry_id)
    if npu is not None:
        try:
            LOGGER.debug(f"[{entry.data['host']}] Stopping NPU instance")
            await npu.stop()
        except Exception:  # best-effort shutdown
            LOGGER.debug(f"[{entry.data['host']}] Error while stopping NPU instance")

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        LOGGER.info(f"[{entry.data['host']}] eDIN+ NPU unloaded successfully")

    return unload_ok