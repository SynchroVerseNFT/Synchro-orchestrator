from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


@dataclass
class FailureSignature:
    name: str
    fingerprint: str


def extract_failure_signature(test_output: str) -> Optional[FailureSignature]:
    """Extract a stable-ish signature for repeated-failure detection.

    This is intentionally heuristic: different stacks/frameworks emit different formats.
    Strategy:
    - Prefer a test name line (pytest, jest, gtest-ish).
    - Include top stack frame if present.
    """
    text = test_output or ""
    # pytest: "FAILED test_x.py::test_name - AssertionError"
    m = re.search(r"FAILED\s+([\w./\\-]+::[\w\[\].-]+)", text)
    name = m.group(1) if m else None

    if not name:
        # jest: "● suite name › test name"
        m2 = re.search(r"^\s*●\s+(.+)$", text, re.MULTILINE)
        name = m2.group(1).strip() if m2 else None

    # stack frame
    frame = None
    fm = re.search(r"File \"(.+?)\", line (\d+)", text)
    if fm:
        frame = f"{fm.group(1)}:{fm.group(2)}"

    if not name and not frame:
        return None

    raw = "|".join([name or "unknown", frame or "noframe"])
    # normalize
    fp = re.sub(r"\s+", " ", raw).strip().lower()
    return FailureSignature(name=name or frame or "unknown", fingerprint=fp)
