"""Which Azure Log Analytics mocks were not captured live, and why.

Success payloads and the error mocks are live captures (tools/capture_log_analytics.py), sanitized.
A status class is synthetic only when the lab could not provoke it on demand; the reason is recorded
below and the coverage gate checks that every synthetic entry has one.
"""
from __future__ import annotations

#: operation -> why its success mock is synthetic (none: every operation is captured live)
SYNTHETIC_OPS: dict[str, str] = {}

#: HTTP status -> why its error mock is synthetic (absent entries were captured live)
SYNTHETIC_STATUS: dict[str, str] = {
    "429": "Azure throttling (ARM and Log Analytics) cannot be provoked on demand in a lab workspace",
}
