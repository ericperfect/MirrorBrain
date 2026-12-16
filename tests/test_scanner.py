"""Tests for Secret Guard detection, redaction, and confirm/allow_secrets policy."""

from mirrorbrain.scanner import SecretGuard, redact_text, scan_text


def test_detects_tokens_keys_and_passwords() -> None:
    sample = (
        "github: ghp_1234567890abcdefghij1234567890\n"
        "gitlab: glpat-abcdef1234567890xyz\n"
        "password: MyRealPassword99\n"
        "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    )
    findings = scan_text(sample)
    rules = {f.rule for f in findings}
    assert "github_token" in rules
    assert "gitlab_pat" in rules
    assert "plaintext_password_assignment" in rules
    assert "private_key_block" in rules


def test_ignores_safe_pointers() -> None:
    safe = (
        "password: <REDACTED>\n"
        "password: bw://prod-mysql-root\n"
        "api_key: $OPENAI_API_KEY\n"
        "url: https://user:pass@example.com/repo\n"
    )
    assert scan_text(safe) == []


def test_confirm_mode_blocks_then_allows_with_flag() -> None:
    guard = SecretGuard(mode="confirm")
    allowed, findings, msg = guard.evaluate("db password: dev_pass_123", allow_secrets=False)
    assert not allowed
    assert findings
    assert msg and "allow_secrets=true" in msg

    allowed2, findings2, msg2 = guard.evaluate("db password: dev_pass_123", allow_secrets=True)
    assert allowed2
    assert findings2
    assert msg2 and "allow_secrets=true" in msg2


def test_block_warn_off_modes() -> None:
    text = "api_key: sk-proj-1234567890abcdefghijklmno"
    assert SecretGuard(mode="block").evaluate(text, allow_secrets=True)[0] is False
    assert SecretGuard(mode="warn").evaluate(text, allow_secrets=False)[0] is True
    assert SecretGuard(mode="off").evaluate(text, allow_secrets=False) == (True, [], None)


def test_redact_text_masks_secrets() -> None:
    raw = "token glpat-secret1234567890abc and password: TopSecret88"
    cleaned, findings = redact_text(raw)
    assert findings
    assert "glpat-secret1234567890abc" not in cleaned
    assert "TopSecret88" not in cleaned
    assert "<REDACTED>" in cleaned
