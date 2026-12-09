"""Shared entity helpers for the EOS integration."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import EosAPIError, EosAuthenticationError
from .const import DOMAIN, device_key
from .coordinator import EosDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)


class EosBaseEntity(CoordinatorEntity[EosDataUpdateCoordinator]):
    """Base class for EOS entities."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: EosDataUpdateCoordinator,
        device_id: str,
        device_data: dict[str, Any],
        unique_suffix: str,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._device_id = device_id
        self._device_data = device_data
        self._device_key = device_key(coordinator.stage, device_id)
        self._attr_unique_id = f"{DOMAIN}_{self._device_key}_{unique_suffix}"

    def _resolve_display_name(self) -> str:
        """Return the device display name."""
        return self.coordinator.device_names.get(self._device_id, self._device_id)

    @property
    def device_info(self) -> DeviceInfo:
        """Return device information."""
        device = self.coordinator.devices.get(self._device_id, self._device_data)
        return DeviceInfo(
            identifiers={(DOMAIN, self._device_key)},
            name=self._resolve_display_name(),
            manufacturer="EOS Saunatechnik",
            model=device.get("type", "Sauna Controller"),
        )

    @contextmanager
    def _command_errors(self, command: str) -> Iterator[None]:
        """Turn a failed EOS command into an error message Home Assistant shows to the user.

        Server errors, timeouts and network failures get "try again later" (``cloud_error``).
        Requests the backend refuses get ``command_failed``, because retrying will not help.
        """
        try:
            yield
        except (EosAPIError, TimeoutError) as err:
            reason = err.reason if isinstance(err, EosAPIError) else "timeout"
            _LOGGER.warning("EOS command %s for %s failed: %s", command, self._device_id, reason)
            rejected = isinstance(err, EosAuthenticationError) or (
                isinstance(err, EosAPIError) and err.status is not None and err.status < 500
            )
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed" if rejected else "cloud_error",
                translation_placeholders={"reason": reason},
            ) from err

    def _get_state(self) -> dict[str, Any]:
        """Return the device state payload for this device."""
        return self.coordinator.get_device_shadow_state(self._device_id)

    def _get_latest(self) -> dict[str, Any]:
        """Return the latest telemetry payload for this device."""
        return self.coordinator.get_latest_measurement(self._device_id)
