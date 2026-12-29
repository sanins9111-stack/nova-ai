"""Domain exceptions used by NOVA AI."""

class NovaError(Exception):
    """Base exception for expected application failures."""


class ConfigurationError(NovaError):
    """Invalid or incomplete configuration."""


class OllamaError(NovaError):
    """Ollama HTTP or response error."""


class ModelError(NovaError):
    """Model routing, loading, or inference error."""


class PluginError(NovaError):
    """Plugin manifest, dependency, or loading error."""


class ToolError(NovaError):
    """Tool lookup or execution error."""


class PermissionDenied(ToolError):
    """A required capability was not granted or approved."""
