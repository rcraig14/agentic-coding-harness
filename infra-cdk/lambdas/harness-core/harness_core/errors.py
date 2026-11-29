# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0

"""Typed errors raised by the harness core.

Each carries the API error ``code`` and HTTP ``status`` it maps to, so the API
layer can turn any of them into ``{"error": {"code", "message"}}`` without a
lookup table of its own.
"""

from .stages import Gate


class HarnessError(Exception):
    code = "INTERNAL"
    status = 500

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message

    def to_api(self) -> dict:
        return {"error": {"code": self.code, "message": self.message}}


class ValidationError(HarnessError):
    code = "VALIDATION"
    status = 400


class NotFoundError(HarnessError):
    code = "NOT_FOUND"
    status = 404


class ForbiddenError(HarnessError):
    code = "FORBIDDEN"
    status = 403


class ConflictError(HarnessError):
    """The item changed since the caller read it (version or stage mismatch)."""

    code = "CONFLICT"
    status = 409


class GateRequiredError(HarnessError):
    code = "GATE_REQUIRED"
    status = 409

    def __init__(self, message: str, gate: Gate):
        super().__init__(message)
        self.gate = gate

    def to_api(self) -> dict:
        body = super().to_api()
        body["error"]["gate"] = self.gate.value
        return body


class InvalidTransitionError(HarnessError):
    code = "INVALID_TRANSITION"
    status = 400
