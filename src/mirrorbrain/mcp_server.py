"""FastMCP Streamable HTTP & stdio server with dynamic trigger-word gating."""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field
from starlette.types import ASGIApp, Receive, Scope, Send

from mirrorbrain import __version__
from mirrorbrain.auth import BearerAuthMiddleware
from mirrorbrain.config import TriggerPolicyConfig
from mirrorbrain.service import MirrorBrainService
from mirrorbrain.watcher import VaultWatcher

logger = logging.getLogger("mirrorbrain.mcp")

def format_domains_summary(domains: dict[str, str] | None = None) -> str:
    """Format configured domain labels and descriptions for MCP instructions/schemas."""
    if not domains:
        return "all | work | side | self | family"
    return " | ".join(f"{k} ({v})" if v else k for k, v in domains.items())


def format_domains_filter_hint(domains: dict[str, str] | None = None) -> str:
    """Format non-'all' domain filter keys for read/search tool parameter hints."""
    if not domains:
        return "work | side | self | family"
    keys = [k for k in domains if k != "all"]
    return " | ".join(keys) if keys else " | ".join(domains)


def build_vault_schema_guide(domains: dict[str, str] | None = None) -> str:
    """Build fixed 5-bucket schema guide with dynamically configured domain meanings."""
    dom_line = format_domains_summary(domains)
    return (
        "FIXED VAULT SCHEMA (5 top-level buckets; subdirectories inside each are free-form):\n"
        "- 01_me: Owner's identity, habits, boundaries, current focus "
        "(ONLY brief:true files auto-load in mirror_brief; private health/finance stay brief:false).\n"
        "- 02_people: Family, pets, colleagues, contacts (allergies, roles, preferences; NEVER mix with 01_me).\n"
        "- 03_projects: Active/archived endeavors flat under 03_projects/<proj>/ "
        "(_project.md rules override 01_me habits; distinguish domains via `domain` & tags).\n"
        "- 04_assets: Concrete machines, servers, repos, services, URLs, tools "
        "(prefer mirror_lookup for exact zero-hallucination retrieval).\n"
        "- 05_knowledge: Reusable SOPs, troubleshooting notes, methodology, ideas "
        "(recent titles truncated in mirror_brief index_map.knowledge; full search via mirror_search).\n"
        "- _logs: Periodic work logs grouped monthly (_logs/work/YYYY-MM.md, daily ## YYYY-MM-DD sections; "
        "excluded from mirror_brief & default mirror_search; read via mirror_lookup(resource_type='log') / mirror_read for weekly/annual reports; "
        "use action='append_section' to append, action='replace_line' (with `match`) to edit/delete 1 exact line—`update` blocks dropping other projects' lines).\n"
        f"DOMAINS: {dom_line} (or custom)."
    )


FIXED_VAULT_SCHEMA_GUIDE = build_vault_schema_guide()


def build_trigger_gate_prefix(policy: TriggerPolicyConfig, *, is_write: bool = False) -> str:
    """Render concise trigger-gating prefix injected into MCP tool descriptions."""
    kws = ", ".join(policy.write_keywords if is_write else policy.keywords)
    if policy.mode == "strict":
        if is_write:
            return (
                f"TRIGGER-GATED (strict): ONLY call if user explicitly mentions [{kws}] "
                "(exception: category='_logs' allows brief work-log appends when authorized by user's AGENTS.md). "
                "NEVER call for general Q&A. "
            )
        return (
            f"TRIGGER-GATED (strict): ONLY call if user explicitly mentions [{kws}]. "
            "NEVER call for general Q&A. "
        )
    if policy.mode == "balanced":
        if is_write:
            return (
                f"TRIGGER-GATED (balanced): For 01_me..05_knowledge, ONLY call when user asks to save/remember "
                f"(e.g. [{kws}]) or confirms updating knowledge. Exception: category='_logs' (doc_type='log') allows "
                "silent 1-line work-log appends via action='append_section' when authorized in user's AGENTS.md. "
            )
        return (
            f"TRIGGER-GATED (balanced): Call ONLY when user mentions [{kws}] OR refers to "
            "a known personal person/project/asset/note from mirror_brief. NEVER call for general Q&A. "
        )
    return ""


def build_server_instructions(
    policy: TriggerPolicyConfig,
    domains: dict[str, str] | None = None,
) -> str:
    """Generate dynamic MCP server handshake instructions from config.trigger_policy and config.domains."""
    kws = ", ".join(policy.keywords)
    wkws = ", ".join(policy.write_keywords)

    if policy.bootstrap_brief == "always":
        boot_line = (
            "BOOTSTRAP (always): Before answering any task in a new conversation (if `mirror_brief` has not been called yet), "
            "call `mirror_brief` ONCE to load the user's compact Cloud AGENTS.md (persona, rules, now.md, and alias map). "
            "Do not call it twice."
        )
    elif policy.bootstrap_brief == "on_work_task":
        boot_line = (
            "BOOTSTRAP (on_work_task): Whenever this conversation first enters a coding, project, named machine/server/environment, "
            "or personal/family task (even on a later turn after casual greetings), if `mirror_brief` has not been called yet, "
            "call `mirror_brief` ONCE BEFORE running shell commands or guessing which machine/project/habit the user means. "
            "Skip ONLY for pure casual greetings or generic technical Q&A."
        )
    else:
        boot_line = (
            "BOOTSTRAP (manual): Stay completely silent until the user explicitly mentions a trigger keyword."
        )

    if policy.mode == "strict":
        gate_line = (
            f"STRICT TRIGGER GATE: Do NOT invoke mirror_lookup, mirror_search, mirror_read, or mirror_history "
            f"unless the user explicitly mentions one of [{kws}]. Only invoke mirror_write on [{wkws}]."
        )
    elif policy.mode == "balanced":
        gate_line = (
            f"BALANCED TRIGGER GATE: Invoke deep tools ONLY when the user mentions [{kws}] or references "
            f"specific people/projects/assets/knowledge listed in mirror_brief's index_map. Write only on [{wkws}]."
        )
    else:
        gate_line = "AUTO MODE: Use tools judiciously only when personal context genuinely helps."

    schema_guide = build_vault_schema_guide(domains)
    return (
        "MirrorBrain is the user's private Obsidian-backed digital mirror.\n"
        f"{schema_guide}\n"
        f"{boot_line}\n"
        f"{gate_line}\n"
        "PROGRESSIVE DISCLOSURE: Prefer mirror_lookup for exact people/servers/projects; "
        "use mirror_search for summaries, then mirror_read with a specific `section` to minimize tokens.\n"
        "SELF-HEALING: If you discover that a note from MirrorBrain is wrong, outdated, or contradicts live reality "
        "(e.g. changed port/IP/path/version/decision), do NOT silently overwrite it; point out the discrepancy "
        "and ask the user whether to update it. Once confirmed, read the target section first and fix via "
        "`mirror_write` (`update` with `section`/`meta` for local fixes, `supersede` to replace obsolete decisions, "
        "or `deprecate`)."
    )


def build_tool_descriptions(
    policy: TriggerPolicyConfig,
    domains: dict[str, str] | None = None,
) -> dict[str, str]:
    """Generate dynamic descriptions for all 6 MirrorBrain MCP tools."""
    read_gate = build_trigger_gate_prefix(policy, is_write=False)
    write_gate = build_trigger_gate_prefix(policy, is_write=True)
    kws = ", ".join(policy.keywords)
    domains_summary = format_domains_summary(domains)
    domains_filter = format_domains_filter_hint(domains)

    if policy.bootstrap_brief == "manual":
        brief_desc = (
            f"TRIGGER-GATED: Load compact Cloud AGENTS.md (ONLY brief:true files in 01_me + "
            f"me/people/projects/assets/knowledge(truncated) index_map + optional project_overrides; <=850 tokens) "
            f"ONLY when user mentions [{kws}]."
        )
    elif policy.bootstrap_brief == "always":
        brief_desc = (
            f"Load user's compact Cloud AGENTS.md (ONLY brief:true files in 01_me + "
            f"me/people/projects/assets/knowledge(truncated) index_map + optional project_overrides; <=850 tokens). "
            f"Call ONCE at the start of every new session (or when user mentions [{kws}])."
        )
    else:
        brief_desc = (
            f"Load user's compact Cloud AGENTS.md (ONLY brief:true files in 01_me + "
            f"me/people/projects/assets/knowledge(truncated) index_map + optional project_overrides; <=850 tokens). "
            f"Call ONCE BEFORE running shell commands or guessing whenever this conversation first enters "
            f"a coding, project, named machine/server/environment, or personal/family task (even after greetings), "
            f"or when user mentions [{kws}]. Skip pure greetings/generic Q&A."
        )

    return {
        "mirror_brief": brief_desc,
        "mirror_lookup": (
            f"{read_gate}Exact zero-hallucination lookup by alias/type/project "
            "(action: list | get | trace_project) for 02_people, 03_projects, and 04_assets (servers/repos/tools). "
            f"Domains: {domains_filter} (always retains 'all')."
        ),
        "mirror_search": (
            f"{read_gate}Chinese/English SAG2 2-hop search across all 5 buckets (especially 05_knowledge SOPs & "
            "linked notes) returning compact summaries and section lists (<=1000 tokens). "
            f"Domains: {domains_filter} (always retains 'all'). "
            "Follow with mirror_read(section=...) for details."
        ),
        "mirror_read": (
            f"{read_gate}Read specific document(s) or a single ## section by ID/alias with strict token caps."
        ),
        "mirror_write": (
            f"{write_gate}Create, update, append_section, supersede old facts, or deprecate a note in the "
            "appropriate fixed bucket (01_me | 02_people | 03_projects | 04_assets | 05_knowledge | _logs) "
            "with Secret Guard + automatic Git commit. "
            f"Domains: {domains_summary} (default 'all', or custom). "
            "For category='_logs', use action='append_section' with id='log-work-YYYY-MM' & section='YYYY-MM-DD' "
            "(pure append, auto-creates the monthly file if missing; no template read needed). "
            "Use action='replace_line' with `match` (unique substring) + `content` to surgically replace 1 line (or blank `content` to delete that line). "
            "action='update' on a `_logs` date section blocks any write that would silently drop other existing project lines. "
            "If `mirror_write` returns `pending_consolidation`, silently deduplicate/merge overlapping entries for that past date "
            "(preserve ALL distinct work items & metrics; do NOT cap line count) and write it back once via `action='update'`. "
            "Before creating a new card (action='create') in 01_me..05_knowledge, call "
            "mirror_read(ids=['mirror-card-templates'], section='<bucket>') once to follow the user's "
            "exact Markdown & meta template in _templates/ (or mirror_lookup(resource_type='template') "
            "to discover custom templates). "
            "If you find wrong/outdated vault facts during a task, point them out and ask before fixing "
            "(read target section first, then `update` for local edits or `supersede` to replace obsolete facts)."
        ),
        "mirror_history": (
            f"{read_gate}Inspect Git version log, view unified diff, or revert a note to an earlier commit."
        ),
    }


def _to_json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def create_fastmcp(service: MirrorBrainService) -> MCPServer:
    """Create and wire the 6-tool MCPServer (mcp v2) with dynamic trigger-word descriptions."""
    tp = service.config.trigger_policy
    domains = service.config.domains
    instructions = build_server_instructions(tp, domains=domains)
    descs = build_tool_descriptions(tp, domains=domains)

    mcp = MCPServer(
        name="MirrorBrain",
        title="MirrorBrain",
        version=__version__,
        instructions=instructions,
    )

    @mcp.tool(name="mirror_brief", description=descs["mirror_brief"])
    def mirror_brief(
        domain: str | None = None,
        project: str | None = None,
    ) -> str:
        return _to_json(service.brief(domain=domain, project=project))

    @mcp.tool(name="mirror_lookup", description=descs["mirror_lookup"])
    def mirror_lookup(
        action: Annotated[
            str,
            Field(description="list | get | trace_project"),
        ] = "list",
        alias: Annotated[
            str | None,
            Field(description="Exact alias, name, or colloquial term (e.g. 'dev-box', '公司电脑', '我爸')."),
        ] = None,
        resource_type: Annotated[
            str | None,
            Field(
                description=(
                    "Optional hard filter by doc_type (person | project | server | service | asset | knowledge | log | template) "
                    "or bucket (01_me | 02_people | 03_projects | 04_assets | 05_knowledge | _logs | _templates)."
                )
            ),
        ] = None,
        domain: Annotated[
            str | None,
            Field(description="Optional hard domain filter (always retains 'all'; see tool description for configured domains)."),
        ] = None,
        project: Annotated[
            str | None,
            Field(description="Optional project slug filter (e.g. 'order-service', 'my-app')."),
        ] = None,
        path_prefix: Annotated[
            str | None,
            Field(description="Optional vault-relative folder prefix filter (e.g. '04_assets', '03_projects/my-app')."),
        ] = None,
        include_history: bool = False,
    ) -> str:
        return _to_json(
            service.lookup(
                action=action,
                alias=alias,
                resource_type=resource_type,
                domain=domain,
                project=project,
                path_prefix=path_prefix,
                include_history=include_history,
            )
        )

    @mcp.tool(name="mirror_search", description=descs["mirror_search"])
    def mirror_search(
        queries: Annotated[
            list[str],
            Field(description="One or more Chinese/English search queries."),
        ],
        categories: Annotated[
            list[str] | None,
            Field(
                description=(
                    "Optional hard filter restricting results (including 2-hop) to specific buckets: "
                    "01_me | 02_people | 03_projects | 04_assets | 05_knowledge | _logs (pass '_logs' to search work logs)."
                )
            ),
        ] = None,
        path_prefix: Annotated[
            str | None,
            Field(
                description=(
                    "Optional hard filter by vault-relative subfolder path "
                    "(e.g. '05_knowledge/sql', '03_projects/my-app')."
                )
            ),
        ] = None,
        tags: Annotated[
            list[str] | None,
            Field(description="Optional hard filter matching documents with any of these tags (without '#')."),
        ] = None,
        domain: Annotated[
            str | None,
            Field(description="Optional hard domain filter (always retains universal 'all'; see tool description for configured domains)."),
        ] = None,
        project: Annotated[
            str | None,
            Field(description="Optional project filter (excludes other 03_projects while keeping linked assets/knowledge)."),
        ] = None,
        types: Annotated[
            list[str] | None,
            Field(description="Optional hard filter by doc_type (server | service | person | project | knowledge) or bucket."),
        ] = None,
        include_history: bool = False,
        limit: int = 8,
    ) -> str:
        return _to_json(
            service.search(
                queries=queries,
                categories=categories,
                path_prefix=path_prefix,
                tags=tags,
                domain=domain,
                project=project,
                types=types,
                include_history=include_history,
                limit=limit,
            )
        )

    @mcp.tool(name="mirror_read", description=descs["mirror_read"])
    def mirror_read(
        ids: list[str],
        section: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        return _to_json(service.read(ids=ids, section=section, max_tokens=max_tokens))

    @mcp.tool(name="mirror_write", description=descs["mirror_write"])
    def mirror_write(
        action: Annotated[
            str,
            Field(description="create | update | append_section | replace_line | supersede | deprecate"),
        ] = "create",
        id: str | None = None,
        title: str | None = None,
        content: str = "",
        doc_type: Annotated[
            str | None,
            Field(description="self | now | person | project | server | service | asset | knowledge | log"),
        ] = None,
        domain: Annotated[
            str,
            Field(description="Optional scope circle (default 'all'; see tool description for configured domains, or custom)."),
        ] = "all",
        project: str | None = None,
        category: Annotated[
            str | None,
            Field(
                description=(
                    "Fixed top-level bucket: 01_me (owner) | 02_people (family/pets/colleagues) | "
                    "03_projects (flat under 03_projects/<proj>/) | 04_assets (servers/repos/tools) | "
                    "05_knowledge (SOPs/notes/ideas) | _logs (monthly work logs hidden from default search). "
                    "Auto-inferred from doc_type if omitted."
                )
            ),
        ] = None,
        section: str | None = None,
        match: Annotated[
            str | None,
            Field(description="Unique substring locating the single line to replace or delete (required for action='replace_line')."),
        ] = None,
        aliases: list[str] | None = None,
        tags: list[str] | None = None,
        summary: str | None = None,
        meta: dict[str, Any] | None = None,
        brief: Annotated[
            bool | None,
            Field(description="True ONLY for compact 01_me cards that should auto-load in mirror_brief."),
        ] = None,
        supersedes: str | None = None,
        reason: str | None = None,
        allow_secrets: bool = False,
    ) -> str:
        return _to_json(
            service.write(
                action=action,
                id=id,
                title=title,
                content=content,
                doc_type=doc_type,
                domain=domain,
                project=project,
                category=category,
                section=section,
                match=match,
                aliases=aliases,
                tags=tags,
                summary=summary,
                meta=meta,
                brief=brief,
                supersedes=supersedes,
                reason=reason,
                allow_secrets=allow_secrets,
            )
        )

    @mcp.tool(name="mirror_history", description=descs["mirror_history"])
    def mirror_history(
        id: str,
        action: str = "log",
        target_commit: str | None = None,
        limit: int = 10,
    ) -> str:
        return _to_json(
            service.history(id=id, action=action, target_commit=target_commit, limit=limit)
        )

    return mcp


class _WatcherLifespanWrapper:
    """Starts/stops VaultWatcher cleanly alongside ASGI lifespan."""

    def __init__(self, app: ASGIApp, watcher: VaultWatcher | None) -> None:
        self.app = app
        self.watcher = watcher

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "lifespan" or self.watcher is None:
            await self.app(scope, receive, send)
            return

        async def _wrapped_send(message: dict[str, Any]) -> None:
            if message.get("type") == "lifespan.startup.complete":
                self.watcher.start()
            elif message.get("type") in ("lifespan.shutdown.complete", "lifespan.shutdown.failed"):
                self.watcher.stop()
            await send(message)

        try:
            await self.app(scope, receive, _wrapped_send)
        finally:
            self.watcher.stop()


def create_http_app(service: MirrorBrainService, *, enable_watcher: bool = True) -> ASGIApp:
    """Build the authenticated Streamable HTTP ASGI app (mount path: /mcp, health: /health)."""
    mcp = create_fastmcp(service)
    # Allow custom DDNS / reverse proxy Host headers while auth is enforced by BearerAuthMiddleware
    raw_app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    def _health() -> dict[str, Any]:
        stats = service.indexer.stats()
        return {
            "status": "ok",
            "service": "MirrorBrain",
            "version": __version__,
            "active_documents": stats["active_documents"],
            "aliases": stats["aliases"],
        }

    authed = BearerAuthMiddleware(raw_app, service.config, health_provider=_health)
    watcher = (
        VaultWatcher(
            service.indexer,
            git=service.git,
            poll_seconds=service.config.retrieval.watch_poll_seconds,
            manual_snapshot_idle_seconds=service.config.git.manual_snapshot_idle_seconds,
        )
        if enable_watcher
        else None
    )
    return _WatcherLifespanWrapper(authed, watcher)


def run_http_server(
    service: MirrorBrainService,
    *,
    host: str | None = None,
    port: int | None = None,
    enable_watcher: bool = True,
) -> None:
    """Start uvicorn serving Streamable HTTP MCP (with optional native HTTPS)."""
    srv = service.config.server
    bind_host = host or srv.host
    bind_port = port or srv.port
    app = create_http_app(service, enable_watcher=enable_watcher)

    kwargs: dict[str, Any] = {
        "host": bind_host,
        "port": bind_port,
        "log_level": "info",
    }
    if srv.ssl_certfile and srv.ssl_keyfile:
        kwargs["ssl_certfile"] = srv.ssl_certfile
        kwargs["ssl_keyfile"] = srv.ssl_keyfile

    uvicorn.run(app, **kwargs)


def run_stdio_server(service: MirrorBrainService, *, enable_watcher: bool = True) -> None:
    """Run MirrorBrain over stdio transport for local-only MCP clients."""
    watcher = (
        VaultWatcher(
            service.indexer,
            git=service.git,
            poll_seconds=service.config.retrieval.watch_poll_seconds,
            manual_snapshot_idle_seconds=service.config.git.manual_snapshot_idle_seconds,
        )
        if enable_watcher
        else None
    )
    if watcher:
        watcher.start()
    try:
        mcp = create_fastmcp(service)
        mcp.run(transport="stdio")
    finally:
        if watcher:
            watcher.stop()
