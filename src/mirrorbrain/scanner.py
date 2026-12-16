"""Secret Guard: detects suspected plaintext credentials before vault writes."""

from __future__ import annotations

import re
from typing import Literal

from mirrorbrain.models import SecretFinding

_SAFE_VALUE_PREFIXES = (
    "<redacted>",
    "redacted",
    "bw://",
    "op://",
    "vault://",
    "secret://",
    "env://",
    "$",
    "${",
    "null",
    "none",
    "empty",
    "todo",
    "changeme",
    "replace_",
    "your_",
    "example",
    "***",
)

_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "private_key_block",
        re.compile(r"-----BEGIN\s+(?:(?:RSA|OPENSSH|EC|DSA|PGP|ENCRYPTED)\s+)?PRIVATE\s+KEY-----"),
    ),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github_fine_grained_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("gitlab_pat", re.compile(r"\bglpat-[A-Za-z0-9_\-]{16,}\b")),
    ("anthropic_api_key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{16,}\b")),
    ("openai_api_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b")),
    (
        "url_inline_credentials",
        re.compile(r"https?://[^:\s/@]+:[^@\s/]{4,}@[^\s/]+"),
    ),
    (
        "plaintext_password_assignment",
        re.compile(
            r"(?i)(?:^|[\s,{])(?:password|passwd|pwd|api_key|apikey|access_secret|client_secret|secret_key|密码)\s*[:=：]\s*[\"']?([^\s\"',;}`]{4,})[\"']?"
        ),
    ),
]


def _mask_preview(raw: str) -> str:
    cleaned = raw.strip()
    if len(cleaned) <= 8:
        return "***"
    return f"{cleaned[:4]}...{cleaned[-2:]}"


def _is_safe_placeholder(value: str) -> bool:
    low = value.strip().strip("\"'").lower()
    if not low:
        return True
    return any(low.startswith(prefix) for prefix in _SAFE_VALUE_PREFIXES)


def scan_text(text: str) -> list[SecretFinding]:
    """Scan text for suspected secrets/credentials and return findings."""
    findings: list[SecretFinding] = []
    if not text:
        return findings

    for line_no, line in enumerate(text.splitlines(), start=1):
        for rule_name, pattern in _SECRET_PATTERNS:
            for match in pattern.finditer(line):
                if rule_name == "plaintext_password_assignment":
                    captured = match.group(1)
                    if _is_safe_placeholder(captured):
                        continue
                    preview = _mask_preview(captured)
                elif rule_name == "url_inline_credentials":
                    # Ignore obvious example URLs
                    if "user:pass@" in match.group(0).lower() or "example.com" in match.group(0).lower():
                        continue
                    preview = _mask_preview(match.group(0))
                else:
                    preview = _mask_preview(match.group(0))
                findings.append(SecretFinding(rule=rule_name, preview=preview, line=line_no))
    return findings


def redact_text(text: str) -> tuple[str, list[SecretFinding]]:
    """Replace suspected secrets in text with <REDACTED> (useful for collectors)."""
    findings = scan_text(text)
    if not findings:
        return text, []

    redacted = text
    for rule_name, pattern in _SECRET_PATTERNS:
        if rule_name == "plaintext_password_assignment":
            def _sub_pwd(m: re.Match[str]) -> str:
                val = m.group(1)
                if _is_safe_placeholder(val):
                    return m.group(0)
                return m.group(0).replace(val, "<REDACTED>")

            redacted = pattern.sub(_sub_pwd, redacted)
        elif rule_name == "url_inline_credentials":
            redacted = re.sub(
                r"(https?://)[^:\s/@]+:[^@\s/]+@",
                r"\1<REDACTED>@",
                redacted,
            )
        else:
            redacted = pattern.sub("<REDACTED>", redacted)
    return redacted, findings


class SecretGuard:
    """Policy evaluator for Secret Guard modes: confirm | warn | block | off."""

    def __init__(self, mode: Literal["confirm", "warn", "block", "off"] = "confirm") -> None:
        self.mode = mode

    def evaluate(
        self, text: str, *, allow_secrets: bool = False
    ) -> tuple[bool, list[SecretFinding], str | None]:
        """Return (allowed, findings, message)."""
        if self.mode == "off":
            return True, [], None

        findings = scan_text(text)
        if not findings:
            return True, [], None

        summary = ", ".join(f"{f.rule}(L{f.line}:{f.preview})" for f in findings[:5])

        if self.mode == "warn":
            return (
                True,
                findings,
                f"Secret Guard warning: detected possible credential(s): {summary}.",
            )

        if self.mode == "block":
            return (
                False,
                findings,
                f"Blocked by Secret Guard (mode=block): detected {summary}. "
                "Remove secrets or store a pointer in meta.credentials_ref.",
            )

        # mode == "confirm" (default)
        if allow_secrets:
            return (
                True,
                findings,
                f"Saved with allow_secrets=true (detected: {summary}).",
            )

        return (
            False,
            findings,
            f"Confirmation required by Secret Guard: detected suspected credential(s): {summary}. "
            "If the user explicitly approves saving this in plaintext, re-call mirror_write with allow_secrets=true.",
        )
