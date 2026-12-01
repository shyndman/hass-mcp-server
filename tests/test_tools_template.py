"""Tests for template entity CRUD tools."""

import json
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.data_entry_flow import FlowResultType

from custom_components.mcp_server_http_transport.const import DOMAIN
from custom_components.mcp_server_http_transport.http import MCPEndpointView, ValidatedToken
from custom_components.mcp_server_http_transport.tools.template import (
    create_template_entity,
    delete_template_entity,
    get_template_entity,
    list_template_entities,
    update_template_entity,
)


def _make_entry(entry_id: str, name: str, template_type: str, **fields) -> Mock:
    """Create a mock template config entry."""
    entry = Mock()
    entry.entry_id = entry_id
    entry.domain = "template"
    entry.title = name
    entry.options = {"name": name, "template_type": template_type, **fields}
    return entry


def _make_hass(*, template_rendering: bool = True) -> Mock:
    """Create a mock hass with config-entries flow plumbing."""
    hass = Mock()
    hass.data = {DOMAIN: {"template_rendering": template_rendering}}
    hass.async_block_till_done = AsyncMock()
    hass.config_entries = Mock()
    hass.config_entries.flow = Mock()
    hass.config_entries.flow.async_init = AsyncMock()
    hass.config_entries.flow.async_configure = AsyncMock()
    hass.config_entries.options = Mock()
    hass.config_entries.options.async_init = AsyncMock()
    hass.config_entries.options.async_configure = AsyncMock()
    hass.config_entries.async_entries = Mock(return_value=[])
    hass.config_entries.async_get_entry = Mock(return_value=None)
    hass.config_entries.async_remove = AsyncMock()
    return hass


class TestCreateTemplateEntity:
    """Tests for create_template_entity."""

    async def test_create_refused_when_template_rendering_disabled(self):
        """Creation is refused with isError when template_rendering is off."""
        hass = _make_hass(template_rendering=False)

        result = await create_template_entity(
            hass,
            {"template_type": "sensor", "config": {"name": "My Temp", "state": "{{ 1 }}"}},
        )

        assert result["isError"] is True
        assert "Template rendering is disabled" in result["content"][0]["text"]
        hass.config_entries.flow.async_init.assert_not_called()

    async def test_create_success_returns_entity_id(self):
        """Drives menu -> form -> create and returns the resolved entity_id."""
        hass = _make_hass()
        created = Mock(entry_id="ce1", title="My Temp")
        hass.config_entries.flow.async_init.return_value = {
            "type": FlowResultType.MENU,
            "flow_id": "f1",
        }
        hass.config_entries.flow.async_configure.side_effect = [
            {"type": FlowResultType.FORM, "flow_id": "f1", "step_id": "sensor"},
            {"type": FlowResultType.CREATE_ENTRY, "result": created},
        ]

        reg = Mock()
        with (
            patch(
                "homeassistant.helpers.entity_registry.async_get",
                return_value=reg,
            ),
            patch(
                "homeassistant.helpers.entity_registry.async_entries_for_config_entry",
                return_value=[Mock(entity_id="sensor.my_temp")],
            ),
        ):
            result = await create_template_entity(
                hass,
                {
                    "template_type": "sensor",
                    "config": {"name": "My Temp", "state": "{{ 1 }}"},
                },
            )

        assert "isError" not in result
        first, second = hass.config_entries.flow.async_configure.call_args_list
        assert first.args[1] == {"next_step_id": "sensor"}
        assert second.args[1] == {"name": "My Temp", "state": "{{ 1 }}"}
        text = result["content"][0]["text"]
        assert "sensor.my_temp" in text
        assert "ce1" in text

    async def test_create_unknown_type_skips_flow(self):
        """Unknown template type is rejected with isError before any flow call."""
        hass = _make_hass()

        result = await create_template_entity(
            hass, {"template_type": "frobnicate", "config": {"name": "x"}}
        )

        assert result["isError"] is True
        text = result["content"][0]["text"]
        assert "Unknown template type" in text
        assert "sensor" in text
        hass.config_entries.flow.async_init.assert_not_called()

    async def test_create_validation_error_reports_form_errors(self):
        """A FORM result on final configure surfaces validation errors with isError."""
        hass = _make_hass()
        hass.config_entries.flow.async_init.return_value = {
            "type": FlowResultType.MENU,
            "flow_id": "f1",
        }
        hass.config_entries.flow.async_configure.side_effect = [
            {"type": FlowResultType.FORM, "flow_id": "f1", "step_id": "sensor"},
            {"type": FlowResultType.FORM, "errors": {"state": "invalid_template"}},
        ]

        result = await create_template_entity(
            hass, {"template_type": "sensor", "config": {"name": "Bad"}}
        )

        assert result["isError"] is True
        text = result["content"][0]["text"]
        assert "Invalid template config" in text
        assert "invalid_template" in text

    async def test_create_with_category_writes_helpers_scope(self):
        """Category name is resolved via upstream categories helper under the 'helpers' scope."""
        hass = _make_hass()
        created = Mock(entry_id="ce1", title="My Temp")
        hass.config_entries.flow.async_init.return_value = {
            "type": FlowResultType.MENU,
            "flow_id": "f1",
        }
        hass.config_entries.flow.async_configure.side_effect = [
            {"type": FlowResultType.FORM, "flow_id": "f1", "step_id": "sensor"},
            {"type": FlowResultType.CREATE_ENTRY, "result": created},
        ]

        cat = Mock(category_id="c1")
        cat.name = "Climate"
        cr_reg = Mock()
        cr_reg.async_get_category.return_value = None
        cr_reg.async_list_categories.return_value = [cat]

        ent_entry = Mock(
            entity_id="sensor.my_temp",
            domain="sensor",
            platform="template",
            categories={},
        )
        ent_reg = Mock()
        ent_reg.async_get.return_value = ent_entry

        with (
            patch(
                "custom_components.mcp_server_http_transport.tools.categories.cr.async_get",
                return_value=cr_reg,
            ),
            patch(
                "custom_components.mcp_server_http_transport.tools.categories.async_get_integration",
                new=AsyncMock(return_value=Mock(integration_type="helper")),
            ),
            patch(
                "homeassistant.helpers.entity_registry.async_get",
                return_value=ent_reg,
            ),
            patch(
                "homeassistant.helpers.entity_registry.async_entries_for_config_entry",
                return_value=[ent_entry],
            ),
        ):
            result = await create_template_entity(
                hass,
                {
                    "template_type": "sensor",
                    "config": {"name": "My Temp", "state": "{{ 1 }}"},
                    "category": "Climate",
                },
            )

        assert "isError" not in result
        _, kwargs = ent_reg.async_update_entity.call_args
        assert kwargs["categories"] == {"helpers": "c1"}
        assert "with category 'Climate' (c1)" in result["content"][0]["text"]


class TestListTemplateEntities:
    """Tests for list_template_entities."""

    async def test_filter_by_template_type_even_when_rendering_disabled(self):
        """The template_type filter returns matching entries even with template_rendering off."""
        hass = _make_hass(template_rendering=False)
        hass.config_entries.async_entries.return_value = [
            _make_entry("ce1", "Temp", "sensor"),
            _make_entry("ce2", "Door", "binary_sensor"),
        ]

        with (
            patch("homeassistant.helpers.entity_registry.async_get", return_value=Mock()),
            patch(
                "homeassistant.helpers.entity_registry.async_entries_for_config_entry",
                return_value=[],
            ),
        ):
            result = await list_template_entities(hass, {"template_type": "binary_sensor"})

        assert "isError" not in result
        body = json.loads(result["content"][0]["text"])
        assert len(body) == 1
        assert body[0]["entry_id"] == "ce2"
        assert body[0]["template_type"] == "binary_sensor"


class TestGetTemplateEntity:
    """Tests for get_template_entity."""

    async def test_get_returns_options_even_when_rendering_disabled(self):
        """get returns the stored options for a template entity."""
        hass = _make_hass(template_rendering=False)
        entry = _make_entry("ce1", "Temp", "sensor", state="{{ 1 }}")
        hass.config_entries.async_get_entry.return_value = entry

        reg = Mock()
        reg.async_get.return_value = Mock(config_entry_id="ce1")
        with patch("homeassistant.helpers.entity_registry.async_get", return_value=reg):
            result = await get_template_entity(hass, {"entity_id": "sensor.temp"})

        assert "isError" not in result
        body = json.loads(result["content"][0]["text"])
        assert body["entry_id"] == "ce1"
        assert body["template_type"] == "sensor"
        assert body["options"]["state"] == "{{ 1 }}"

    async def test_get_non_template_entity_errors(self):
        """Resolving an entity backed by a non-template entry returns isError."""
        hass = _make_hass()
        hass.config_entries.async_get_entry.return_value = Mock(domain="zha")

        reg = Mock()
        reg.async_get.return_value = Mock(config_entry_id="other")
        with patch("homeassistant.helpers.entity_registry.async_get", return_value=reg):
            result = await get_template_entity(hass, {"entity_id": "sensor.zha_thing"})

        assert result["isError"] is True
        assert "not a template entity" in result["content"][0]["text"]


class TestUpdateTemplateEntity:
    """Tests for update_template_entity."""

    async def test_update_refused_when_template_rendering_disabled(self):
        """Updating is refused with isError when template_rendering is off."""
        hass = _make_hass(template_rendering=False)

        result = await update_template_entity(
            hass, {"entity_id": "sensor.temp", "config": {"state": "{{ 2 }}"}}
        )

        assert result["isError"] is True
        assert "Template rendering is disabled" in result["content"][0]["text"]
        hass.config_entries.options.async_init.assert_not_called()

    async def test_update_drives_options_flow(self):
        """Update opens the options flow and configures it with the new config."""
        hass = _make_hass()
        entry = _make_entry("ce1", "Temp", "sensor")
        hass.config_entries.async_get_entry.return_value = entry
        hass.config_entries.options.async_init.return_value = {
            "type": FlowResultType.FORM,
            "flow_id": "o1",
        }
        hass.config_entries.options.async_configure.return_value = {
            "type": FlowResultType.CREATE_ENTRY,
            "result": entry,
        }

        reg = Mock()
        reg.async_get.return_value = Mock(config_entry_id="ce1")
        with patch("homeassistant.helpers.entity_registry.async_get", return_value=reg):
            result = await update_template_entity(
                hass, {"entity_id": "sensor.temp", "config": {"state": "{{ 2 }}"}}
            )

        assert "isError" not in result
        hass.config_entries.options.async_init.assert_called_once_with("ce1")
        _, args = hass.config_entries.options.async_configure.call_args.args
        assert args == {"state": "{{ 2 }}"}
        assert "Successfully updated template entity" in result["content"][0]["text"]

    async def test_update_clears_category_when_null(self):
        """Passing category=None clears the helpers-scope category."""
        hass = _make_hass()
        entry = _make_entry("ce1", "Temp", "sensor")
        hass.config_entries.async_get_entry.return_value = entry
        hass.config_entries.options.async_init.return_value = {
            "type": FlowResultType.FORM,
            "flow_id": "o1",
        }
        hass.config_entries.options.async_configure.return_value = {
            "type": FlowResultType.CREATE_ENTRY,
            "result": entry,
        }

        ent_entry = Mock(
            entity_id="sensor.temp",
            config_entry_id="ce1",
            domain="sensor",
            platform="template",
            categories={"helpers": "c1"},
        )
        ent_reg = Mock()
        ent_reg.async_get.return_value = ent_entry

        with (
            patch(
                "custom_components.mcp_server_http_transport.tools.categories.async_get_integration",
                new=AsyncMock(return_value=Mock(integration_type="helper")),
            ),
            patch("homeassistant.helpers.entity_registry.async_get", return_value=ent_reg),
        ):
            result = await update_template_entity(
                hass,
                {
                    "entity_id": "sensor.temp",
                    "config": {"state": "{{ 2 }}"},
                    "category": None,
                },
            )

        assert "isError" not in result
        _, kwargs = ent_reg.async_update_entity.call_args
        assert kwargs["categories"] == {}
        assert "no category" in result["content"][0]["text"]

    async def test_update_rejects_immutable_keys(self):
        """name/template_type in config are rejected with isError before driving the flow."""
        hass = _make_hass()

        result = await update_template_entity(
            hass, {"entity_id": "sensor.temp", "config": {"name": "New", "state": "{{ 2 }}"}}
        )

        assert result["isError"] is True
        text = result["content"][0]["text"]
        assert "Cannot change name" in text
        hass.config_entries.options.async_init.assert_not_called()


class TestDeleteTemplateEntity:
    """Tests for delete_template_entity."""

    async def test_delete_removes_config_entry_even_when_rendering_disabled(self):
        """Delete resolves the entity and removes its config entry."""
        hass = _make_hass(template_rendering=False)
        entry = _make_entry("ce1", "Temp", "sensor")
        hass.config_entries.async_get_entry.return_value = entry

        reg = Mock()
        reg.async_get.return_value = Mock(config_entry_id="ce1")
        with patch("homeassistant.helpers.entity_registry.async_get", return_value=reg):
            result = await delete_template_entity(hass, {"entity_id": "sensor.temp"})

        assert "isError" not in result
        hass.config_entries.async_remove.assert_called_once_with("ce1")
        assert "Successfully deleted template entity" in result["content"][0]["text"]


class TestTemplateToolsViaHTTP:
    """Integration-style tests for template tool visibility in tools/list."""

    def _make_view(self, *, template_rendering: bool) -> MCPEndpointView:
        hass = Mock()
        hass.data = {DOMAIN: {"entry_id": Mock(), "template_rendering": template_rendering}}
        hass.states = Mock()
        hass.services = Mock()
        hass.auth.async_get_user = AsyncMock(
            return_value=Mock(id="user123", is_active=True, is_admin=True)
        )
        return MCPEndpointView(hass)

    def _make_request(self, method: str, params: dict, request_id: int = 1) -> Mock:
        request = Mock()
        request.headers = {"Authorization": "Bearer valid_token"}
        request.json = AsyncMock(
            return_value={
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
                "params": params,
            }
        )
        return request

    async def test_all_template_tools_listed_when_template_rendering_enabled(self):
        """All five template tools appear in tools/list when template_rendering is on."""
        view = self._make_view(template_rendering=True)
        request = self._make_request("tools/list", {})
        token = ValidatedToken(sub="user123", auth_method="native")

        with patch.object(view, "_validate_token", return_value=token):
            response = await view.post(request)

        assert response.status == 200
        body = json.loads(response.body)
        tool_names = {t["name"] for t in body["result"]["tools"]}
        assert {
            "create_template_entity",
            "list_template_entities",
            "get_template_entity",
            "update_template_entity",
            "delete_template_entity",
        } <= tool_names

    async def test_write_template_tools_hidden_when_template_rendering_disabled(self):
        """Only list/get/delete appear when template_rendering is off."""
        view = self._make_view(template_rendering=False)
        request = self._make_request("tools/list", {})
        token = ValidatedToken(sub="user123", auth_method="native")

        with patch.object(view, "_validate_token", return_value=token):
            response = await view.post(request)

        assert response.status == 200
        body = json.loads(response.body)
        tool_names = {t["name"] for t in body["result"]["tools"]}
        assert {
            "list_template_entities",
            "get_template_entity",
            "delete_template_entity",
        } <= tool_names
        assert "create_template_entity" not in tool_names
        assert "update_template_entity" not in tool_names
