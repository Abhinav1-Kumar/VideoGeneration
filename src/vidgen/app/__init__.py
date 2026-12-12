"""The core's public surface. Interfaces and plugins import from here (plus vidgen.config and vidgen.llm)."""

from . import dto
from .bootstrap import Core, CoreOverrides, build_core
from .errors import CoreError, InvalidState, NotFound, PermissionDenied, ValidationFailed
from .service import CoreService

__all__ = [
    "dto", "Core", "CoreOverrides", "build_core", "CoreError", "InvalidState", "NotFound", "PermissionDenied",
    "ValidationFailed", "CoreService",
]
