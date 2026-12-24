from abc import ABC
from typing import ClassVar


class AdapterError(RuntimeError):
    """Base exception for adapter failures."""


class AdapterNotConfiguredError(AdapterError):
    """Raised when a real adapter implementation has not been configured."""


class VersionedAdapter(ABC):
    contract_version: ClassVar[str]
