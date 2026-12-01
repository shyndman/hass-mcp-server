"""Template entity CRUD tools (config-entry template helpers, state-based)."""

import logging
from typing import Any

from homeassistant.config_entries import SOURCE_USER, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er

from ..const import DOMAIN
from . import (
    ANNOTATION_DESTRUCTIVE,
    ANNOTATION_IDEMPOTENT,
    ANNOTATION_NON_IDEMPOTENT,
    ANNOTATION_READ_ONLY,
    dumps,
    error_result,
    register_tool,
)
from .categories import CATEGORY_PROPERTY, async_assign_category

_LOGGER = logging.getLogger(__name__)

_DOMAIN = "template"
_TEMPLATE_RENDERING_OPTION = "template_rendering"
_IMMUTABLE_CONFIG_FIELDS = frozenset({"name", "template_type"})
_DISABLED_NOTE = (
    'Disabled by default: it must be enabled with "Enable template rendering" in the '
    "integration options"
)

# Mirrors TEMPLATE_TYPES in homeassistant/components/template/config_flow.py.
# Kept local (like helpers.HELPER_DOMAINS) instead of importing core's private list.
TEMPLATE_TYPES = frozenset(
    {
        "alarm_control_panel",
        "binary_sensor",
        "button",
        "cover",
        "device_tracker",
        "event",
        "fan",
        "image",
        "light",
        "lock",
        "number",
        "select",
        "sensor",
        "switch",
        "update",
        "vacuum",
        "weather",
    }
)


def _text(text: str) -> dict[str, Any]:
    """Wrap text in the MCP tool content envelope."""
    return {"content": [{"type": "text", "text": text}]}


def _template_rendering_enabled(hass: HomeAssistant) -> bool:
    """Return True when the template rendering option is enabled."""
    return bool(hass.data.get(DOMAIN, {}).get(_TEMPLATE_RENDERING_OPTION, False))


def _template_rendering_disabled() -> dict[str, Any]:
    """Build the refusal response when template rendering is disabled."""
    return error_result(
        "Template rendering is disabled. Enable it in the MCP Server integration "
        "settings: Settings → Devices & Services → MCP Server → Configure → "
        "Enable template rendering."
    )


def _resolve_template_entry(hass: HomeAssistant, entity_id: str) -> ConfigEntry:
    """Resolve an entity_id to its template config entry, or raise."""
    reg = er.async_get(hass)
    entry = reg.async_get(entity_id)
    if entry is None:
        raise ValueError(f"Entity '{entity_id}' not found in entity registry")

    if entry.config_entry_id is None:
        raise ValueError(f"'{entity_id}' is not backed by a config entry")

    ce = hass.config_entries.async_get_entry(entry.config_entry_id)
    if ce is None or ce.domain != _DOMAIN:
        raise ValueError(f"'{entity_id}' is not a template entity")

    return ce


def _entity_id_for_entry(hass: HomeAssistant, entry_id: str) -> str | None:
    """Return the single entity_id produced by a template config entry, if registered."""
    entries = er.async_entries_for_config_entry(er.async_get(hass), entry_id)
    return entries[0].entity_id if entries else None


async def _apply_created_category(
    hass: HomeAssistant, entity_id: str | None, category: str | None
) -> str:
    """Assign an optional category after entity creation, returning a response suffix."""
    if not category:
        return ""

    if entity_id is None:
        _LOGGER.warning("Template entity not registered yet; skipping category '%s'", category)
        return ", but its entity is not registered yet; category not applied"

    try:
        outcome = await async_assign_category(hass, entity_id, category)
        _LOGGER.info("Assigned template entity %s to %s", entity_id, outcome)
        return f", with {outcome}"
    except Exception as err:
        _LOGGER.warning("Could not assign category '%s' to %s: %s", category, entity_id, err)
        return f", but the category could not be set: {err}"


async def _run_create_flow(
    hass: HomeAssistant, template_type: str, config: dict[str, Any]
) -> tuple[ConfigEntry | None, dict[str, Any] | None]:
    """Drive the template config-entry flow, returning (entry, None) or (None, error_result)."""
    result = await hass.config_entries.flow.async_init(_DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": template_type}
    )
    if result["type"] is not FlowResultType.FORM:
        reason = result.get("reason", result["type"])
        _LOGGER.warning("Template flow failed to open form for %s: %s", template_type, reason)
        return None, error_result(f"Could not start template flow: {reason}")

    result = await hass.config_entries.flow.async_configure(result["flow_id"], config)
    if result["type"] is FlowResultType.FORM:
        errors = result.get("errors")
        _LOGGER.warning("Template config validation failed for %s: %s", template_type, errors)
        return None, error_result(f"Invalid template config: {errors}")

    if result["type"] is not FlowResultType.CREATE_ENTRY:
        reason = result.get("reason")
        _LOGGER.warning("Template creation aborted for %s: %s", template_type, reason)
        return None, error_result(f"Template creation aborted: {reason}")

    return result["result"], None


@register_tool(
    name="create_template_entity",
    description=(
        "Create a state-based template entity via Home Assistant's UI config-entry helper flow. "
        "Supported types: alarm_control_panel, binary_sensor, button, cover, device_tracker, "
        "event, fan, image, light, lock, number, select, sensor, switch, update, vacuum, weather. "
        "Trigger-based templates are not supported here (use the YAML config-file tools). "
        f"{_DISABLED_NOTE}"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "template_type": {
                "type": "string",
                "description": (
                    "The template platform to create, e.g. 'sensor', 'binary_sensor', 'switch'"
                ),
            },
            "config": {
                "type": "object",
                "description": (
                    "Template configuration. Must include 'name' plus the fields for the chosen "
                    "type, e.g. sensor needs 'state'; switch needs 'turn_on'/'turn_off'; number "
                    "needs 'state','min','max','step','set_value'. Do NOT include 'template_type'"
                ),
            },
            "category": CATEGORY_PROPERTY,
        },
        "required": ["template_type", "config"],
    },
    annotations=ANNOTATION_NON_IDEMPOTENT,
)
async def create_template_entity(hass: HomeAssistant, arguments: dict[str, Any]) -> dict[str, Any]:
    """Create a template entity by driving the config-entry flow."""
    if not _template_rendering_enabled(hass):
        _LOGGER.warning("Refused create_template_entity: template rendering is disabled")
        return _template_rendering_disabled()

    template_type = arguments["template_type"]
    if template_type not in TEMPLATE_TYPES:
        _LOGGER.warning("Refused create_template_entity: unknown type '%s'", template_type)
        return error_result(
            f"Unknown template type '{template_type}'. "
            f"Supported: {', '.join(sorted(TEMPLATE_TYPES))}"
        )

    _LOGGER.info("Creating %s template entity", template_type)

    try:
        entry, error = await _run_create_flow(hass, template_type, arguments["config"])
        if error is not None:
            return error

        await hass.async_block_till_done()
        entity_id = _entity_id_for_entry(hass, entry.entry_id)

        suffix = await _apply_created_category(hass, entity_id, arguments.get("category"))
        _LOGGER.info(
            "Created %s template entity %s (entry %s)",
            template_type,
            entity_id or entry.title,
            entry.entry_id,
        )
        return _text(
            f"Successfully created {template_type} template entity "
            f"'{entity_id or entry.title}' (entry {entry.entry_id}){suffix}"
        )
    except Exception as err:
        _LOGGER.warning("Error creating %s template entity: %s", template_type, err)
        return error_result(f"Error creating template entity: {err}")


@register_tool(
    name="list_template_entities",
    description=(
        "List all state-based template entities created via the UI config-entry helper flow, "
        "optionally filtered by template type"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "template_type": {
                "type": "string",
                "description": (
                    "Filter by template type, e.g. 'sensor' or 'binary_sensor'. "
                    "Omit to list all types"
                ),
            }
        },
    },
    annotations=ANNOTATION_READ_ONLY,
)
async def list_template_entities(hass: HomeAssistant, arguments: dict[str, Any]) -> dict[str, Any]:
    """List template config entries."""
    try:
        type_filter = arguments.get("template_type")
        entities: list[dict[str, Any]] = []

        for entry in hass.config_entries.async_entries(_DOMAIN):
            ttype = entry.options.get("template_type")
            if type_filter and ttype != type_filter:
                continue

            entities.append(
                {
                    "entry_id": entry.entry_id,
                    "entity_id": _entity_id_for_entry(hass, entry.entry_id),
                    "name": entry.title,
                    "template_type": ttype,
                    "options": dict(entry.options),
                }
            )

        _LOGGER.debug(
            "Listed %d template entities (template_type=%s)", len(entities), type_filter or "all"
        )
        return _text(dumps(entities))
    except Exception as err:
        _LOGGER.warning("Error listing template entities: %s", err)
        return error_result(f"Error listing template entities: {err}")


@register_tool(
    name="get_template_entity",
    description="Get the stored configuration of a template entity by its entity ID",
    input_schema={
        "type": "object",
        "properties": {
            "entity_id": {
                "type": "string",
                "description": "The template entity ID (e.g., sensor.my_template)",
            }
        },
        "required": ["entity_id"],
    },
    annotations=ANNOTATION_READ_ONLY,
)
async def get_template_entity(hass: HomeAssistant, arguments: dict[str, Any]) -> dict[str, Any]:
    """Get a template entity's stored config."""
    entity_id = arguments["entity_id"]

    try:
        entry = _resolve_template_entry(hass, entity_id)
        _LOGGER.debug("Loaded template entity config for %s (entry %s)", entity_id, entry.entry_id)
        return _text(
            dumps(
                {
                    "entry_id": entry.entry_id,
                    "entity_id": entity_id,
                    "name": entry.title,
                    "template_type": entry.options.get("template_type"),
                    "options": dict(entry.options),
                }
            )
        )
    except Exception as err:
        _LOGGER.debug("Failed to get template entity %s: %s", entity_id, err)
        return error_result(f"Error getting template entity: {err}")


@register_tool(
    name="update_template_entity",
    description=(
        "Update an existing template entity by its entity ID. "
        "Changes the template fields only; 'name' and 'template_type' are immutable here. "
        f"{_DISABLED_NOTE}"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "entity_id": {
                "type": "string",
                "description": "The template entity ID (e.g., sensor.my_template)",
            },
            "config": {
                "type": "object",
                "description": (
                    "Updated template fields (all of them, not just changed ones). "
                    "Do NOT include 'name' or 'template_type' — those are immutable here"
                ),
            },
            "category": {
                "type": ["string", "null"],
                "description": (
                    "Category to assign this entity to, by category_id or name "
                    "(see list_categories); a name that does not exist creates a new category. "
                    "Pass null or an empty string to remove the category"
                ),
            },
        },
        "required": ["entity_id", "config"],
    },
    annotations=ANNOTATION_IDEMPOTENT,
)
async def update_template_entity(hass: HomeAssistant, arguments: dict[str, Any]) -> dict[str, Any]:
    """Update a template entity by driving its options flow."""
    if not _template_rendering_enabled(hass):
        _LOGGER.warning("Refused update_template_entity: template rendering is disabled")
        return _template_rendering_disabled()

    config = arguments["config"]
    immutable = _IMMUTABLE_CONFIG_FIELDS & config.keys()
    if immutable:
        _LOGGER.warning("Refused update_template_entity: immutable fields %s", sorted(immutable))
        return error_result(
            f"Cannot change {', '.join(sorted(immutable))} via update_template_entity; "
            "these are fixed at creation. Remove them from config."
        )

    entity_id = arguments["entity_id"]
    _LOGGER.info("Updating template entity %s", entity_id)

    try:
        entry = _resolve_template_entry(hass, entity_id)

        result = await hass.config_entries.options.async_init(entry.entry_id)
        if result["type"] is not FlowResultType.FORM:
            reason = result.get("reason", result["type"])
            _LOGGER.warning("Options flow failed to open for %s: %s", entity_id, reason)
            return error_result(f"Could not open options flow: {reason}")

        result = await hass.config_entries.options.async_configure(result["flow_id"], config)
        if result["type"] is FlowResultType.FORM:
            errors = result.get("errors")
            _LOGGER.warning("Template update validation failed for %s: %s", entity_id, errors)
            return error_result(f"Invalid template config: {errors}")

        if result["type"] is not FlowResultType.CREATE_ENTRY:
            reason = result.get("reason")
            _LOGGER.warning("Template update aborted for %s: %s", entity_id, reason)
            return error_result(f"Template update aborted: {reason}")

        await hass.async_block_till_done()

        suffix = ""
        if "category" in arguments:
            outcome = await async_assign_category(hass, entity_id, arguments.get("category"))
            suffix = f", with {outcome}"

        _LOGGER.info("Updated template entity %s (entry %s)%s", entity_id, entry.entry_id, suffix)
        return _text(f"Successfully updated template entity{suffix}")
    except Exception as err:
        _LOGGER.warning("Error updating template entity %s: %s", entity_id, err)
        return error_result(f"Error updating template entity: {err}")


@register_tool(
    name="delete_template_entity",
    description="Delete a template entity from Home Assistant by its entity ID",
    input_schema={
        "type": "object",
        "properties": {
            "entity_id": {
                "type": "string",
                "description": "The template entity ID (e.g., sensor.my_template)",
            }
        },
        "required": ["entity_id"],
    },
    annotations=ANNOTATION_DESTRUCTIVE,
)
async def delete_template_entity(hass: HomeAssistant, arguments: dict[str, Any]) -> dict[str, Any]:
    """Delete a template entity by removing its config entry."""
    entity_id = arguments["entity_id"]
    _LOGGER.info("Deleting template entity %s", entity_id)

    try:
        entry = _resolve_template_entry(hass, entity_id)
        await hass.config_entries.async_remove(entry.entry_id)
        _LOGGER.info("Deleted template entity %s (entry %s)", entity_id, entry.entry_id)
        return _text("Successfully deleted template entity")
    except Exception as err:
        _LOGGER.warning("Error deleting template entity %s: %s", entity_id, err)
        return error_result(f"Error deleting template entity: {err}")
