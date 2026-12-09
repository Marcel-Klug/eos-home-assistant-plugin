"""Keep the entity and device IDs of a config entry in step with its backend stage."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import AVAILABLE_STAGES, DOMAIN, STAGE_PROD, device_key

_LOGGER = logging.getLogger(__name__)

_UNIQUE_ID_PREFIX = f"{DOMAIN}_"


def _move_key(key: str, old_stage: str, new_stage: str) -> str | None:
    """Return the key moved to new_stage, or None if the key does not belong to old_stage.

    A key is the part device_key builds: the bare ID on prod, ``<stage>:<id>`` on alpha/dev.
    """
    stage, bare = STAGE_PROD, key
    for candidate in AVAILABLE_STAGES:
        if candidate != STAGE_PROD and key.startswith(f"{candidate}:"):
            stage, bare = candidate, key.removeprefix(f"{candidate}:")
            break
    return device_key(new_stage, bare) if stage == old_stage else None


def _shared_with_other_entries(device: dr.DeviceEntry) -> bool:
    """Return True if the device also belongs to other config entries."""
    if hasattr(device, "config_entry_id"):
        # Home Assistant 2026.12 and later split shared devices: each belongs to one config entry.
        return False
    return len(device.config_entries) > 1


@callback
def async_move_registry_ids(hass: HomeAssistant, entry: ConfigEntry, old_stage: str, new_stage: str) -> None:
    """Rename the entry's entity unique IDs and device identifiers from old_stage to new_stage.

    Entity IDs, history and automations survive the move. A device that another config entry also
    uses (Home Assistant before 2026.12) stays with that entry: this entry's entities are taken off
    it and get linked to a device of the new stage on the next setup. An ID that is already taken is
    skipped with a warning, so one stale registry entry cannot block the whole config entry.
    """
    if old_stage == new_stage:
        return
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
    shared_device_ids = {device.id for device in devices if _shared_with_other_entries(device)}

    for entity in er.async_entries_for_config_entry(entity_registry, entry.entry_id):
        if entity.device_id in shared_device_ids:
            # Detach first: removing this entry from the shared device below would delete
            # every entity of this entry still linked to it.
            entity_registry.async_update_entity(entity.entity_id, device_id=None)
        if not entity.unique_id.startswith(_UNIQUE_ID_PREFIX):
            continue
        new_key = _move_key(entity.unique_id.removeprefix(_UNIQUE_ID_PREFIX), old_stage, new_stage)
        if new_key is None:
            continue
        try:
            entity_registry.async_update_entity(entity.entity_id, new_unique_id=_UNIQUE_ID_PREFIX + new_key)
        except ValueError as err:
            _LOGGER.warning("Could not move %s to the %s stage: %s", entity.entity_id, new_stage, err)

    for device in devices:
        if device.id in shared_device_ids:
            device_registry.async_update_device(device.id, remove_config_entry_id=entry.entry_id)
            continue
        identifiers = set()
        for domain, key in device.identifiers:
            new_key = _move_key(key, old_stage, new_stage) if domain == DOMAIN else None
            identifiers.add((domain, key if new_key is None else new_key))
        if identifiers == device.identifiers:
            continue
        try:
            device_registry.async_update_device(device.id, new_identifiers=identifiers)
        except dr.DeviceIdentifierCollisionError as err:
            _LOGGER.warning("Could not move device %s to the %s stage: %s", device.name, new_stage, err)

    _LOGGER.info(
        "Moved entity and device IDs of %s from stage %s to %s (%d shared device(s) left to other entries)",
        entry.title,
        old_stage,
        new_stage,
        len(shared_device_ids),
    )
