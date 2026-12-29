# NOVA Plugin and Tool Contract

NOVA already has a manifest contract and Python registration interfaces. New extensions should use those interfaces rather than adding provider-specific logic to `core/router.py`.

## Plugin manifest

Each plugin directory contains `plugin.yaml`. The canonical manifest schema is `schemas/plugin-manifest.schema.json` (JSON Schema 2020-12). The existing required fields are:

| Field | Meaning |
|---|---|
| `name` | Human-readable name |
| `id` | Stable plugin identifier |
| `version` | Semantic version `major.minor.patch` with optional prerelease/build suffix |
| `description` | Purpose and supported operations |
| `repository` | Optional repository URI or `null` |
| `license` | License identifier/text |
| `entrypoint` | Python module and factory, `module.py:factory_name` |
| `dependencies` | Python package requirements checked during loading |
| `capabilities` | Declared capability labels for discovery/policy integration |
| `permissions` | Permission names a plugin's tools may request |
| `enabled` | Plugin's own enablement switch |

`configs/plugins.yaml` can disable a plugin even when its manifest says `enabled: true`. Both the plugin's manifest and the host policy must allow a permission before the tool can register/run.

## Tool interface

A plugin factory receives `PluginContext` from `interfaces/plugin_interface.py` and calls `context.register_tool(ToolDefinition(...))` from its `register(context)` method.

`ToolDefinition` contains:

- `id`, `plugin_id`, `description` — stable identity and discovery text.
- `handler(input_data, ToolContext)` — the handler callable.
- `permissions` — required host permission strings; registration rejects a permission not declared by the plugin manifest.
- `input_schema` and `output_schema` — optional JSON-Schema-shaped contracts. NOVA currently validates the common subset needed by tool calls: type, enum, object required/properties/additionalProperties, array items/length, string length/pattern and numeric min/max. It is not a full implementation of every JSON Schema keyword.

`core/tool_registry.py` checks permission before invoking the handler, validates input/output when schemas are supplied, logs unexpected handler exceptions and surfaces them as `ToolError`. The Planner receives tool ID, description, input schema and permissions; it must not invent tool names. Output schema is enforced by the host after handler return.

## Permission and safety rules

`configs/permissions.yaml` is default-deny. Filesystem, process, network, browser, desktop-control and repository access remain denied unless the host owner deliberately changes policy. A plugin cannot escalate its manifest permissions at registration. Plugin modules execute in the backend process and are not OS-sandboxed; only install plugins from trusted sources.

In the desktop build, a capability that is deliberately enabled with `allowed: true` and `require_confirmation: true` calls the thread-safe `PermissionBroker`. The React UI displays the tool ID, permission and policy reason, then submits an explicit allow/deny decision through the token-protected local API. The backend waits for at most 120 seconds; denial, timeout, unknown IDs and repeated decisions fail closed. Approval applies to the current operation only; it is not remembered as a permanent grant. Keep capabilities `allowed: false` unless the owner has deliberately reviewed and enabled them.

## Add a plugin

1. Create a plugin folder below one of the `plugin_dirs` in `configs/plugins.yaml`.
2. Add a manifest that satisfies `schemas/plugin-manifest.schema.json`.
3. Implement the factory named in `entrypoint`; it must return an object with `register(context)`.
4. Register tools with explicit input/output schemas and the minimum necessary permissions.
5. Add the permission to host policy only when the operation is intended to be enabled; use separate, explicit user approval for sensitive actions when an approval flow is implemented.
6. Add tests for manifest loading, input/output validation, denial, and handler errors.

Image/video generation, office-document creation, search, data analysis, 3D and desktop automation remain future adapters unless a concrete engine and its permission flow are implemented.
