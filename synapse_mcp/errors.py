class SynapseError(Exception):
    """Base class of every error raised by this library."""


class ServerError(SynapseError):
    """The server refused a request. `status` is None when it could not be reached."""

    def __init__(self, status: int | None, reason: str) -> None:
        self.status = status
        self.reason = reason

        super().__init__(f"server answered {status}: {reason}" if status else reason)


class ConfigError(SynapseError):
    """The address, the token or the environment cannot be used."""
