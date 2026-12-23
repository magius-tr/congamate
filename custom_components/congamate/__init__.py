"""CongaMate integration: config entries with offline identity recovery."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv

from .app.conga import Conga
from .const import CONF_ANIMATE, CONF_EMAIL, CONF_PASSWORD, DOMAIN

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.VACUUM, Platform.CAMERA]
CONFIG_SCHEMA = vol.Schema({
    DOMAIN: vol.Schema({
        vol.Optional(CONF_EMAIL): cv.string,
        vol.Optional(CONF_PASSWORD): cv.string,
        vol.Optional(CONF_ANIMATE, default=False): cv.boolean,
    })
}, extra=vol.ALLOW_EXTRA)


def _normalize_identity(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    serial = str(value.get('serial') or '').strip()
    if not serial or serial.lower() in {'0', 'none', 'null', 'unknown'}:
        return None
    alias = str(value.get('alias') or '').strip()
    return {
        'serial': serial, 'alias': alias,
        'name': alias or f'Conga {serial[-4:]}',
        'model': value.get('model'),
        'firmware': value.get('firmware'),
        'revision': value.get('revision'),
    }


def _recover_identity(storage: Path) -> dict[str, Any] | None:
    """Read only trusted serial-keyed map metadata, never credentials."""
    candidates = []
    if not storage.is_dir():
        return None
    for metadata in storage.glob('*/last_map.json'):
        try:
            if metadata.stat().st_size > 65536:
                continue
            raw = json.loads(metadata.read_text(encoding='utf-8'))
            identity = _normalize_identity(raw)
            if identity is None:
                continue
            expected = hashlib.sha256(identity['serial'].encode('utf-8')).hexdigest()[:24]
            if metadata.parent.name != expected:
                continue
            candidates.append((metadata.stat().st_mtime, identity))
        except (OSError, ValueError, TypeError):
            continue
    # Do not guess between multiple robots from one account.
    if len(candidates) != 1:
        if candidates:
            _LOGGER.warning('Several CongaMate identities stored; awaiting live identity')
        return None
    return candidates[0][1]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Import YAML once; only config entries may start the client."""
    hass.data.setdefault(DOMAIN, {})
    if DOMAIN in config:
        # The flow's unique_id prevents duplicate entries on restart.
        hass.async_create_task(hass.config_entries.flow.async_init(
            DOMAIN, context={'source': 'import'}, data=dict(config[DOMAIN])
        ))
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    domain_data = hass.data.setdefault(DOMAIN, {})
    if entry.entry_id in domain_data:
        return True
    data = dict(entry.data)
    email = data.get(CONF_EMAIL) or os.environ.get('CONGA_EMAIL')
    password = data.get(CONF_PASSWORD) or os.environ.get('CONGA_PASSWORD')
    if not email or not password:
        _LOGGER.error('CongaMate credentials unavailable')
        return False
    instance = Conga(email, password, bool(data.get(CONF_ANIMATE, False)))
    runtime = {'instance': instance, 'identities': {}, 'forwarded': False,
               'forwarding': False, 'lock': asyncio.Lock(), 'unloading': False}
    domain_data[entry.entry_id] = runtime

    async def forward(identity: dict) -> None:
        if runtime['unloading']:
            return
        async with runtime['lock']:
            runtime['identities'][identity['serial']] = identity
            if runtime['forwarded'] or runtime['forwarding']:
                return
            runtime['forwarding'] = True
        try:
            await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
            runtime['forwarded'] = True
        except Exception:
            _LOGGER.exception('Unable to forward CongaMate platforms')
        finally:
            runtime['forwarding'] = False

    def callback(identity: dict) -> None:
        normalized = _normalize_identity(identity)
        if normalized is None or runtime['unloading'] or hass.is_stopping:
            return
        try:
            hass.loop.call_soon_threadsafe(
                lambda: hass.async_create_task(forward(normalized))
            )
        except RuntimeError:
            pass

    runtime['callback'] = callback
    instance.client.on('identity_ready', callback)
    offline = await hass.async_add_executor_job(
        _recover_identity, Path(hass.config.path('.storage', 'congamate'))
    )
    if offline is not None:
        await forward(offline)
    await hass.async_add_executor_job(instance.start)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    runtime = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if runtime is None:
        return True
    runtime['unloading'] = True
    if runtime['forwarded']:
        if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
            runtime['unloading'] = False
            return False
    await hass.async_add_executor_job(runtime['instance'].stop)
    hass.data[DOMAIN].pop(entry.entry_id, None)
    return True
