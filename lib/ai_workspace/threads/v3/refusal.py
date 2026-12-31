"""How an operation says no."""

from enum import StrEnum
from typing import Any


class Code(StrEnum):
    """Why an operation was refused."""

    INDEX_UNREADABLE = "INDEX_UNREADABLE"
    UNREPRESENTABLE = "UNREPRESENTABLE"


class ThreadRefused(Exception):
    """An operation that was refused. `details` says what the caller needs to fix it."""

    def __init__(self, code: Code, **details: Any):
        super().__init__(f"{code}: {details}" if details else str(code))
        self.code = code
        self.details = details
