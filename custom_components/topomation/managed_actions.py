"""Backend managed-action automation lifecycle for Topomation.

Uses Home Assistant's config/automation REST API (POST/GET/DELETE) so HA
handles validation, file write, and reload. No direct file I/O.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from time import monotonic
from typing import Any, Literal, cast
from urllib.parse import urlsplit

from aiohttp.client_exceptions import ClientConnectorError
from homeassistant.components.automation import (
    DATA_COMPONENT as AUTOMATION_DATA_COMPONENT,
)
from homeassistant.components.automation import (
    DOMAIN as AUTOMATION_DOMAIN,
)
from homeassistant.components.automation.config import async_validate_config_item
from homeassistant.const import CONF_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import category_registry as cr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import label_registry as lr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import get_url

from .const import (
    AMBIENT_BRIGHT_THRESHOLD_DEFAULT,
    AMBIENT_DARK_THRESHOLD_DEFAULT,
    DOMAIN,
    TOPOMATION_AUTOMATION_METADATA_PREFIX,
)

ActionTriggerType = Literal["on_occupied", "on_vacant", "on_dark", "on_bright"]
ActionAmbientCondition = Literal["any", "dark", "bright"]

_TOPOMATION_AUTOMATION_ID_PREFIX = "topomation_"
_TOPOMATION_LABEL_NAME = "Topomation"
_TOPOMATION_CATEGORY_NAME = "Topomation"
_LEGACY_TOPOMATION_RULE_LABEL_NAMES = frozenset(
    {
        "TopoMation - On Occupied",
        "TopoMation - On Vacant",
        "TopoMation - On Dark",
        "TopoMation - On Bright",
        "Topomation - On Occupied",
        "Topomation - On Vacant",
        "Topomation - On Dark",
        "Topomation - On Bright",
    }
)
_TOPOMATION_SYSTEM_USER_NAME = "Topomation"
_AUTOMATION_API_REFRESH_TOKEN_KEY = "_automation_api_refresh_token"  # noqa: S105
_ENTITY_RESOLVE_MAX_ATTEMPTS = 20
_ENTITY_RESOLVE_WAIT_SECONDS = 0.25
_VALID_TRIGGER_TYPES = frozenset({"on_occupied", "on_vacant", "on_dark", "on_bright"})
_TRIGGER_TYPE_ORDER: tuple[ActionTriggerType, ...] = (
    "on_occupied",
    "on_vacant",
    "on_dark",
    "on_bright",
)
_VALID_AMBIENT_CONDITIONS = frozenset({"any", "dark", "bright"})
_AUTOMATION_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_]+$")
_RULE_UUID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{7,63}$")
_RECENT_RULE_SNAPSHOT_TTL_SECONDS = 30.0
# Coarse generation-contract version stamped into rule metadata. Stale-rule
# detection is automatic via `gen_hash` (see _compute_generation_hash), so this
# no longer needs a bump per codegen change; it remains only as a manual override
# knob (async_rebuild_stale_rules(min_version=...)) for forcing rebuilds the hash
# cannot detect — e.g. a change in how rule inputs are reconstructed on rebuild.
_AUTOMATION_METADATA_VERSION = 11
_UNMANAGED_AUTOMATION_ERROR = (
    "Refusing to change an automation that is not managed by Topomation"
)

_LOGGER = logging.getLogger(__name__)


async def async_remove_topomation_system_user(hass: HomeAssistant) -> None:
    """Remove the Topomation automation API system user and its refresh tokens."""
    domain_data = hass.data.get(DOMAIN)
    refresh_token = None
    if isinstance(domain_data, dict):
        refresh_token = domain_data.pop(_AUTOMATION_API_REFRESH_TOKEN_KEY, None)

    removed_ids: set[str] = set()
    for user in await hass.auth.async_get_users():
        if not getattr(user, "system_generated", False):
            continue
        if getattr(user, "name", None) != _TOPOMATION_SYSTEM_USER_NAME:
            continue
        await hass.auth.async_remove_user(user)
        removed_ids.add(user.id)

    token_user = getattr(refresh_token, "user", None)
    token_user_id = getattr(token_user, "id", None)
    if (
        token_user is not None
        and getattr(token_user, "system_generated", False)
        and isinstance(token_user_id, str)
        and token_user_id not in removed_ids
    ):
        await hass.auth.async_remove_user(token_user)


@dataclass(slots=True)
class _TopomationMetadata:
    """Metadata embedded in Topomation-managed automation descriptions."""

    version: int
    location_id: str
    trigger_type: ActionTriggerType
    trigger_types: tuple[ActionTriggerType, ...]
    ambient_condition: ActionAmbientCondition
    must_be_occupied: bool | None
    require_property_activity: bool
    time_condition_enabled: bool
    start_time: str
    end_time: str
    run_on_startup: bool | None
    rule_uuid: str
    user_named: bool
    daily_gating_enabled: bool = False
    gen_hash: str = ""


@dataclass(slots=True)
class _RecentRuleSnapshot:
    """Short-lived snapshot for upsert/list consistency after API writes."""

    saved_at_monotonic: float
    metadata_version: int
    location_id: str
    name: str
    trigger_type: ActionTriggerType
    trigger_types: tuple[ActionTriggerType, ...]
    ambient_condition: ActionAmbientCondition
    must_be_occupied: bool | None
    require_property_activity: bool
    time_condition_enabled: bool
    start_time: str
    end_time: str
    run_on_startup: bool | None
    rule_uuid: str
    user_named: bool
    actions: list[dict[str, Any]]
    daily_gating_enabled: bool = False
    gen_hash: str = ""


@dataclass(slots=True)
class _CompiledManagedRule:
    """Normalized rule contract used before HA automation YAML is generated."""

    trigger_type: ActionTriggerType
    trigger_types: tuple[ActionTriggerType, ...]
    ambient_condition: ActionAmbientCondition
    must_be_occupied: bool | None
    require_property_activity: bool
    actions: list[dict[str, Any]]
    icon: str
    ha_area_id: str
    property_activity_entity_id: str | None = None


@dataclass(slots=True)
class _ComposedRuleConfig:
    """Fully built (but not yet written) managed automation config.

    Produced by :meth:`TopomationManagedActions._compose_rule_config` so the same
    generation path feeds both rule writes and the stale-rule detector. ``gen_hash``
    fingerprints the behavior-affecting output; reconcile compares it against the
    hash stored in a live rule's metadata to decide whether codegen has drifted.
    """

    automation_id: str
    location_id: str
    name: str
    config_payload: dict[str, Any]
    gen_hash: str
    trigger_type: ActionTriggerType
    trigger_types: tuple[ActionTriggerType, ...]
    ambient_condition: ActionAmbientCondition
    must_be_occupied: bool | None
    actions: list[dict[str, Any]]
    time_condition_enabled: bool
    start_time: str
    end_time: str
    run_on_startup: bool | None
    rule_uuid: str
    user_named: bool
    effective_daily_gating: bool
    compiled_rule: _CompiledManagedRule


class TopomationManagedActions:
    """Create/list/update/delete Topomation managed automations via HA's config REST API."""

    def __init__(self, hass: HomeAssistant, loc_mgr: Any = None) -> None:
        """Initialize managed automation helper."""
        self.hass = hass
        self._loc_mgr = loc_mgr
        self._token_lock = asyncio.Lock()
        self._rebuild_lock = asyncio.Lock()
        self._recent_rule_snapshots: dict[str, _RecentRuleSnapshot] = {}

    async def _ensure_automation_api_token(self) -> str:
        """Get or create a system user and return an access token for the config API."""
        async with self._token_lock:
            domain_data = self.hass.data.get(DOMAIN)
            if domain_data is None:
                self.hass.data[DOMAIN] = {}
                domain_data = self.hass.data[DOMAIN]
            refresh_token = domain_data.get(_AUTOMATION_API_REFRESH_TOKEN_KEY)
            if refresh_token is not None:
                return self.hass.auth.async_create_access_token(refresh_token)
            try:
                from homeassistant.auth.const import GROUP_ID_ADMIN
            except ImportError:
                GROUP_ID_ADMIN = "admin"  # noqa: N806
            users = await self.hass.auth.async_get_users()
            for user in users:
                if getattr(user, "name", None) == _TOPOMATION_SYSTEM_USER_NAME and getattr(
                    user, "system_generated", False
                ):
                    for token in user.refresh_tokens.values():
                        domain_data[_AUTOMATION_API_REFRESH_TOKEN_KEY] = token
                        return self.hass.auth.async_create_access_token(token)
            user = await self.hass.auth.async_create_system_user(
                _TOPOMATION_SYSTEM_USER_NAME,
                group_ids=[GROUP_ID_ADMIN],
            )
            refresh_token = await self.hass.auth.async_create_refresh_token(user)
            domain_data[_AUTOMATION_API_REFRESH_TOKEN_KEY] = refresh_token
            return self.hass.auth.async_create_access_token(refresh_token)

    async def _call_automation_config_api(
        self,
        method: str,
        automation_id: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Call HA config/automation/config REST API. Raises on error."""
        token = await self._ensure_automation_api_token()
        session = async_get_clientsession(self.hass)
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        if method == "POST" and payload is not None:
            body = json.dumps(payload).encode("utf-8")
        else:
            body = None
        last_connect_error: ClientConnectorError | None = None
        for base in self._automation_api_bases():
            url = f"{base}/api/config/automation/config/{automation_id}"
            try:
                async with session.request(
                    method, url, headers=headers, data=body, timeout=30
                ) as resp:
                    if resp.status >= 400:
                        try:
                            err = await resp.json()
                            msg = err.get("message", await resp.text())
                        except Exception:
                            msg = await resp.text()
                        raise ValueError(f"Automation API {method} {resp.status}: {msg}")
                    if resp.status == 204 or (method == "DELETE" and resp.status == 200):
                        return {}
                    return await resp.json()
            except ClientConnectorError as err:
                last_connect_error = err
                _LOGGER.debug(
                    "Automation API connection failed for base %s; trying next candidate",
                    base,
                    exc_info=True,
                )
                continue
        if last_connect_error is not None:
            raise last_connect_error
        raise ValueError("Automation API request failed before a response was received")

    def _automation_api_bases(self) -> list[str]:
        """Return candidate base URLs for the HA automation config API."""
        configured = get_url(self.hass, allow_external=False).rstrip("/")
        parsed = urlsplit(configured)
        hostname = (parsed.hostname or "").strip().lower()
        candidates: list[str] = []
        if hostname not in {"127.0.0.1", "localhost"}:
            port = parsed.port or (443 if parsed.scheme == "https" else 8123)
            scheme = parsed.scheme or "http"
            for loopback_host in ("127.0.0.1", "localhost"):
                candidates.append(f"{scheme}://{loopback_host}:{port}")
        candidates.append(configured)

        deduped: list[str] = []
        seen = set()
        for candidate in candidates:
            if candidate in seen:
                continue
            seen.add(candidate)
            deduped.append(candidate)
        return deduped

    async def async_list_rules(self, location_id: str) -> list[dict[str, Any]]:
        """List managed action rules for one location."""
        rules: list[dict[str, Any]] = []
        entity_registry = er.async_get(self.hass)
        component = self.hass.data.get(AUTOMATION_DATA_COMPONENT)
        entities = self._snapshot_automation_entities(component)
        self._prune_recent_rule_snapshots()

        pending: list[tuple[str, Mapping[str, Any], str]] = []

        for automation_entity in entities:
            entity_id = getattr(automation_entity, "entity_id", None)
            raw_config = getattr(automation_entity, "raw_config", None)
            unique_id = getattr(automation_entity, "unique_id", None)
            if not isinstance(entity_id, str) or not entity_id:
                continue
            if not isinstance(raw_config, Mapping):
                continue

            automation_id = self._resolve_automation_id(
                entity_registry, entity_id, raw_config, unique_id
            )
            recent_snapshot = self._get_recent_rule_snapshot(
                automation_id or "",
                location_id=location_id,
            )
            if recent_snapshot is not None:
                enabled = self._is_automation_enabled(entity_id)
                rules.append(
                    {
                        "id": automation_id or entity_id,
                        "entity_id": entity_id,
                        "name": recent_snapshot.name,
                        "metadata_version": recent_snapshot.metadata_version,
                        "trigger_type": recent_snapshot.trigger_type,
                        "trigger_types": list(recent_snapshot.trigger_types),
                        "actions": [dict(action) for action in recent_snapshot.actions],
                        "ambient_condition": recent_snapshot.ambient_condition,
                        "must_be_occupied": recent_snapshot.must_be_occupied,
                        "require_property_activity": recent_snapshot.require_property_activity,
                        "time_condition_enabled": recent_snapshot.time_condition_enabled,
                        "start_time": recent_snapshot.start_time,
                        "end_time": recent_snapshot.end_time,
                        "run_on_startup": recent_snapshot.run_on_startup,
                        "rule_uuid": recent_snapshot.rule_uuid,
                        "user_named": recent_snapshot.user_named,
                        "daily_gating_enabled": recent_snapshot.daily_gating_enabled,
                        "gen_hash": recent_snapshot.gen_hash,
                        "enabled": enabled,
                    }
                )
                continue

            raw_metadata = self._parse_metadata(raw_config.get("description"))
            if raw_metadata is None or raw_metadata.location_id != location_id:
                continue

            pending.append(
                (entity_id, raw_config, automation_id if isinstance(automation_id, str) else "")
            )

        async def _fetch_latest_rule_config(
            automation_id: str, raw_config: Mapping[str, Any]
        ) -> Mapping[str, Any]:
            if not automation_id:
                return raw_config
            try:
                latest_payload = await self._call_automation_config_api("GET", automation_id)
                if isinstance(latest_payload, Mapping):
                    latest_config = latest_payload.get("config")
                    if isinstance(latest_config, Mapping):
                        return latest_config
                    if "description" in latest_payload and "triggers" in latest_payload:
                        # Some HA builds may return the config object directly.
                        return latest_payload
            except Exception:
                _LOGGER.debug(
                    "Falling back to runtime raw_config for managed rule list: %s",
                    automation_id,
                    exc_info=True,
                )
            return raw_config

        effective_configs = await asyncio.gather(
            *[
                _fetch_latest_rule_config(automation_id, raw_config)
                for (_, raw_config, automation_id) in pending
            ]
        )

        for (entity_id, raw_config, automation_id), effective_config in zip(
            pending, effective_configs, strict=True
        ):
            metadata = self._parse_metadata(effective_config.get("description"))
            if metadata is None or metadata.location_id != location_id:
                metadata = self._parse_metadata(raw_config.get("description"))
                if metadata is None or metadata.location_id != location_id:
                    continue

            name = self._resolve_rule_name(entity_id, effective_config)
            actions = self._extract_actions(effective_config)
            if not actions:
                actions = self._extract_actions(raw_config)
            enabled = self._is_automation_enabled(entity_id)

            rules.append(
                {
                    "id": automation_id or entity_id,
                    "entity_id": entity_id,
                    "name": name,
                    "metadata_version": metadata.version,
                    "trigger_type": metadata.trigger_type,
                    "trigger_types": list(metadata.trigger_types),
                    "actions": actions,
                    "ambient_condition": metadata.ambient_condition,
                    "must_be_occupied": metadata.must_be_occupied,
                    "require_property_activity": metadata.require_property_activity,
                    "time_condition_enabled": metadata.time_condition_enabled,
                    "start_time": metadata.start_time,
                    "end_time": metadata.end_time,
                    "run_on_startup": metadata.run_on_startup,
                    "rule_uuid": metadata.rule_uuid
                    or self._rule_uuid_from_automation_id(automation_id or entity_id),
                    "user_named": metadata.user_named,
                    "daily_gating_enabled": metadata.daily_gating_enabled,
                    "gen_hash": metadata.gen_hash,
                    "enabled": enabled,
                }
            )

        rules.sort(key=lambda r: str(r.get("name", "")))
        return rules

    async def async_create_rule(
        self,
        *,
        location: Any,
        name: str,
        trigger_type: str,
        trigger_types: list[str] | tuple[str, ...] | None = None,
        actions: list[Mapping[str, Any]] | None = None,
        ambient_condition: str | None = None,
        must_be_occupied: bool | None = None,
        require_property_activity: bool = False,
        time_condition_enabled: bool = False,
        start_time: str | None = None,
        end_time: str | None = None,
        run_on_startup: bool | None = None,
        automation_id: str | None = None,
        rule_uuid: str | None = None,
        user_named: bool = False,
        daily_gating_enabled: bool = False,
    ) -> dict[str, Any]:
        """Create or replace one managed action automation (HA config/automation.py pattern)."""
        composed = self._compose_rule_config(
            location=location,
            name=name,
            trigger_type=trigger_type,
            trigger_types=trigger_types,
            actions=actions,
            ambient_condition=ambient_condition,
            must_be_occupied=must_be_occupied,
            require_property_activity=require_property_activity,
            time_condition_enabled=time_condition_enabled,
            start_time=start_time,
            end_time=end_time,
            run_on_startup=run_on_startup,
            automation_id=automation_id,
            rule_uuid=rule_uuid,
            user_named=user_named,
            daily_gating_enabled=daily_gating_enabled,
        )
        return await self._write_composed_rule(composed)

    def _compose_rule_config(
        self,
        *,
        location: Any,
        name: str,
        trigger_type: str,
        trigger_types: list[str] | tuple[str, ...] | None = None,
        actions: list[Mapping[str, Any]] | None = None,
        ambient_condition: str | None = None,
        must_be_occupied: bool | None = None,
        require_property_activity: bool = False,
        time_condition_enabled: bool = False,
        start_time: str | None = None,
        end_time: str | None = None,
        run_on_startup: bool | None = None,
        automation_id: str | None = None,
        rule_uuid: str | None = None,
        user_named: bool = False,
        daily_gating_enabled: bool = False,
    ) -> _ComposedRuleConfig:
        """Build a managed automation config without writing it.

        Pure (no I/O): the single generation path shared by rule writes and the
        stale-rule detector. The returned ``gen_hash`` fingerprints the generated
        triggers/conditions/actions so reconcile can tell whether current codegen
        would produce different output than what a live rule already stores.
        """
        location_id = str(getattr(location, "id", "")).strip()
        location_name = str(getattr(location, "name", "Location")).strip() or "Location"
        if not location_id:
            raise ValueError("Location id is required")

        normalized_trigger_types = self._normalize_trigger_types(
            trigger_types, fallback_trigger_type=trigger_type
        )
        normalized_start_time = self._normalize_time_hhmm(start_time, "18:00")
        normalized_end_time = self._normalize_time_hhmm(end_time, "23:59")
        normalized_actions = self._normalize_rule_actions(
            actions=actions,
            trigger_type=normalized_trigger_types[0],
        )
        if not normalized_actions:
            raise ValueError("At least one action target is required")
        compiled_rule = self._compile_managed_rule(
            location=location,
            trigger_types=normalized_trigger_types,
            actions=normalized_actions,
            ambient_condition=ambient_condition,
            must_be_occupied=must_be_occupied,
            require_property_activity=bool(require_property_activity),
        )
        normalized_trigger = compiled_rule.trigger_type
        normalized_trigger_types = compiled_rule.trigger_types
        normalized_ambient_condition = compiled_rule.ambient_condition
        must_be_occupied = compiled_rule.must_be_occupied
        normalized_actions = compiled_rule.actions
        primary_action = normalized_actions[0]
        primary_action_entity_id = str(primary_action["entity_id"])

        occupancy_entity_id: str | None = None
        requires_occupancy_entity = any(
            current_trigger in {"on_occupied", "on_vacant"}
            for current_trigger in normalized_trigger_types
        ) or isinstance(must_be_occupied, bool)
        if requires_occupancy_entity:
            occupancy_entity_id = self._find_occupancy_entity_id(location_id)
            if occupancy_entity_id is None:
                raise ValueError(
                    f'No occupancy binary sensor found for location "{location_name}" ({location_id})'
                )

        ambient_config = self._ambient_trigger_config(location)
        normalized_rule_uuid = self._normalize_rule_uuid(
            rule_uuid or self._rule_uuid_from_automation_id(automation_id or "")
        )
        automation_id = self._normalize_existing_automation_id(automation_id)
        if not automation_id:
            automation_id = self._build_stable_automation_id(
                location_id,
                normalized_trigger_types,
                primary_action_entity_id,
                name,
                normalized_rule_uuid,
            )
        if not normalized_rule_uuid:
            normalized_rule_uuid = self._rule_uuid_from_automation_id(automation_id)

        triggers = self._build_trigger_definitions(
            trigger_types=normalized_trigger_types,
            occupancy_entity_id=occupancy_entity_id,
            ambient_config=ambient_config,
            property_activity_entity_id=compiled_rule.property_activity_entity_id,
            require_property_activity=compiled_rule.require_property_activity,
        )
        if not triggers:
            raise ValueError("Unable to build automation triggers for this rule")

        effective_daily_gating = self._effective_daily_gating_enabled(
            bool(daily_gating_enabled),
            normalized_actions,
        )

        conditions = self._build_condition_definitions(
            ambient_condition=normalized_ambient_condition,
            must_be_occupied=must_be_occupied,
            occupancy_entity_id=occupancy_entity_id,
            time_condition_enabled=bool(time_condition_enabled),
            start_time=normalized_start_time,
            end_time=normalized_end_time,
            ambient_config=ambient_config,
            daily_gating_enabled=effective_daily_gating,
            automation_id=automation_id,
            property_activity_entity_id=compiled_rule.property_activity_entity_id,
            require_property_activity=compiled_rule.require_property_activity,
            trigger_types=normalized_trigger_types,
        )

        config_actions: list[dict[str, Any]] = []
        for action_target in normalized_actions:
            action_entity = str(action_target["entity_id"])
            action_service_name = str(action_target["service"])
            action_domain = (
                action_entity.split(".", 1)[0] if "." in action_entity else "homeassistant"
            )
            action_step: dict[str, Any] = {
                "action": f"{action_domain}.{action_service_name}",
                "target": {"entity_id": action_entity},
            }
            action_step_data = action_target.get("data")
            if isinstance(action_step_data, Mapping) and action_step_data:
                action_step["data"] = dict(action_step_data)
            only_if_off = (
                bool(action_target.get("only_if_off"))
                if self._action_supports_only_if_off(action_entity, action_service_name)
                else False
            )
            if only_if_off:
                config_actions.append(
                    {
                        "choose": [
                            {
                                "conditions": [
                                    {
                                        "condition": "state",
                                        "entity_id": action_entity,
                                        "state": "off",
                                    }
                                ],
                                "sequence": [action_step],
                            }
                        ]
                    }
                )
            else:
                config_actions.append(action_step)

        # Fingerprint the behavior-affecting output before the metadata line is
        # rendered (the hash is stored *inside* metadata, so it must not hash it).
        gen_hash = self._compute_generation_hash(
            triggers=triggers,
            conditions=conditions,
            actions=config_actions,
            mode="single",
        )

        metadata_payload = {
            "version": _AUTOMATION_METADATA_VERSION,
            "location_id": location_id,
            "trigger_type": normalized_trigger,
            "trigger_types": list(normalized_trigger_types),
            "ambient_condition": normalized_ambient_condition,
            **(
                {"must_be_occupied": must_be_occupied} if isinstance(must_be_occupied, bool) else {}
            ),
            **(
                {"require_property_activity": True}
                if compiled_rule.require_property_activity
                else {}
            ),
            "time_condition_enabled": bool(time_condition_enabled),
            "start_time": normalized_start_time,
            "end_time": normalized_end_time,
            **(
                {"run_on_startup": bool(run_on_startup)} if isinstance(run_on_startup, bool) else {}
            ),
            "rule_uuid": normalized_rule_uuid,
            "user_named": bool(user_named),
            "ha_area_id": compiled_rule.ha_area_id,
            "icon": compiled_rule.icon,
            **({"daily_gating_enabled": True} if effective_daily_gating else {}),
            "gen_hash": gen_hash,
        }
        description = "Managed by Topomation.\n" + self._metadata_line(metadata_payload)

        config_payload: dict[str, Any] = {
            CONF_ID: automation_id,
            "alias": name,
            "description": description,
            "triggers": triggers,
            "conditions": conditions,
            "actions": config_actions,
            "mode": "single",
        }

        return _ComposedRuleConfig(
            automation_id=automation_id,
            location_id=location_id,
            name=name,
            config_payload=config_payload,
            gen_hash=gen_hash,
            trigger_type=normalized_trigger,
            trigger_types=normalized_trigger_types,
            ambient_condition=normalized_ambient_condition,
            must_be_occupied=must_be_occupied,
            actions=normalized_actions,
            time_condition_enabled=bool(time_condition_enabled),
            start_time=normalized_start_time,
            end_time=normalized_end_time,
            run_on_startup=run_on_startup if isinstance(run_on_startup, bool) else None,
            rule_uuid=normalized_rule_uuid,
            user_named=bool(user_named),
            effective_daily_gating=effective_daily_gating,
            compiled_rule=compiled_rule,
        )

    @staticmethod
    def _compute_generation_hash(
        *,
        triggers: list[dict[str, Any]],
        conditions: list[dict[str, Any]],
        actions: list[dict[str, Any]],
        mode: str,
    ) -> str:
        """Stable fingerprint of the behavior-affecting generated config.

        Covers everything that drives runtime behavior (triggers, conditions,
        actions, mode) but deliberately excludes identity/metadata (id, alias,
        description) so the hash changes exactly when generation logic changes
        for a given set of rule inputs. This is what makes stale-rule detection
        automatic: no hand-maintained version integer to forget bumping.
        """
        canonical = json.dumps(
            {
                "triggers": triggers,
                "conditions": conditions,
                "actions": actions,
                "mode": mode,
            },
            sort_keys=True,
            default=str,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    async def _write_composed_rule(self, composed: _ComposedRuleConfig) -> dict[str, Any]:
        """Validate, POST, and register a composed managed automation config."""
        automation_id = composed.automation_id
        location_id = composed.location_id
        name = composed.name
        config_payload = composed.config_payload
        normalized_trigger = composed.trigger_type
        normalized_trigger_types = composed.trigger_types
        normalized_ambient_condition = composed.ambient_condition
        must_be_occupied = composed.must_be_occupied
        normalized_actions = composed.actions
        time_condition_enabled = composed.time_condition_enabled
        normalized_start_time = composed.start_time
        normalized_end_time = composed.end_time
        run_on_startup = composed.run_on_startup
        normalized_rule_uuid = composed.rule_uuid
        user_named = composed.user_named
        effective_daily_gating = composed.effective_daily_gating
        compiled_rule = composed.compiled_rule

        await self._reject_unmanaged_automation_target(
            automation_id,
            allow_absent=True,
        )

        _LOGGER.info(
            "[managed_actions] Creating rule via REST API automation_id=%s location=%s",
            automation_id,
            location_id,
        )
        validated = await async_validate_config_item(self.hass, automation_id, config_payload)
        if validated is None:
            _LOGGER.error(
                "[managed_actions] Validation returned None for automation_id=%s",
                automation_id,
            )
            raise ValueError("Automation config validation returned no result")
        await self._call_automation_config_api("POST", automation_id, config_payload)
        self._remember_recent_rule_snapshot(
            automation_id=automation_id,
            location_id=location_id,
            name=name,
            trigger_type=normalized_trigger,
            trigger_types=normalized_trigger_types,
            ambient_condition=normalized_ambient_condition,
            must_be_occupied=must_be_occupied,
            require_property_activity=compiled_rule.require_property_activity,
            time_condition_enabled=bool(time_condition_enabled),
            start_time=normalized_start_time,
            end_time=normalized_end_time,
            run_on_startup=run_on_startup if isinstance(run_on_startup, bool) else None,
            rule_uuid=normalized_rule_uuid,
            actions=normalized_actions,
            user_named=bool(user_named),
            daily_gating_enabled=effective_daily_gating,
            gen_hash=composed.gen_hash,
        )

        entity_id = await self._resolve_created_entity_id(
            automation_id,
            max_attempts=_ENTITY_RESOLVE_MAX_ATTEMPTS,
            wait_seconds=_ENTITY_RESOLVE_WAIT_SECONDS,
        )
        if entity_id:
            _LOGGER.info(
                "[managed_actions] Rule created automation_id=%s entity_id=%s",
                automation_id,
                entity_id,
            )
            self._apply_topomation_grouping(
                entity_id,
                normalized_trigger,
                area_id=compiled_rule.ha_area_id,
                icon=compiled_rule.icon,
            )
        else:
            timeout_seconds = _ENTITY_RESOLVE_MAX_ATTEMPTS * _ENTITY_RESOLVE_WAIT_SECONDS
            self._recent_rule_snapshots.pop(automation_id, None)
            _LOGGER.warning(
                "[managed_actions] Rule written via config API but entity did not appear after %.1fs. "
                "Rolling back attempted write. "
                "The integration uses the same REST API as the HA automation UI (writes to automations.yaml). "
                "Ensure configuration.yaml includes that file (e.g. automation: !include automations.yaml). "
                "automation_id=%s",
                timeout_seconds,
                automation_id,
            )
            error_message = (
                "Managed action rule was written but Home Assistant did not register it after "
                f"{timeout_seconds:.1f}s. Ensure configuration.yaml includes automations.yaml "
                "(for example: automation: !include automations.yaml)."
            )
            try:
                # This id was just written by Topomation. Delete it directly so a
                # follow-up metadata lookup cannot skip the rollback.
                await self._call_automation_config_api("DELETE", automation_id)
            except Exception as err:
                _LOGGER.warning(
                    "Failed rollback after managed rule registration timeout for %s",
                    automation_id,
                    exc_info=True,
                )
                raise ValueError(
                    error_message
                    + " Topomation could not roll back automatically; check automations.yaml for a stale entry."
                ) from err
            raise ValueError(error_message + " Topomation rolled back the attempted write.")

        return {
            "id": automation_id,
            "entity_id": entity_id or f"automation.{automation_id}",
            "name": name,
            "trigger_type": normalized_trigger,
            "trigger_types": list(normalized_trigger_types),
            "actions": normalized_actions,
            "ambient_condition": normalized_ambient_condition,
            "must_be_occupied": must_be_occupied,
            "require_property_activity": compiled_rule.require_property_activity,
            "time_condition_enabled": bool(time_condition_enabled),
            "start_time": normalized_start_time,
            "end_time": normalized_end_time,
            "run_on_startup": run_on_startup if isinstance(run_on_startup, bool) else None,
            "rule_uuid": normalized_rule_uuid,
            "ha_area_id": compiled_rule.ha_area_id,
            "icon": compiled_rule.icon,
            "daily_gating_enabled": effective_daily_gating,
            "enabled": True,
        }

    def _loaded_automation_config(
        self,
        *,
        automation_id: str | None,
        entity_id: str | None,
    ) -> Mapping[str, Any] | None:
        """Return raw config for a loaded automation matching id or entity id."""
        target_id = str(automation_id or "").strip()
        if target_id.startswith("automation."):
            target_id = target_id.split(".", 1)[1].strip()
        target_entity = str(entity_id or "").strip()
        if not target_id and not target_entity:
            return None

        component = self.hass.data.get(AUTOMATION_DATA_COMPONENT)
        entities = self._snapshot_automation_entities(component)
        if not entities:
            return None

        entity_registry = er.async_get(self.hass)
        for automation_entity in entities:
            current_entity_id = getattr(automation_entity, "entity_id", None)
            raw_config = getattr(automation_entity, "raw_config", None)
            unique_id = getattr(automation_entity, "unique_id", None)
            if not isinstance(current_entity_id, str) or not current_entity_id:
                continue
            if not isinstance(raw_config, Mapping):
                continue
            resolved_id = (
                self._resolve_automation_id(
                    entity_registry,
                    current_entity_id,
                    raw_config,
                    unique_id,
                )
                or ""
            )
            if target_entity and current_entity_id == target_entity:
                return raw_config
            if target_id and resolved_id == target_id:
                return raw_config
            if target_id and current_entity_id == f"automation.{target_id}":
                return raw_config
        return None

    @staticmethod
    def _automation_config_from_payload(payload: Any) -> Mapping[str, Any] | None:
        """Return an automation config mapping from a config API payload."""
        if not isinstance(payload, Mapping) or not payload:
            return None
        nested = payload.get("config")
        candidate: Mapping[str, Any] = nested if isinstance(nested, Mapping) else payload
        identity_keys = (
            "description",
            "alias",
            "triggers",
            "trigger",
            "actions",
            "action",
            CONF_ID,
            "id",
        )
        if any(key in candidate for key in identity_keys):
            return candidate
        return None

    def _fresh_snapshot_exists(self, automation_id: str) -> bool:
        """Return True when this process just wrote the automation id."""
        if not automation_id:
            return False
        snapshot = self._recent_rule_snapshots.get(automation_id)
        if snapshot is None:
            return False
        if monotonic() - snapshot.saved_at_monotonic > _RECENT_RULE_SNAPSHOT_TTL_SECONDS:
            self._recent_rule_snapshots.pop(automation_id, None)
            return False
        return True

    def _config_id_for_mutation(
        self,
        automation_id: str | None,
        entity_id: str | None,
    ) -> str:
        """Resolve the config id a mutation would send to the automation API."""
        raw = str(automation_id or "").strip()
        if raw.startswith("automation."):
            raw = raw.split(".", 1)[1].strip()
        if raw:
            return raw
        if entity_id:
            return self._config_id_for_entity_id(entity_id)
        return ""

    async def _automation_ownership(
        self,
        *,
        automation_id: str | None = None,
        entity_id: str | None = None,
    ) -> Literal["absent", "managed", "foreign"]:
        """Classify an automation before overwrite, delete, or toggle.

        Managed means the description carries a parseable ``[topomation]`` metadata
        line, the same check ``async_list_rules`` uses. A config id with no
        automation yet is absent and may be created. Anything else is foreign.
        """
        loaded = self._loaded_automation_config(
            automation_id=automation_id,
            entity_id=entity_id,
        )
        if loaded is not None:
            if self._parse_metadata(loaded.get("description")) is not None:
                return "managed"
            return "foreign"

        config_id = self._config_id_for_mutation(automation_id, entity_id)
        if not config_id:
            return "absent"

        missing = False
        payload: Any = None
        try:
            payload = await self._call_automation_config_api("GET", config_id)
        except ValueError as err:
            if not str(err).startswith("Automation API GET 404"):
                raise
            missing = True

        if not missing:
            config = self._automation_config_from_payload(payload)
            if config is None or self._parse_metadata(config.get("description")) is None:
                return "foreign"
            return "managed"

        if self._fresh_snapshot_exists(config_id):
            return "managed"
        return "absent"

    async def _reject_unmanaged_automation_target(
        self,
        automation_id: str | None = None,
        entity_id: str | None = None,
        *,
        allow_absent: bool,
    ) -> None:
        """Raise unless the target is a Topomation automation, or absent when allowed."""
        ownership = await self._automation_ownership(
            automation_id=automation_id,
            entity_id=entity_id,
        )
        if ownership == "managed":
            return
        if ownership == "absent" and allow_absent:
            return
        raise ValueError(_UNMANAGED_AUTOMATION_ERROR)

    async def async_delete_rule(
        self,
        *,
        automation_id: str,
        entity_id: str | None = None,
    ) -> None:
        """Delete a managed action automation via HA config REST API."""
        config_id = automation_id.strip()
        if config_id.startswith("automation."):
            config_id = config_id.split(".", 1)[1].strip()
        if not config_id and entity_id:
            config_id = self._config_id_for_entity_id(entity_id)

        if not config_id:
            raise ValueError("Automation id is required")

        ownership = await self._automation_ownership(
            automation_id=config_id,
            entity_id=entity_id,
        )
        if ownership == "absent":
            self._recent_rule_snapshots.pop(config_id, None)
            _LOGGER.debug("Skipping delete for missing automation %s", config_id)
            return
        if ownership != "managed":
            raise ValueError(_UNMANAGED_AUTOMATION_ERROR)

        await self._call_automation_config_api("DELETE", config_id)
        self._recent_rule_snapshots.pop(config_id, None)

    async def async_set_rule_enabled(self, *, entity_id: str, enabled: bool) -> None:
        """Enable or disable one Topomation-managed automation entity."""
        await self._reject_unmanaged_automation_target(
            entity_id=entity_id,
            allow_absent=False,
        )
        await self.hass.services.async_call(
            AUTOMATION_DOMAIN,
            "turn_on" if enabled else "turn_off",
            {"entity_id": entity_id},
            blocking=True,
        )

    async def async_delete_rules_for_location(self, location_id: str) -> list[str]:
        """Delete all Topomation-managed automations linked to a location."""
        deleted_automation_ids: list[str] = []
        target_location_id = location_id.strip()
        if not target_location_id:
            return deleted_automation_ids

        component = self.hass.data.get(AUTOMATION_DATA_COMPONENT)
        entities = self._snapshot_automation_entities(component)
        entity_registry = er.async_get(self.hass)

        for automation_entity in entities:
            entity_id = getattr(automation_entity, "entity_id", None)
            raw_config = getattr(automation_entity, "raw_config", None)
            unique_id = getattr(automation_entity, "unique_id", None)
            if not isinstance(entity_id, str) or not entity_id:
                continue
            if not isinstance(raw_config, Mapping):
                continue

            metadata = self._parse_metadata(raw_config.get("description"))
            if metadata is None or metadata.location_id != target_location_id:
                continue

            automation_id = self._resolve_automation_id(
                entity_registry,
                entity_id,
                raw_config,
                unique_id,
            ) or self._config_id_for_entity_id(entity_id)
            if not automation_id:
                _LOGGER.debug(
                    "Skipping managed automation delete with unknown config id: entity_id=%s location=%s",
                    entity_id,
                    target_location_id,
                )
                continue

            try:
                await self.async_delete_rule(
                    automation_id=automation_id,
                    entity_id=entity_id,
                )
                deleted_automation_ids.append(automation_id)
            except Exception:  # pragma: no cover - defensive logging
                _LOGGER.warning(
                    "Failed to delete managed automation %s for deleted location %s",
                    automation_id,
                    target_location_id,
                    exc_info=True,
                )

        return deleted_automation_ids

    async def async_rebuild_stale_rules(
        self,
        *,
        min_version: int = 0,
        location_id: str | None = None,
    ) -> dict[str, int]:
        """Rebuild drifted rules, one run at a time.

        ``location_id`` limits the run to that location and its descendants, which
        can inherit its lux sensor. Runs are serialized because an automation is
        briefly missing from Home Assistant while its config is rewritten, and a
        concurrent run would skip it.
        """
        async with self._rebuild_lock:
            return await self._async_rebuild_stale_rules(
                min_version=min_version, location_id=location_id
            )

    async def _async_rebuild_stale_rules(
        self,
        *,
        min_version: int,
        location_id: str | None,
    ) -> dict[str, int]:
        """Rewrite managed rules whose generated YAML has drifted from current codegen.

        Detection is automatic via ``gen_hash``: each rule is recomposed from its
        stored inputs and rebuilt only if the freshly generated fingerprint differs
        from the one saved in its metadata (rules created before fingerprinting have
        an empty stored hash and rebuild once). ``min_version`` is an optional manual
        override that additionally forces any rule below that metadata version to
        rebuild — a sledgehammer for cases the hash cannot see (e.g. a change in how
        inputs are reconstructed). Untouched rules are never rewritten, so their
        ``last_triggered`` (and thus daily gating) is preserved.
        """
        if self._loc_mgr is None:
            return {"checked": 0, "rebuilt": 0, "failed": 0}

        checked = 0
        rebuilt = 0
        failed = 0
        try:
            locations = list(self._loc_mgr.all_locations())
        except Exception:
            _LOGGER.debug("Unable to enumerate locations for managed rule rebuild", exc_info=True)
            return {"checked": 0, "rebuilt": 0, "failed": 0}

        for location in locations:
            current_id = str(getattr(location, "id", "") or "").strip()
            if not current_id:
                continue
            if location_id is not None and not self._is_in_location_tree(current_id, location_id):
                continue
            try:
                rules = await self.async_list_rules(current_id)
            except Exception:
                failed += 1
                _LOGGER.warning(
                    "Failed to list managed rules during rebuild for location %s",
                    current_id,
                    exc_info=True,
                )
                continue

            for rule in rules:
                checked += 1
                try:
                    compose_kwargs = self._rebuild_compose_kwargs(location, rule)
                    composed = self._compose_rule_config(**compose_kwargs)
                    stored_hash = str(rule.get("gen_hash") or "")
                    raw_version = rule.get("metadata_version")
                    metadata_version = raw_version if isinstance(raw_version, int) else 0
                    if composed.gen_hash == stored_hash and metadata_version >= min_version:
                        continue
                    rebuilt_rule = await self._write_composed_rule(composed)
                    if rule.get("enabled") is False:
                        entity_id = rebuilt_rule.get("entity_id")
                        if isinstance(entity_id, str) and entity_id:
                            await self.async_set_rule_enabled(entity_id=entity_id, enabled=False)
                    rebuilt += 1
                except Exception:
                    failed += 1
                    _LOGGER.warning(
                        "Failed to rebuild managed rule %s for location %s",
                        rule.get("id"),
                        current_id,
                        exc_info=True,
                    )

        if checked:
            _LOGGER.info(
                "Managed rule stale-rebuild checked=%d rebuilt=%d failed=%d min_version=%d",
                checked,
                rebuilt,
                failed,
                min_version,
            )
        return {"checked": checked, "rebuilt": rebuilt, "failed": failed}

    def _is_in_location_tree(self, location_id: str, root_id: str) -> bool:
        """Return whether a location is ``root_id`` or one of its descendants."""
        return location_id == root_id or any(
            ancestor.id == root_id for ancestor in self._loc_mgr.ancestors_of(location_id)
        )

    @staticmethod
    def _rebuild_compose_kwargs(location: Any, rule: Mapping[str, Any]) -> dict[str, Any]:
        """Map a listed rule dict back to _compose_rule_config kwargs for rebuild."""
        return {
            "location": location,
            "name": str(rule.get("name", "") or "Topomation rule"),
            "trigger_type": str(rule.get("trigger_type", "") or "on_occupied"),
            "trigger_types": (
                rule.get("trigger_types") if isinstance(rule.get("trigger_types"), list) else None
            ),
            "actions": rule.get("actions") if isinstance(rule.get("actions"), list) else None,
            "ambient_condition": (
                str(rule.get("ambient_condition"))
                if isinstance(rule.get("ambient_condition"), str)
                else None
            ),
            "must_be_occupied": (
                rule.get("must_be_occupied")
                if isinstance(rule.get("must_be_occupied"), bool)
                else None
            ),
            "require_property_activity": bool(rule.get("require_property_activity", False)),
            "time_condition_enabled": bool(rule.get("time_condition_enabled", False)),
            "start_time": (
                str(rule.get("start_time")) if isinstance(rule.get("start_time"), str) else None
            ),
            "end_time": (
                str(rule.get("end_time")) if isinstance(rule.get("end_time"), str) else None
            ),
            "run_on_startup": (
                rule.get("run_on_startup") if isinstance(rule.get("run_on_startup"), bool) else None
            ),
            "automation_id": str(rule.get("id")) if isinstance(rule.get("id"), str) else None,
            "rule_uuid": (
                str(rule.get("rule_uuid")) if isinstance(rule.get("rule_uuid"), str) else None
            ),
            "user_named": bool(rule.get("user_named", False)),
            "daily_gating_enabled": bool(rule.get("daily_gating_enabled", False)),
        }

    async def async_cleanup_legacy_grouping(self) -> dict[str, int]:
        """Reapply current HA grouping to existing managed rules.

        This is intentionally a startup one-shot migration path for the older
        trigger-specific Topomation labels. It can be removed after existing
        installs have had a release window to converge.
        """
        if self._loc_mgr is None:
            return {"checked": 0, "updated": 0, "failed": 0}

        checked = 0
        updated = 0
        failed = 0
        try:
            locations = list(self._loc_mgr.all_locations())
        except Exception:
            _LOGGER.debug("Unable to enumerate locations for grouping cleanup", exc_info=True)
            return {"checked": 0, "updated": 0, "failed": 0}

        for location in locations:
            location_id = str(getattr(location, "id", "") or "").strip()
            if not location_id:
                continue
            try:
                rules = await self.async_list_rules(location_id)
            except Exception:
                failed += 1
                _LOGGER.warning(
                    "Failed to list managed rules during grouping cleanup for location %s",
                    location_id,
                    exc_info=True,
                )
                continue

            for rule in rules:
                entity_id = rule.get("entity_id")
                if not isinstance(entity_id, str) or not entity_id:
                    continue
                checked += 1
                try:
                    raw_trigger_type = str(rule.get("trigger_type") or "on_occupied")
                    trigger_type = (
                        raw_trigger_type
                        if raw_trigger_type in _VALID_TRIGGER_TYPES
                        else "on_occupied"
                    )
                    if self._apply_topomation_grouping(
                        entity_id,
                        cast(ActionTriggerType, trigger_type),
                    ):
                        updated += 1
                except Exception:
                    failed += 1
                    _LOGGER.warning(
                        "Failed to clean managed grouping for %s",
                        entity_id,
                        exc_info=True,
                    )

        if checked:
            _LOGGER.info(
                "Managed grouping cleanup checked=%d updated=%d failed=%d",
                checked,
                updated,
                failed,
            )
        return {"checked": checked, "updated": updated, "failed": failed}

    def _snapshot_automation_entities(self, component: Any) -> list[Any]:
        """Return a stable list of automation entities from HA's automation component."""
        if component is None:
            return []
        raw_entities = getattr(component, "entities", [])
        if isinstance(raw_entities, Mapping):
            return list(raw_entities.values())
        return list(raw_entities)

    def _find_occupancy_entity_id(self, location_id: str) -> str | None:
        """Resolve occupancy binary sensor entity_id for a location id.

        Direct match first. For shadow-host locations (floor / building /
        grounds / property) the host itself has no binary_sensor — its
        occupancy lives on the managed-shadow location's sensor (ADR-HA-077).
        Fall back to that shadow location when no direct match is found.
        """
        candidate_ids: set[str] = {location_id}
        shadow_id = self._shadow_location_id_for_host(location_id)
        if shadow_id:
            candidate_ids.add(shadow_id)

        for state in self.hass.states.async_all("binary_sensor"):
            if state.attributes.get("device_class") != "occupancy":
                continue
            if state.attributes.get("location_id") in candidate_ids:
                return state.entity_id
        return None

    def _find_recent_activity_entity_id(self, property_location_id: str) -> str | None:
        """Resolve recent-activity binary sensor entity_id for a property id."""
        for state in self.hass.states.async_all("binary_sensor"):
            if state.attributes.get("location_id") != property_location_id:
                continue
            if state.attributes.get("recently_active") is not None:
                return state.entity_id
        return None

    def _ancestor_property_with_recent_activity(self, location: Any) -> Any | None:
        """Return the nearest ancestor property with recent activity enabled."""
        if self._loc_mgr is None:
            return None
        candidates: list[Any] = []
        if self._location_type(location) == "property":
            candidates.append(location)
        try:
            candidates.extend(list(self._loc_mgr.ancestors_of(location.id)))
        except Exception:  # pragma: no cover - defensive adapter boundary
            return None

        for candidate in candidates:
            if self._location_type(candidate) != "property":
                continue
            modules = getattr(candidate, "modules", {}) or {}
            config = modules.get("recent_activity", {}) if isinstance(modules, Mapping) else {}
            if isinstance(config, Mapping) and bool(config.get("enabled", False)):
                return candidate
        return None

    def _shadow_location_id_for_host(self, host_location_id: str) -> str | None:
        """Return the managed-shadow location_id whose host matches, if any."""
        if self._loc_mgr is None:
            return None
        try:
            locations = list(self._loc_mgr.all_locations())
        except Exception:  # pragma: no cover - defensive
            return None
        for location in locations:
            modules = getattr(location, "modules", None) or {}
            meta = modules.get("_meta") if isinstance(modules, Mapping) else None
            if not isinstance(meta, Mapping):
                continue
            if meta.get("role") != "managed_shadow":
                continue
            if meta.get("shadow_for_location_id") == host_location_id:
                return getattr(location, "id", None)
        return None

    def _normalize_trigger_type(self, trigger_type: str) -> ActionTriggerType:
        """Validate a managed action trigger type."""
        normalized = str(trigger_type or "").strip().lower()
        if normalized not in _VALID_TRIGGER_TYPES:
            raise ValueError(f"Invalid trigger_type '{trigger_type}'")
        return cast(ActionTriggerType, normalized)

    def _normalize_trigger_types(
        self,
        trigger_types: list[str] | tuple[str, ...] | None,
        *,
        fallback_trigger_type: str | None = None,
    ) -> tuple[ActionTriggerType, ...]:
        """Normalize one-or-many trigger types to a stable canonical tuple."""
        normalized: list[ActionTriggerType] = []
        seen: set[ActionTriggerType] = set()

        raw_values: list[str] = []
        if isinstance(trigger_types, list | tuple):
            raw_values.extend(str(value or "") for value in trigger_types)
        if fallback_trigger_type:
            raw_values.append(str(fallback_trigger_type))

        for raw_value in raw_values:
            trigger_type = self._normalize_trigger_type(raw_value)
            if trigger_type in seen:
                continue
            normalized.append(trigger_type)
            seen.add(trigger_type)

        if not normalized:
            raise ValueError("At least one trigger_type is required")

        ordered = sorted(normalized, key=_TRIGGER_TYPE_ORDER.index)
        if "on_occupied" in ordered and "on_vacant" in ordered:
            raise ValueError("Lighting rules cannot include both on_occupied and on_vacant")
        if "on_dark" in ordered and "on_bright" in ordered:
            raise ValueError("Lighting rules cannot include both on_dark and on_bright")
        return tuple(ordered)

    def _compile_managed_rule(
        self,
        *,
        location: Any,
        trigger_types: tuple[ActionTriggerType, ...],
        actions: list[dict[str, Any]],
        ambient_condition: str | None,
        must_be_occupied: bool | None,
        require_property_activity: bool = False,
    ) -> _CompiledManagedRule:
        """Normalize the product-level managed rule before HA config generation."""
        if not actions:
            raise ValueError("At least one action target is required")

        primary_action = actions[0]
        primary_entity_id = str(primary_action.get("entity_id", "")).strip()
        target_domain = primary_entity_id.split(".", 1)[0] if "." in primary_entity_id else ""
        lighting_rule = target_domain == "light"
        has_ambient_trigger = any(
            trigger_type in {"on_dark", "on_bright"} for trigger_type in trigger_types
        )
        has_occupancy_trigger = any(
            trigger_type in {"on_occupied", "on_vacant"} for trigger_type in trigger_types
        )

        if has_ambient_trigger and not lighting_rule:
            raise ValueError("Ambient triggers are only supported for Lighting rules")
        if require_property_activity and not lighting_rule:
            raise ValueError("Property activity conditions are only supported for Lighting rules")

        normalized_ambient_condition = self._normalize_ambient_condition(
            ambient_condition=ambient_condition,
            trigger_types=trigger_types,
        )
        normalized_must_be_occupied = must_be_occupied

        if not lighting_rule and normalized_ambient_condition != "any":
            normalized_ambient_condition = "any"

        if "on_bright" in trigger_types:
            # "dark" / "bright" here guard occupancy edges when both families are present
            # (ADR-HA-095 cross-family). Reject only the impossible same-family case:
            # bright lux edge with a global dark lux guard and no occupancy path.
            if normalized_ambient_condition == "dark" and not has_occupancy_trigger:
                raise ValueError("on_bright rules cannot require dark ambient state")
            if normalized_ambient_condition == "bright" and not has_occupancy_trigger:
                normalized_ambient_condition = "any"
        if "on_dark" in trigger_types:
            if normalized_ambient_condition == "bright" and not has_occupancy_trigger:
                raise ValueError("on_dark rules cannot require bright ambient state")
            if (
                normalized_ambient_condition == "dark"
                and not has_occupancy_trigger
                and not require_property_activity
            ):
                normalized_ambient_condition = "any"
            if require_property_activity and normalized_ambient_condition == "any":
                normalized_ambient_condition = "dark"

        if "on_occupied" in trigger_types:
            # "occupied" / "vacant" here guard ambient edges when both families
            # are present. Reject/strip only same-family-only occupancy guards.
            if normalized_must_be_occupied is False and not has_ambient_trigger:
                raise ValueError("on_occupied rules cannot require vacancy")
            if normalized_must_be_occupied is True and not has_ambient_trigger:
                normalized_must_be_occupied = None
        if "on_vacant" in trigger_types:
            if normalized_must_be_occupied is True and not has_ambient_trigger:
                raise ValueError("on_vacant rules cannot require occupancy")
            if normalized_must_be_occupied is False and not has_ambient_trigger:
                normalized_must_be_occupied = None

        property_activity_entity_id = None
        if require_property_activity:
            property_location = self._ancestor_property_with_recent_activity(location)
            if property_location is None:
                raise ValueError("No enabled property recent activity context found")
            property_activity_entity_id = self._find_recent_activity_entity_id(
                str(getattr(property_location, "id", "") or "")
            )
            if property_activity_entity_id is None:
                property_name = str(
                    getattr(property_location, "name", "Property") or "Property"
                ).strip()
                raise ValueError(f'No recent activity binary sensor found for property "{property_name}"')

        return _CompiledManagedRule(
            trigger_type=trigger_types[0],
            trigger_types=trigger_types,
            ambient_condition=normalized_ambient_condition,
            must_be_occupied=normalized_must_be_occupied,
            require_property_activity=bool(require_property_activity),
            actions=actions,
            icon=self._select_generated_icon(actions),
            ha_area_id=self._resolve_managed_rule_ha_area_id(location),
            property_activity_entity_id=property_activity_entity_id,
        )

    def _resolve_managed_rule_ha_area_id(self, location: Any) -> str:
        """Resolve the mandatory HA area that should own a managed automation."""
        location_id = str(getattr(location, "id", "") or "").strip()
        location_name = str(getattr(location, "name", location_id or "Location") or "").strip()
        location_type = self._location_type(location)

        if location_type in {"area", "subarea"}:
            ha_area_id = self._location_ha_area_id(location)
            if ha_area_id and self._ha_area_exists(ha_area_id):
                return ha_area_id
            raise ValueError(
                f'No valid HA area found for location "{location_name}" ({location_id})'
            )

        if location_type in {"property", "building", "grounds", "floor"}:
            shadow_location = self._managed_shadow_location_for_host(location_id)
            shadow_area_id = self._location_ha_area_id(shadow_location) if shadow_location else None
            if shadow_area_id and self._ha_area_exists(shadow_area_id):
                return shadow_area_id
            raise ValueError(
                f'No valid managed-shadow HA area found for location "{location_name}" ({location_id})'
            )

        ha_area_id = self._location_ha_area_id(location)
        if ha_area_id and self._ha_area_exists(ha_area_id):
            return ha_area_id
        raise ValueError(f'No valid HA area found for location "{location_name}" ({location_id})')

    def _managed_shadow_location_for_host(self, host_location_id: str) -> Any | None:
        """Return the managed-shadow location object for a structural host."""
        if self._loc_mgr is None or not host_location_id:
            return None
        try:
            locations = list(self._loc_mgr.all_locations())
        except Exception:  # pragma: no cover - defensive
            return None
        for location in locations:
            meta = self._location_meta(location)
            if str(meta.get("role", "")).strip().lower() != "managed_shadow":
                continue
            if meta.get("shadow_for_location_id") == host_location_id:
                return location
        return None

    def _ha_area_exists(self, ha_area_id: str) -> bool:
        """Return True when HA's area registry contains the given area id."""
        try:
            return ar.async_get(self.hass).async_get_area(ha_area_id) is not None
        except Exception:  # pragma: no cover - test doubles may omit registries
            return False

    @staticmethod
    def _location_meta(location: Any) -> Mapping[str, Any]:
        modules = getattr(location, "modules", {}) or {}
        meta = modules.get("_meta", {}) if isinstance(modules, Mapping) else {}
        return meta if isinstance(meta, Mapping) else {}

    def _location_type(self, location: Any) -> str:
        raw_type = str(self._location_meta(location).get("type", "") or "").strip().lower()
        return raw_type or "area"

    def _location_ha_area_id(self, location: Any) -> str | None:
        if location is None:
            return None
        raw_area_id = getattr(location, "ha_area_id", None)
        if isinstance(raw_area_id, str) and raw_area_id.strip():
            return raw_area_id.strip()
        meta_area_id = self._location_meta(location).get("ha_area_id")
        if isinstance(meta_area_id, str) and meta_area_id.strip():
            return meta_area_id.strip()
        return None

    def _select_generated_icon(self, actions: list[Mapping[str, Any]]) -> str:
        """Select the Topomation-owned generated automation icon."""
        primary_action = actions[0] if actions else {}
        entity_id = str(primary_action.get("entity_id", "") or "").strip()
        service = str(primary_action.get("service", "") or "").strip()
        domain = entity_id.split(".", 1)[0] if "." in entity_id else ""

        if domain == "light":
            return "mdi:lightbulb-off" if service == "turn_off" else "mdi:lightbulb-group"
        if domain == "fan":
            return "mdi:fan"
        if domain == "switch":
            return "mdi:power-plug"
        if domain == "media_player":
            if service in {"media_play", "turn_on"}:
                return "mdi:play"
            if service in {"media_pause", "media_stop"}:
                return "mdi:pause"
            if service in {"volume_mute", "mute_volume"}:
                return "mdi:volume-mute"
            if service.startswith("volume"):
                return "mdi:volume-high"
            return "mdi:speaker-wireless"
        if domain == "climate":
            return "mdi:thermostat"
        if domain == "vacuum":
            if service in {"pause", "stop"}:
                return "mdi:pause"
            if service in {"return_to_base", "dock"}:
                return "mdi:robot-vacuum-variant"
            return "mdi:robot-vacuum"
        if domain == "scene":
            return "mdi:palette"
        return "mdi:home-automation"

    def _prune_recent_rule_snapshots(self) -> None:
        """Drop expired snapshot entries."""
        now = monotonic()
        expired_keys = [
            automation_id
            for automation_id, snapshot in self._recent_rule_snapshots.items()
            if now - snapshot.saved_at_monotonic > _RECENT_RULE_SNAPSHOT_TTL_SECONDS
        ]
        for automation_id in expired_keys:
            self._recent_rule_snapshots.pop(automation_id, None)

    def _get_recent_rule_snapshot(
        self,
        automation_id: str,
        *,
        location_id: str,
    ) -> _RecentRuleSnapshot | None:
        """Return a non-expired snapshot for this automation/location pair."""
        if not automation_id:
            return None
        snapshot = self._recent_rule_snapshots.get(automation_id)
        if snapshot is None:
            return None
        if monotonic() - snapshot.saved_at_monotonic > _RECENT_RULE_SNAPSHOT_TTL_SECONDS:
            self._recent_rule_snapshots.pop(automation_id, None)
            return None
        if snapshot.location_id != location_id:
            return None
        return snapshot

    def _remember_recent_rule_snapshot(
        self,
        *,
        automation_id: str,
        location_id: str,
        name: str,
        trigger_type: ActionTriggerType,
        trigger_types: tuple[ActionTriggerType, ...],
        ambient_condition: ActionAmbientCondition,
        must_be_occupied: bool | None,
        require_property_activity: bool,
        time_condition_enabled: bool,
        start_time: str,
        end_time: str,
        run_on_startup: bool | None,
        rule_uuid: str,
        actions: list[dict[str, Any]],
        user_named: bool,
        daily_gating_enabled: bool = False,
        gen_hash: str = "",
    ) -> None:
        """Persist short-lived rule state after POST for immediate list consistency."""
        if not automation_id:
            return
        normalized_actions: list[dict[str, Any]] = []
        for action in actions:
            entry: dict[str, Any] = {
                "entity_id": str(action.get("entity_id", "")).strip(),
                "service": str(action.get("service", "")).strip(),
            }
            raw_data = action.get("data")
            if isinstance(raw_data, Mapping) and raw_data:
                entry["data"] = dict(raw_data)
            if self._action_supports_only_if_off(entry["entity_id"], entry["service"]):
                only_if_off = action.get("only_if_off")
                if isinstance(only_if_off, bool):
                    entry["only_if_off"] = only_if_off
            if entry["entity_id"] and entry["service"]:
                normalized_actions.append(entry)

        snapshot = _RecentRuleSnapshot(
            saved_at_monotonic=monotonic(),
            metadata_version=_AUTOMATION_METADATA_VERSION,
            location_id=location_id,
            name=name,
            trigger_type=trigger_type,
            trigger_types=trigger_types,
            ambient_condition=ambient_condition,
            must_be_occupied=must_be_occupied,
            require_property_activity=bool(require_property_activity),
            time_condition_enabled=time_condition_enabled,
            start_time=start_time,
            end_time=end_time,
            run_on_startup=run_on_startup if isinstance(run_on_startup, bool) else None,
            rule_uuid=rule_uuid,
            user_named=bool(user_named),
            actions=normalized_actions,
            daily_gating_enabled=bool(daily_gating_enabled),
            gen_hash=gen_hash,
        )
        self._recent_rule_snapshots[automation_id] = snapshot

    def _default_ambient_condition_for_trigger(
        self,
        trigger_types: tuple[ActionTriggerType, ...],
    ) -> ActionAmbientCondition:
        _ = trigger_types
        return "any"

    def _normalize_ambient_condition(
        self,
        *,
        ambient_condition: str | None,
        trigger_types: tuple[ActionTriggerType, ...],
    ) -> ActionAmbientCondition:
        if isinstance(ambient_condition, str):
            normalized = ambient_condition.strip().lower()
            if normalized in _VALID_AMBIENT_CONDITIONS:
                return normalized  # type: ignore[return-value]
        return self._default_ambient_condition_for_trigger(trigger_types)

    def _normalize_time_hhmm(self, value: str | None, fallback: str) -> str:
        raw = str(value or "").strip()
        if not raw:
            return fallback
        parts = raw.split(":")
        if len(parts) < 2:
            return fallback
        try:
            hour = int(parts[0])
            minute = int(parts[1])
        except ValueError:
            return fallback
        if hour < 0 or hour > 23 or minute < 0 or minute > 59:
            return fallback
        return f"{hour:02d}:{minute:02d}"

    def _ambient_trigger_config(self, location: Any) -> dict[str, Any]:
        """Extract ambient trigger-relevant configuration from the location config."""
        modules = getattr(location, "modules", {}) or {}
        ambient = modules.get("ambient", {}) if isinstance(modules, Mapping) else {}
        if not isinstance(ambient, Mapping):
            ambient = {}

        lux_sensor_raw = str(ambient.get("lux_sensor", "") or "").strip()
        lux_sensor = lux_sensor_raw if lux_sensor_raw.startswith("sensor.") else None

        try:
            dark_threshold = float(ambient.get("dark_threshold", AMBIENT_DARK_THRESHOLD_DEFAULT))
        except (TypeError, ValueError):
            dark_threshold = AMBIENT_DARK_THRESHOLD_DEFAULT
        try:
            bright_threshold = float(
                ambient.get("bright_threshold", AMBIENT_BRIGHT_THRESHOLD_DEFAULT)
            )
        except (TypeError, ValueError):
            bright_threshold = max(dark_threshold + 1.0, AMBIENT_BRIGHT_THRESHOLD_DEFAULT)

        if bright_threshold <= dark_threshold:
            bright_threshold = dark_threshold + 1.0

        inherited_lux_sensor: str | None = None
        if bool(ambient.get("inherit_from_parent", True)) and self._loc_mgr is not None:
            try:
                ancestors = self._loc_mgr.ancestors_of(location.id)
            except Exception:
                ancestors = []
            for ancestor in ancestors:
                ancestor_modules = getattr(ancestor, "modules", {}) or {}
                ancestor_ambient = (
                    ancestor_modules.get("ambient", {})
                    if isinstance(ancestor_modules, Mapping)
                    else {}
                )
                if not isinstance(ancestor_ambient, Mapping):
                    continue
                candidate = str(ancestor_ambient.get("lux_sensor", "") or "").strip()
                if candidate.startswith("sensor."):
                    inherited_lux_sensor = candidate
                    break

        local_light_entity_ids = self._ambient_local_lux_light_entity_ids(
            ambient,
            list(getattr(location, "entity_ids", []) or []),
        )

        return {
            "lux_sensor": lux_sensor,
            "inherited_lux_sensor": inherited_lux_sensor,
            "dark_threshold": dark_threshold,
            "bright_threshold": bright_threshold,
            "fallback_to_sun": bool(ambient.get("fallback_to_sun", True)),
            "local_light_entity_ids": local_light_entity_ids,
        }

    @staticmethod
    def _ambient_local_lux_light_entity_ids(
        ambient: Mapping[str, Any],
        location_entity_ids: list[Any],
    ) -> list[str]:
        """Return local light entities that can contaminate a local lux sensor."""
        configured = ambient.get("local_lux_light_entity_ids")
        if isinstance(configured, list):
            return [
                entity_id
                for entity_id in configured
                if isinstance(entity_id, str) and entity_id.startswith("light.")
            ]
        return []

    def _build_trigger_definitions(
        self,
        *,
        trigger_types: tuple[ActionTriggerType, ...],
        occupancy_entity_id: str | None,
        ambient_config: Mapping[str, Any],
        property_activity_entity_id: str | None = None,
        require_property_activity: bool = False,
    ) -> list[dict[str, Any]]:
        """Build Home Assistant trigger definitions for one managed action rule."""
        triggers: list[dict[str, Any]] = []
        for trigger_type in trigger_types:
            if trigger_type in {"on_occupied", "on_vacant"}:
                if not occupancy_entity_id:
                    raise ValueError(
                        "Occupancy trigger requested but no occupancy entity was found"
                    )
                triggers.append(
                    {
                        "trigger": "state",
                        "entity_id": occupancy_entity_id,
                        "to": "on" if trigger_type == "on_occupied" else "off",
                        "id": trigger_type,
                    }
                )
                continue

            threshold = self._ambient_threshold_for_trigger(trigger_type, ambient_config)
            threshold_key = "below" if trigger_type == "on_dark" else "above"
            for lux_sensor in self._ambient_trigger_lux_sources(ambient_config):
                if trigger_type == "on_dark":
                    triggers.append(
                        {
                            "trigger": "numeric_state",
                            "entity_id": lux_sensor,
                            threshold_key: threshold,
                            "id": trigger_type,
                        }
                    )
                elif trigger_type == "on_bright":
                    triggers.append(
                        {
                            "trigger": "numeric_state",
                            "entity_id": lux_sensor,
                            threshold_key: threshold,
                            "id": trigger_type,
                        }
                    )

            if self._ambient_uses_sun_fallback_trigger(ambient_config):
                triggers.append(
                    {
                        "trigger": "state",
                        "entity_id": "sun.sun",
                        "to": "below_horizon" if trigger_type == "on_dark" else "above_horizon",
                        "id": trigger_type,
                    }
                )
        if require_property_activity and "on_dark" in trigger_types:
            if not property_activity_entity_id:
                raise ValueError("Property activity trigger requires a recent activity sensor")
            triggers.append(
                {
                    "trigger": "state",
                    "entity_id": property_activity_entity_id,
                    "to": "on",
                    "id": "property_activity",
                }
            )
        return triggers

    @staticmethod
    def _effective_ambient_lux_sensor(ambient_config: Mapping[str, Any]) -> str | None:
        """Return the primary lux source for legacy callers."""
        lux_sensor = ambient_config.get("lux_sensor")
        if isinstance(lux_sensor, str) and lux_sensor:
            return lux_sensor
        inherited_lux_sensor = ambient_config.get("inherited_lux_sensor")
        if isinstance(inherited_lux_sensor, str) and inherited_lux_sensor:
            return inherited_lux_sensor
        return None

    @staticmethod
    def _ambient_trigger_lux_sources(ambient_config: Mapping[str, Any]) -> list[str]:
        """Return lux sources that can wake an ambient automation."""
        sources: list[str] = []
        for key in ("lux_sensor", "inherited_lux_sensor"):
            value = ambient_config.get(key)
            if isinstance(value, str) and value and value not in sources:
                sources.append(value)
        return sources

    @staticmethod
    def _ambient_threshold_for_trigger(
        trigger_type: ActionTriggerType,
        ambient_config: Mapping[str, Any],
    ) -> float:
        """Return the configured threshold for a dark/bright trigger."""
        if trigger_type == "on_dark":
            return float(ambient_config.get("dark_threshold", AMBIENT_DARK_THRESHOLD_DEFAULT))
        return float(ambient_config.get("bright_threshold", AMBIENT_BRIGHT_THRESHOLD_DEFAULT))

    @staticmethod
    def _ambient_uses_sun_fallback_trigger(ambient_config: Mapping[str, Any]) -> bool:
        """Return true when generated rules should wake from sun fallback."""
        if not bool(ambient_config.get("fallback_to_sun", True)):
            return False
        inherited_lux_sensor = ambient_config.get("inherited_lux_sensor")
        if isinstance(inherited_lux_sensor, str) and inherited_lux_sensor:
            return False
        local_lux_sensor = ambient_config.get("lux_sensor")
        if isinstance(local_lux_sensor, str) and local_lux_sensor:
            return bool(TopomationManagedActions._local_light_entity_ids(ambient_config))
        return True

    @staticmethod
    def _numeric_state_clause(
        entity_id: str,
        *,
        dark_state: bool,
        threshold: float,
    ) -> dict[str, Any]:
        """Build a numeric dark/bright condition clause."""
        return {
            "condition": "numeric_state",
            "entity_id": entity_id,
            "below" if dark_state else "above": threshold,
        }

    @staticmethod
    def _numeric_unavailable_clause(entity_id: str) -> dict[str, Any]:
        """Build a template condition that is true when an entity is not numeric."""
        return {
            "condition": "template",
            "value_template": (
                "{{ states('" + entity_id.replace("'", "\\'") + "') | float(none) is none }}"
            ),
        }

    @staticmethod
    def _and_clause(clauses: list[dict[str, Any]]) -> dict[str, Any]:
        """Return one clause or an HA and condition for many clauses."""
        flattened: list[dict[str, Any]] = []
        for clause in clauses:
            if clause.get("condition") == "and" and isinstance(clause.get("conditions"), list):
                flattened.extend(clause["conditions"])
            else:
                flattened.append(clause)
        clauses = flattened
        if len(clauses) == 1:
            return clauses[0]
        return {"condition": "and", "conditions": clauses}

    @staticmethod
    def _or_clause(clauses: list[dict[str, Any]]) -> dict[str, Any]:
        """Return one clause or an HA or condition for many clauses."""
        flattened: list[dict[str, Any]] = []
        for clause in clauses:
            if clause.get("condition") == "or" and isinstance(clause.get("conditions"), list):
                flattened.extend(clause["conditions"])
            else:
                flattened.append(clause)
        clauses = flattened
        if len(clauses) == 1:
            return clauses[0]
        return {"condition": "or", "conditions": clauses}

    @staticmethod
    def _local_light_entity_ids(ambient_config: Mapping[str, Any]) -> list[str]:
        """Return configured local light entities for ambient contamination."""
        return [
            entity_id
            for entity_id in ambient_config.get("local_light_entity_ids", [])
            if isinstance(entity_id, str) and entity_id.startswith("light.")
        ]

    def _local_lights_off_clause(
        self,
        ambient_config: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        """Build a condition requiring all local contaminating lights to be off."""
        local_light_entity_ids = self._local_light_entity_ids(ambient_config)
        if not local_light_entity_ids:
            return None
        return self._and_clause(
            [
                {"condition": "state", "entity_id": entity_id, "state": "off"}
                for entity_id in local_light_entity_ids
            ]
        )

    def _local_lights_on_clause(
        self,
        ambient_config: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        """Build a condition that is true when any contaminating local light is on."""
        local_light_entity_ids = self._local_light_entity_ids(ambient_config)
        if not local_light_entity_ids:
            return None
        return self._or_clause(
            [
                {"condition": "state", "entity_id": entity_id, "state": "on"}
                for entity_id in local_light_entity_ids
            ]
        )

    def _ambient_condition_clause(
        self,
        *,
        ambient_condition: ActionAmbientCondition,
        ambient_config: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        """Build ambient state condition block for dark/bright constraints."""
        if ambient_condition == "any":
            return None

        dark_state = ambient_condition == "dark"
        threshold_key = "dark_threshold" if dark_state else "bright_threshold"
        threshold = float(
            ambient_config.get(
                threshold_key,
                AMBIENT_DARK_THRESHOLD_DEFAULT if dark_state else AMBIENT_BRIGHT_THRESHOLD_DEFAULT,
            )
        )
        local_lux_sensor = ambient_config.get("lux_sensor")
        inherited_lux_sensor = ambient_config.get("inherited_lux_sensor")

        clauses: list[dict[str, Any]] = []
        fallback_gates: list[dict[str, Any]] = []

        if isinstance(local_lux_sensor, str) and local_lux_sensor:
            local_clause_parts: list[dict[str, Any]] = []
            local_lights_off = self._local_lights_off_clause(ambient_config)
            if local_lights_off is not None:
                local_clause_parts.append(local_lights_off)
            local_clause_parts.append(
                self._numeric_state_clause(
                    local_lux_sensor,
                    dark_state=dark_state,
                    threshold=threshold,
                )
            )
            clauses.append(self._and_clause(local_clause_parts))

            local_lights_on = self._local_lights_on_clause(ambient_config)
            unusable_local_clauses = [self._numeric_unavailable_clause(local_lux_sensor)]
            if local_lights_on is not None:
                unusable_local_clauses.append(local_lights_on)
            fallback_gates.append(self._or_clause(unusable_local_clauses))

        if isinstance(inherited_lux_sensor, str) and inherited_lux_sensor:
            inherited_parts = list(fallback_gates)
            inherited_parts.append(
                self._numeric_state_clause(
                    inherited_lux_sensor,
                    dark_state=dark_state,
                    threshold=threshold,
                )
            )
            clauses.append(self._and_clause(inherited_parts))
            fallback_gates.append(self._numeric_unavailable_clause(inherited_lux_sensor))

        if self._ambient_uses_sun_fallback_trigger(ambient_config):
            sun_clause: dict[str, Any] = {
                "condition": "state",
                "entity_id": "sun.sun",
                "state": "below_horizon" if dark_state else "above_horizon",
            }
            if fallback_gates:
                clauses.append(self._and_clause([*fallback_gates, sun_clause]))
            else:
                clauses.append(sun_clause)

        if clauses:
            return self._or_clause(clauses)

        return {"condition": "template", "value_template": "{{ false }}"}

    @staticmethod
    def _trigger_passthrough_clause(trigger_types: tuple[ActionTriggerType, ...]) -> dict[str, Any]:
        """Allow non-ambient trigger families through source-arbitration conditions."""
        passthrough_ids = [
            trigger_type
            for trigger_type in trigger_types
            if trigger_type in {"on_occupied", "on_vacant"}
        ]
        if "on_dark" in trigger_types:
            passthrough_ids.append("property_activity")
        ids_literal = ", ".join(f"'{trigger_id}'" for trigger_id in passthrough_ids)
        return {
            "condition": "template",
            "value_template": (
                "{{ trigger is not defined or trigger.id in [" + ids_literal + "] }}"
            ),
        }

    def _build_condition_definitions(
        self,
        *,
        ambient_condition: ActionAmbientCondition,
        must_be_occupied: bool | None,
        occupancy_entity_id: str | None,
        time_condition_enabled: bool,
        start_time: str,
        end_time: str,
        ambient_config: Mapping[str, Any],
        daily_gating_enabled: bool = False,
        automation_id: str | None = None,
        property_activity_entity_id: str | None = None,
        require_property_activity: bool = False,
        trigger_types: tuple[ActionTriggerType, ...] = (),
    ) -> list[dict[str, Any]]:
        """Build Home Assistant condition list for one managed action rule."""
        conditions: list[dict[str, Any]] = []

        ambient_trigger_condition: ActionAmbientCondition | None = None
        if "on_dark" in trigger_types:
            ambient_trigger_condition = "dark"
        elif "on_bright" in trigger_types:
            ambient_trigger_condition = "bright"
        effective_ambient_condition = (
            ambient_condition
            if ambient_condition != "any"
            else ambient_trigger_condition or ambient_condition
        )
        ambient_clause = self._ambient_condition_clause(
            ambient_condition=effective_ambient_condition,
            ambient_config=ambient_config,
        )
        if ambient_clause is not None:
            if ambient_condition == "any" and ambient_trigger_condition and any(
                trigger_type in {"on_occupied", "on_vacant"} for trigger_type in trigger_types
            ):
                ambient_clause = self._or_clause(
                    [self._trigger_passthrough_clause(trigger_types), ambient_clause]
                )
            conditions.append(ambient_clause)

        if isinstance(must_be_occupied, bool):
            if not occupancy_entity_id:
                raise ValueError("Occupancy condition requires an occupancy sensor")
            conditions.append(
                {
                    "condition": "state",
                    "entity_id": occupancy_entity_id,
                    "state": "on" if must_be_occupied else "off",
                }
            )

        if require_property_activity:
            if not property_activity_entity_id:
                raise ValueError("Property activity condition requires a recent activity sensor")
            conditions.append(
                {
                    "condition": "state",
                    "entity_id": property_activity_entity_id,
                    "state": "on",
                }
            )

        if time_condition_enabled:
            conditions.append(
                {
                    "condition": "time",
                    "after": start_time,
                    "before": end_time,
                }
            )

        if daily_gating_enabled and automation_id:
            conditions.append(
                self._build_daily_gating_condition(
                    automation_id=automation_id,
                )
            )

        return conditions

    @staticmethod
    def _effective_daily_gating_enabled(
        daily_gating_enabled: bool,
        actions: list[Mapping[str, Any]] | list[dict[str, Any]],
    ) -> bool:
        """ADR-HA-091: once-per-day gating applies only to vacuum.start actions."""
        if not daily_gating_enabled:
            return False
        for raw_action in actions:
            if not isinstance(raw_action, Mapping):
                continue
            entity_id = str(raw_action.get("entity_id", "")).strip()
            service = str(raw_action.get("service", "")).strip()
            if entity_id.startswith("vacuum.") and service == "start":
                return True
        return False

    @staticmethod
    def _build_daily_gating_condition(
        *,
        automation_id: str,
    ) -> dict[str, Any]:
        """Build the daily-gating template condition for strict once-per-day firing.

        Self-references the automation via the ``this`` variable rather than a
        hard-coded ``automation.<id>`` entity id. Home Assistant derives an
        automation's entity id from its alias slug, not from the config ``id``,
        so ``state_attr('automation.<config_id>', ...)`` resolved to ``None`` and
        the gate never blocked (vacuum restarted on every vacancy). ``this`` is
        the automation's own state object, so it works regardless of entity id.
        """
        _ = automation_id  # retained so callers gate on a real automation id
        value_template = (
            "{%- set last = this.attributes.last_triggered -%}\n"
            "{{ last is none\n"
            "   or as_local(last).date() != as_local(now()).date() }}"
        )
        return {
            "condition": "template",
            "value_template": value_template,
        }

    def _build_stable_automation_id(
        self,
        location_id: str,
        trigger_types: tuple[ActionTriggerType, ...],
        action_entity_id: str,
        rule_name: str,
        rule_uuid: str | None = None,
    ) -> str:
        """Build a stable Topomation automation id so saves update in place."""
        loc_slug = self._slugify(location_id)
        trigger_slug = "_".join(trigger_type.removeprefix("on_") for trigger_type in trigger_types)
        action_slug = self._slugify(action_entity_id)
        if rule_uuid:
            uuid_slug = self._slugify(rule_uuid)[:24]
            return (
                f"{_TOPOMATION_AUTOMATION_ID_PREFIX}"
                f"{loc_slug}_{trigger_slug}_{action_slug}_{uuid_slug}"
            )
        name_slug = self._slugify(rule_name)[:40]
        return (
            f"{_TOPOMATION_AUTOMATION_ID_PREFIX}"
            f"{loc_slug}_{trigger_slug}_{action_slug}_{name_slug}"
        )

    def _normalize_existing_automation_id(self, value: str | None) -> str | None:
        """Normalize optional user-supplied automation id for in-place updates."""
        raw = str(value or "").strip()
        if not raw:
            return None
        if raw.startswith("automation."):
            raw = raw.split(".", 1)[1].strip()
        if not raw:
            return None
        if _AUTOMATION_ID_PATTERN.fullmatch(raw):
            return raw
        normalized = self._slugify(raw)
        return normalized or None

    def _normalize_rule_uuid(self, value: str | None) -> str:
        """Normalize stable per-rule UUID/token used for metadata + id suffix."""
        raw = str(value or "").strip().lower()
        if not raw:
            return ""
        normalized = re.sub(r"[^a-z0-9_-]+", "", raw).strip("_-")
        if not normalized:
            return ""
        if len(normalized) > 64:
            normalized = normalized[:64]
        if _RULE_UUID_PATTERN.fullmatch(normalized):
            return normalized
        return ""

    def _rule_uuid_from_automation_id(self, automation_id: str) -> str:
        """Derive a deterministic rule token from an automation id when metadata is missing."""
        raw = str(automation_id or "").strip().lower()
        if raw.startswith("automation."):
            raw = raw.split(".", 1)[1]
        normalized = re.sub(r"[^a-z0-9_-]+", "", raw).strip("_-")
        if not normalized:
            return ""
        if len(normalized) > 64:
            normalized = normalized[-64:]
        if _RULE_UUID_PATTERN.fullmatch(normalized):
            return normalized
        return ""

    @staticmethod
    def _slugify(value: str) -> str:
        """Slugify ID values to automation id safe segments."""
        slug = "".join(ch if ch.isalnum() else "_" for ch in value.strip().lower())
        slug = "_".join(part for part in slug.split("_") if part)
        return slug or "location"

    @staticmethod
    def _metadata_line(metadata_payload: Mapping[str, Any]) -> str:
        """Render metadata line stored in automation description."""
        return f"{TOPOMATION_AUTOMATION_METADATA_PREFIX} {json.dumps(dict(metadata_payload))}"

    def _parse_metadata(self, description: Any) -> _TopomationMetadata | None:
        """Parse Topomation metadata from automation description."""
        if not isinstance(description, str):
            return None
        if TOPOMATION_AUTOMATION_METADATA_PREFIX not in description:
            return None
        for line in (line.strip() for line in description.splitlines()):
            if not line.startswith(TOPOMATION_AUTOMATION_METADATA_PREFIX):
                continue
            raw_payload = line[len(TOPOMATION_AUTOMATION_METADATA_PREFIX) :].strip()
            if not raw_payload:
                return None
            try:
                parsed = json.loads(raw_payload)
            except json.JSONDecodeError:
                return None
            location_id = parsed.get("location_id")
            if not isinstance(location_id, str) or not location_id:
                return None
            raw_version = parsed.get("version") if isinstance(parsed, Mapping) else None
            version = raw_version if isinstance(raw_version, int) else 0

            raw_trigger_type = parsed.get("trigger_type")
            raw_trigger_types = parsed.get("trigger_types")
            try:
                trigger_types = self._normalize_trigger_types(
                    raw_trigger_types if isinstance(raw_trigger_types, list | tuple) else None,
                    fallback_trigger_type=str(raw_trigger_type or ""),
                )
            except ValueError:
                return None
            trigger_type = trigger_types[0]

            ambient_condition = self._normalize_ambient_condition(
                ambient_condition=(
                    parsed.get("ambient_condition") if isinstance(parsed, Mapping) else None
                ),
                trigger_types=trigger_types,
            )
            raw_must_be_occupied = (
                parsed.get("must_be_occupied") if isinstance(parsed, Mapping) else None
            )
            must_be_occupied = (
                raw_must_be_occupied if isinstance(raw_must_be_occupied, bool) else None
            )
            raw_require_property_activity = (
                parsed.get("require_property_activity") if isinstance(parsed, Mapping) else None
            )
            time_condition_enabled = bool(parsed.get("time_condition_enabled", False))
            start_time = self._normalize_time_hhmm(
                parsed.get("start_time") if isinstance(parsed, Mapping) else None,
                "18:00",
            )
            end_time = self._normalize_time_hhmm(
                parsed.get("end_time") if isinstance(parsed, Mapping) else None,
                "23:59",
            )
            run_on_startup = parsed.get("run_on_startup") if isinstance(parsed, Mapping) else None
            rule_uuid = self._normalize_rule_uuid(
                parsed.get("rule_uuid") if isinstance(parsed, Mapping) else None
            )
            if not rule_uuid and isinstance(parsed, Mapping):
                rule_uuid = self._rule_uuid_from_automation_id(
                    str(parsed.get("automation_id", "")).strip()
                )

            raw_user_named = parsed.get("user_named") if isinstance(parsed, Mapping) else None
            raw_daily_gating_enabled = (
                parsed.get("daily_gating_enabled") if isinstance(parsed, Mapping) else None
            )
            raw_gen_hash = parsed.get("gen_hash") if isinstance(parsed, Mapping) else None
            return _TopomationMetadata(
                version=version,
                location_id=location_id,
                trigger_type=trigger_type,
                trigger_types=trigger_types,
                ambient_condition=ambient_condition,
                must_be_occupied=must_be_occupied,
                require_property_activity=(
                    bool(raw_require_property_activity)
                    if isinstance(raw_require_property_activity, bool)
                    else False
                ),
                time_condition_enabled=time_condition_enabled,
                start_time=start_time,
                end_time=end_time,
                run_on_startup=run_on_startup if isinstance(run_on_startup, bool) else None,
                rule_uuid=rule_uuid,
                user_named=bool(raw_user_named) if isinstance(raw_user_named, bool) else False,
                daily_gating_enabled=(
                    bool(raw_daily_gating_enabled)
                    if isinstance(raw_daily_gating_enabled, bool)
                    else False
                ),
                gen_hash=raw_gen_hash if isinstance(raw_gen_hash, str) else "",
            )
        return None

    def _resolve_automation_id(
        self,
        entity_registry: er.EntityRegistry,
        entity_id: str,
        raw_config: Mapping[str, Any],
        unique_id: Any,
    ) -> str | None:
        """Resolve automation config id from config/entity registry metadata."""
        config_id = raw_config.get(CONF_ID)
        if isinstance(config_id, str) and config_id.strip():
            return config_id.strip()
        if isinstance(unique_id, str) and unique_id.strip():
            return unique_id.strip()
        entry = entity_registry.async_get(entity_id)
        if entry is not None and entry.unique_id:
            return str(entry.unique_id)
        return None

    def _resolve_rule_name(self, entity_id: str, raw_config: Mapping[str, Any]) -> str:
        """Resolve display name for one managed automation rule."""
        alias = raw_config.get("alias")
        if isinstance(alias, str) and alias.strip():
            return alias.strip()
        state = self.hass.states.get(entity_id)
        if state is not None:
            friendly_name = state.attributes.get("friendly_name")
            if isinstance(friendly_name, str) and friendly_name.strip():
                return friendly_name.strip()
        return entity_id

    def _extract_actions(
        self,
        raw_config: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        """Extract normalized action targets from raw automation config."""
        action_block = raw_config.get("actions", raw_config.get("action"))
        action_entries: list[Any]
        if isinstance(action_block, list):
            action_entries = action_block
        elif action_block is None:
            action_entries = []
        else:
            action_entries = [action_block]

        normalized_actions: list[dict[str, Any]] = []
        seen_entity_ids: set[str] = set()
        for raw_action in action_entries:
            if not isinstance(raw_action, Mapping):
                continue
            choose_entries = raw_action.get("choose")
            if isinstance(choose_entries, list):
                parsed_choose = self._extract_only_if_off_choose_action(raw_action)
                if parsed_choose is not None:
                    choose_entity_id = str(parsed_choose["entity_id"])
                    if choose_entity_id not in seen_entity_ids:
                        normalized_actions.append(parsed_choose)
                        seen_entity_ids.add(choose_entity_id)
                continue
            raw_service = raw_action.get("action") or raw_action.get("service")
            if not isinstance(raw_service, str) or not raw_service.strip():
                continue
            action_service_name = (
                raw_service.split(".", 1)[1] if "." in raw_service else raw_service
            ).strip()
            if not action_service_name:
                continue

            action_entity_id: str | None = None
            target = raw_action.get("target")
            if isinstance(target, Mapping):
                target_entity = target.get("entity_id")
                if isinstance(target_entity, str) and target_entity.strip():
                    action_entity_id = target_entity.strip()
                elif isinstance(target_entity, list):
                    for candidate in target_entity:
                        if isinstance(candidate, str) and candidate.strip():
                            action_entity_id = candidate.strip()
                            break
            if not action_entity_id:
                data = raw_action.get("data")
                if isinstance(data, Mapping):
                    data_entity = data.get("entity_id")
                    if isinstance(data_entity, str) and data_entity.strip():
                        action_entity_id = data_entity.strip()

            if not action_entity_id or action_entity_id in seen_entity_ids:
                continue
            action_data = self._normalize_action_data(raw_action.get("data"))
            normalized_actions.append(
                {
                    "entity_id": action_entity_id,
                    "service": action_service_name,
                    **({"data": action_data} if action_data else {}),
                }
            )
            seen_entity_ids.add(action_entity_id)

        return normalized_actions

    def _default_action_service_for_trigger(
        self, entity_id: str, trigger_type: ActionTriggerType
    ) -> str:
        """Return default service for one entity+trigger pairing."""
        domain = entity_id.split(".", 1)[0] if "." in entity_id else ""
        prefers_off = trigger_type in {"on_vacant", "on_bright"}
        if domain == "media_player":
            return "media_stop" if prefers_off else "media_play"
        if domain in {"switch", "fan", "light"}:
            return "turn_off" if prefers_off else "turn_on"
        if domain == "vacuum":
            # ADR-HA-091: vacancy is the safe time to clean; occupancy
            # interrupts politely with pause. Inverse of the switch/fan default.
            return "pause" if trigger_type == "on_occupied" else "start"
        if domain == "scene":
            # scene.turn_on is the only scene service. Vacancy activates another scene.
            return "turn_on"
        return "turn_off" if prefers_off else "turn_on"

    def _normalize_rule_actions(
        self,
        *,
        actions: list[Mapping[str, Any]] | None,
        trigger_type: ActionTriggerType,
    ) -> list[dict[str, Any]]:
        """Normalize multi-target action payload."""
        normalized: list[dict[str, Any]] = []
        seen_entity_ids: set[str] = set()
        for raw_action in actions or []:
            if not isinstance(raw_action, Mapping):
                continue
            entity_id = str(raw_action.get("entity_id", "")).strip()
            if not entity_id or entity_id in seen_entity_ids:
                continue
            raw_service = str(raw_action.get("service", "")).strip()
            service = raw_service or self._default_action_service_for_trigger(
                entity_id, trigger_type
            )
            if entity_id.startswith("scene."):
                service = "turn_on"
            data = None if entity_id.startswith("scene.") else self._normalize_action_data(
                raw_action.get("data")
            )
            only_if_off = (
                raw_action.get("only_if_off")
                if self._action_supports_only_if_off(entity_id, service)
                else None
            )
            normalized.append(
                {
                    "entity_id": entity_id,
                    "service": service,
                    **({"data": data} if data else {}),
                    **({"only_if_off": bool(only_if_off)} if isinstance(only_if_off, bool) else {}),
                }
            )
            seen_entity_ids.add(entity_id)

        return normalized

    @staticmethod
    def _action_supports_only_if_off(entity_id: str, service: str) -> bool:
        """Return True when one action target supports the only-if-off guard."""
        return entity_id.startswith("light.") and service == "turn_on"

    def _extract_only_if_off_choose_action(
        self,
        raw_action: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        """Extract one Topomation choose wrapper that guards a light turn_on action."""
        choose_entries = raw_action.get("choose")
        if not isinstance(choose_entries, list) or len(choose_entries) != 1:
            return None
        choose_entry = choose_entries[0]
        if not isinstance(choose_entry, Mapping):
            return None
        conditions = choose_entry.get("conditions")
        sequence = choose_entry.get("sequence")
        if not isinstance(conditions, list) or len(conditions) != 1:
            return None
        if not isinstance(sequence, list) or len(sequence) != 1:
            return None
        condition = conditions[0]
        action_step = sequence[0]
        if not isinstance(condition, Mapping) or not isinstance(action_step, Mapping):
            return None
        if (
            condition.get("condition") != "state"
            or condition.get("state") != "off"
            or not isinstance(condition.get("entity_id"), str)
        ):
            return None
        parsed_actions = self._extract_actions({"actions": [action_step]})
        if len(parsed_actions) != 1:
            return None
        extracted = dict(parsed_actions[0])
        entity_id = str(extracted.get("entity_id", "")).strip()
        service = str(extracted.get("service", "")).strip()
        if entity_id != str(condition.get("entity_id")).strip():
            return None
        if not self._action_supports_only_if_off(entity_id, service):
            return None
        extracted["only_if_off"] = True
        return extracted

    def _normalize_action_data(self, raw_data: Any) -> dict[str, Any] | None:
        """Normalize managed action data payload for service call compatibility."""
        if not isinstance(raw_data, Mapping):
            return None

        action_data: dict[str, Any] = {}
        brightness_raw = raw_data.get("brightness_pct")
        if brightness_raw is not None:
            try:
                numeric = float(brightness_raw)
            except (TypeError, ValueError):
                numeric = 0.0
            if numeric > 0:
                action_data["brightness_pct"] = max(1, min(100, round(numeric)))

        for key, value in raw_data.items():
            if key in {"entity_id", "brightness_pct"}:
                continue
            if value is not None:
                action_data[str(key)] = value

        return action_data or None

    def _has_sun_dark_condition(self, raw_config: Mapping[str, Any]) -> bool:
        """Return True when automation config has sun below_horizon condition."""
        root = raw_config.get("conditions", raw_config.get("condition"))
        stack: list[Any] = list(root) if isinstance(root, list) else ([root] if root else [])
        while stack:
            condition = stack.pop()
            if not isinstance(condition, Mapping):
                continue
            if (
                condition.get("condition") == "state"
                and condition.get("entity_id") == "sun.sun"
                and condition.get("state") == "below_horizon"
            ):
                return True
            nested = condition.get("conditions")
            if isinstance(nested, list):
                stack.extend(nested)
        return False

    def _is_automation_enabled(self, entity_id: str) -> bool:
        """Return True when automation entity state is enabled."""
        state = self.hass.states.get(entity_id)
        if state is None:
            return True
        return state.state != "off"

    async def _resolve_created_entity_id(
        self,
        automation_id: str,
        *,
        max_attempts: int,
        wait_seconds: float,
    ) -> str | None:
        """Resolve automation entity_id after create/reload races settle."""
        entity_registry = er.async_get(self.hass)
        for attempt in range(max_attempts):
            entity_id = entity_registry.async_get_entity_id(
                AUTOMATION_DOMAIN, AUTOMATION_DOMAIN, automation_id
            )
            if isinstance(entity_id, str) and entity_id:
                return entity_id

            component = self.hass.data.get(AUTOMATION_DATA_COMPONENT)
            entities = getattr(component, "entities", []) if component else []
            for automation_entity in entities:
                if getattr(automation_entity, "unique_id", None) != automation_id:
                    continue
                candidate = getattr(automation_entity, "entity_id", None)
                if isinstance(candidate, str) and candidate:
                    return candidate

            if attempt < max_attempts - 1:
                await asyncio.sleep(wait_seconds)
        return None

    def _apply_topomation_grouping(
        self,
        entity_id: str,
        trigger_type: ActionTriggerType,
        *,
        area_id: str | None = None,
        icon: str | None = None,
    ) -> bool:
        """Apply area, label, and category to an automation entity (matches UI Save dialog)."""
        _ = trigger_type
        entity_registry = er.async_get(self.hass)
        entry = entity_registry.async_get(entity_id)
        if entry is None:
            return False
        labels = set(entry.labels or ())
        legacy_rule_label_ids = self._label_ids_by_name(_LEGACY_TOPOMATION_RULE_LABEL_NAMES)
        labels.difference_update(legacy_rule_label_ids)
        primary_label = self._ensure_label(_TOPOMATION_LABEL_NAME)
        if primary_label:
            labels.add(primary_label)
        categories = dict(entry.categories or {})
        category_id = self._ensure_automation_category(_TOPOMATION_CATEGORY_NAME)
        if category_id is not None:
            categories["automation"] = category_id
        update_kwargs: dict[str, Any] = {
            "labels": labels,
            "categories": categories,
        }
        if area_id is not None:
            update_kwargs["area_id"] = area_id
        if icon is not None:
            update_kwargs["icon"] = icon
        existing_labels = set(entry.labels or ())
        existing_categories = dict(entry.categories or {})
        existing_area_id = getattr(entry, "area_id", None)
        existing_icon = getattr(entry, "icon", None)
        if (
            existing_labels == set(update_kwargs["labels"])
            and existing_categories == cast(dict[str, Any], update_kwargs["categories"])
            and (area_id is None or existing_area_id == area_id)
            and (icon is None or existing_icon == icon)
        ):
            return False
        try:
            entity_registry.async_update_entity(entity_id, **update_kwargs)
            return True
        except Exception:
            if "icon" in update_kwargs:
                fallback_kwargs = dict(update_kwargs)
                fallback_kwargs.pop("icon", None)
                try:
                    entity_registry.async_update_entity(entity_id, **fallback_kwargs)
                    return True
                except Exception:
                    _LOGGER.debug(
                        "Failed fallback Topomation grouping update without icon for %s",
                        entity_id,
                        exc_info=True,
                    )
            _LOGGER.debug(
                "Failed to apply Topomation area/labels/categories for %s",
                entity_id,
                exc_info=True,
            )
            return False

    def _label_ids_by_name(self, names: frozenset[str]) -> set[str]:
        """Return existing label ids for the given display names without creating labels."""
        label_registry = lr.async_get(self.hass)
        label_ids: set[str] = set()
        for name in names:
            existing = label_registry.async_get_label_by_name(name)
            if existing is not None:
                label_ids.add(existing.label_id)
        return label_ids

    def _ensure_label(self, name: str) -> str | None:
        """Create label if needed and return label_id."""
        label_registry = lr.async_get(self.hass)
        existing = label_registry.async_get_label_by_name(name)
        if existing is not None:
            if existing.name != name:
                try:
                    existing = label_registry.async_update(existing.label_id, name=name)
                except Exception:
                    _LOGGER.debug("Failed to rename label %s", existing.label_id, exc_info=True)
            return existing.label_id
        try:
            created = label_registry.async_create(name=name)
            return created.label_id
        except ValueError:
            existing_after = label_registry.async_get_label_by_name(name)
            return existing_after.label_id if existing_after else None
        except Exception:
            _LOGGER.debug("Failed to ensure label %s", name, exc_info=True)
            return None

    def _ensure_automation_category(self, name: str) -> str | None:
        """Create automation category if needed and return category_id."""
        category_registry = cr.async_get(self.hass)
        for entry in category_registry.async_list_categories(scope="automation"):
            if entry.name == name:
                return entry.category_id
            if entry.name.lower() == name.lower():
                try:
                    updated = category_registry.async_update(
                        scope="automation",
                        category_id=entry.category_id,
                        name=name,
                        icon="mdi:home-automation",
                    )
                    return updated.category_id
                except Exception:
                    _LOGGER.debug(
                        "Failed to rename automation category %s",
                        entry.category_id,
                        exc_info=True,
                    )
                    return entry.category_id
        try:
            created = category_registry.async_create(
                scope="automation", name=name, icon="mdi:home-automation"
            )
            return created.category_id
        except ValueError:
            for entry in category_registry.async_list_categories(scope="automation"):
                if entry.name == name:
                    return entry.category_id
            return None
        except Exception:
            _LOGGER.debug("Failed to ensure automation category %s", name, exc_info=True)
            return None

    def _config_id_for_entity_id(self, entity_id: str) -> str:
        """Resolve automation config id from entity id when available."""
        component = self.hass.data.get(AUTOMATION_DATA_COMPONENT)
        entities = getattr(component, "entities", []) if component else []
        for automation_entity in entities:
            if getattr(automation_entity, "entity_id", None) != entity_id:
                continue
            raw_config = getattr(automation_entity, "raw_config", None)
            unique_id = getattr(automation_entity, "unique_id", None)
            if isinstance(raw_config, Mapping):
                config_id = raw_config.get(CONF_ID)
                if isinstance(config_id, str) and config_id:
                    return config_id
            if isinstance(unique_id, str) and unique_id:
                return unique_id
        entry = er.async_get(self.hass).async_get(entity_id)
        if entry is not None and entry.unique_id:
            return str(entry.unique_id)
        return ""
