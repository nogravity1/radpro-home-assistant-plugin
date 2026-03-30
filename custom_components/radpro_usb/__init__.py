"""Rad Pro USB integration."""

from __future__ import annotations

from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    CONF_BAUDRATE,
    CONF_ENABLE_DERIVED,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    CONF_TIMEOUT,
    DEFAULT_ENABLE_DERIVED,
    DEFAULT_POLL_COMMANDS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SENSOR_KEYS,
    DEFAULT_STATIC_COMMANDS,
    DOMAIN,
)
from .coordinator import RadProCoordinator
from .radpro_serial import RadProSerial

PLATFORMS: list[str] = ["sensor", "binary_sensor"]


def _resolve_by_id(device_path: str) -> str:
    """Resolve a tty device path to a stable /dev/serial/by-id path when possible."""
    if device_path.startswith("/dev/serial/by-id/"):
        return device_path

    by_id_dir = Path("/dev/serial/by-id")
    if not by_id_dir.exists():
        return device_path

    try:
        target = Path(device_path).resolve()
    except OSError:
        return device_path

    for candidate in sorted(by_id_dir.iterdir()):
        try:
            if candidate.resolve() == target:
                return str(candidate)
        except OSError:
            continue

    return device_path


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the Rad Pro USB integration from a config entry.

    Args:
        hass: Home Assistant instance.
        entry: Config entry to set up.

    Returns:
        True when setup succeeds.
    """
    resolved_port = await hass.async_add_executor_job(_resolve_by_id, entry.data[CONF_PORT])

    if resolved_port != entry.data[CONF_PORT]:
        hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_PORT: resolved_port},
        )

    data = {
        CONF_BAUDRATE: entry.data[CONF_BAUDRATE],
        CONF_TIMEOUT: entry.data[CONF_TIMEOUT],
        CONF_SCAN_INTERVAL: entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        CONF_ENABLE_DERIVED: entry.options.get(
            CONF_ENABLE_DERIVED, DEFAULT_ENABLE_DERIVED
        ),
        "poll_commands": DEFAULT_POLL_COMMANDS,
        "static_commands": DEFAULT_STATIC_COMMANDS,
        "sensor_keys": DEFAULT_SENSOR_KEYS,
    }

    device = RadProSerial(
        port=resolved_port,
        baudrate=entry.data[CONF_BAUDRATE],
        timeout=entry.data[CONF_TIMEOUT],
    )
    coordinator = RadProCoordinator(hass, device, data)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "coordinator": coordinator,
        "device": device,
        "sensor_keys": data["sensor_keys"],
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a Rad Pro USB config entry.

    Args:
        hass: Home Assistant instance.
        entry: Config entry to unload.

    Returns:
        True when unload succeeds.
    """
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        entry_data = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        if entry_data:
            coordinator = entry_data.get("coordinator")
            if coordinator:
                coordinator.close()
    return unload_ok


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the config entry when options change.

    Args:
        hass: Home Assistant instance.
        entry: Updated config entry.
    """
    await hass.config_entries.async_reload(entry.entry_id)
