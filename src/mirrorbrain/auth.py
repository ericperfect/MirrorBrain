"""Bearer token authentication middleware and SQLite audit logging."""

from __future__ import annotations

import contextvars
import json
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from mirrorbrain.config import MirrorBrainConfig
from mirrorbrain.models import TokenPolicy

_current_policy: contextvars.ContextVar[TokenPolicy | None] = contextvars.ContextVar(
    "mirrorbrain_token_policy",
    default=None,
)


def get_current_policy() -> TokenPolicy:
    pol = _current_policy.get()
    if pol is None:
        return TokenPolicy(name="local", allowed_domains=["*"], permissions=["read", "write", "admin"])
    return pol


def set_current_policy(policy: TokenPolicy) -> contextvars.Token[TokenPolicy]:
    return _current_policy.set(policy)


def reset_current_policy(token: contextvars.Token[TokenPolicy]) -> None:
    _current_policy.reset(token)


class AuditLogger:
    """Lightweight SQLite audit trail stored in vault/.mirrorbrain/audit.sqlite."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    token_name TEXT NOT NULL,
                    tool TEXT NOT NULL,
                    args_summary TEXT NOT NULL,
                    status TEXT NOT NULL,
                    duration_ms REAL NOT NULL
                )
                """
            )

    def log(
        self,
        *,
        token_name: str,
        tool: str,
        args: dict[str, Any] | None,
        status: str,
        duration_ms: float,
    ) -> None:
        # Never dump long raw bodies into audit log
        compact_args: dict[str, Any] = {}
        for k, v in (args or {}).items():
            if k == "content" and isinstance(v, str):
                compact_args[k] = f"<{len(v)} chars>"
            elif isinstance(v, str) and len(v) > 120:
                compact_args[k] = v[:117] + "..."
            else:
                compact_args[k] = v
        try:
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO audit_log (ts, token_name, tool, args_summary, status, duration_ms) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        datetime.now().astimezone().isoformat(timespec="seconds"),
                        token_name,
                        tool,
                        json.dumps(compact_args, ensure_ascii=False),
                        status,
                        round(duration_ms, 2),
                    ),
                )
        except sqlite3.Error:
            pass

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT ts, token_name, tool, args_summary, status, duration_ms "
                "FROM audit_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]


class BearerAuthMiddleware:
    """ASGI middleware enforcing Bearer token authentication for Streamable HTTP MCP."""

    def __init__(
        self,
        app: ASGIApp,
        config: MirrorBrainConfig,
        *,
        health_provider: Any = None,
    ) -> None:
        self.app = app
        self.config = config
        self.health_provider = health_provider

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path == "/health":
            payload = self.health_provider() if callable(self.health_provider) else {"status": "ok"}
            resp = JSONResponse(payload)
            await resp(scope, receive, send)
            return

        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
        auth_header = headers.get("authorization", "")
        raw_token: str | None = None
        if auth_header.lower().startswith("bearer "):
            raw_token = auth_header[7:].strip()

        policy = self.config.authenticate(raw_token)
        if policy is None:
            resp = JSONResponse(
                {"error": "unauthorized", "detail": "Missing or invalid Bearer token."},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await resp(scope, receive, send)
            return

        ctx_tok = set_current_policy(policy)
        try:
            await self.app(scope, receive, send)
        finally:
            reset_current_policy(ctx_tok)


def timed_call() -> float:
    return time.perf_counter()
