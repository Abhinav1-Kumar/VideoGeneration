class CoreError(Exception):
    """Base class for errors the core reports to interfaces."""


class NotFound(CoreError):
    pass


class PermissionDenied(CoreError):
    pass


class InvalidState(CoreError):
    """The command is not allowed in the current state (e.g. approving a review that isn't open)."""


class ValidationFailed(CoreError):
    pass
