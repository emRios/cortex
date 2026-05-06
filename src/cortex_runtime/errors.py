from __future__ import annotations

from typing import Any


class RuntimeValidationError(Exception):
    def __init__(self, validation_report: dict[str, Any]):
        super().__init__("Runtime validation failed")
        self.validation_report = validation_report

