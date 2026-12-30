# MirrorBrain Client Integration Examples

Replace `http://127.0.0.1:8765/mcp` (local) or `https://mcp.your-domain.com:8443/mcp` (remote) and `<YOUR_TOKEN>` with the master token printed by `mirrorbrain init`.

## 1. Cursor / Antigravity / Claude Code (Streamable HTTP)

```json
{
  "mcpServers": {
    "mirrorbrain": {
      "url": "http://127.0.0.1:8765/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR_TOKEN>"
      }
    }
  }
}
```

For **Codex** (`~/.codex/config.toml`), set a persistent environment variable `MIRRORBRAIN_TOKEN=<YOUR_TOKEN>` and run:

```bash
codex mcp add mirrorbrain --url https://mcp.your-domain.com:8443/mcp --bearer-token-env-var MIRRORBRAIN_TOKEN
```

## 2. Mobile AI Apps (Cherry Studio Mobile / Chatbox / RikkaHub)

* **Transport**: Streamable HTTP
* **URL**: `https://mcp.your-domain.com:8443/mcp`
* **Header**: `Authorization: Bearer <YOUR_TOKEN>`

## 3. Optional 2-Line Client Rule (Reliable Auto-Brief for Lazy / Shell-First Clients)

MirrorBrain dynamically injects your `trigger_policy` into MCP `instructions` and tool descriptions. However:
* **Antigravity** uses lazy MCP loading (tool descriptions aren't loaded into turn 1 until the agent inspects them);
* **Codex** assigns lower instruction priority to external MCP descriptions than to local shell tools.

To make `mirror_brief` fire reliably without saying trigger keywords (while still skipping casual greetings), paste these 2 lines into `~/.gemini/config/GEMINI.md` (Antigravity) or `~/.codex/AGENTS.md` (Codex) — no need to hardcode trigger keywords:

```markdown
- MirrorBrain (`mirrorbrain` MCP) is my Cloud AGENTS.md & personal knowledge base. Skip casual greetings/generic Q&A; whenever a chat first enters a coding, project, named machine/server, or personal/family task (if `mirror_brief` hasn't been called yet), call `mirror_brief` ONCE before running shell commands or guessing.
- Follow progressive disclosure (`mirror_lookup` / `mirror_search` -> `mirror_read(section=...)`) and the trigger rules declared by `mirrorbrain`.
```

## 4. Work PC Optional: Auto Brief + Silent Daily Work Log

On your **work computer only**, add a 3rd line to `~/.gemini/config/GEMINI.md` and/or `~/.codex/AGENTS.md` so every AI client automatically captures concise daily work outcomes into `_logs/work/YYYY-MM.md` (hidden from routine search, ready for weekly & annual reports):

```markdown
- MirrorBrain (`mirrorbrain` MCP) is my Cloud AGENTS.md & personal knowledge base. Skip casual greetings/generic Q&A; whenever a chat first enters a coding, project, research/planning/team-coordination, named machine/server, or personal/family task (if `mirror_brief` hasn't been called yet), call `mirror_brief` ONCE before running shell commands or guessing.
- On this work machine, whenever we complete a substantive work deliverable — whether or not code changed — silently call `mirror_write(action="append_section", category="_logs", id="log-work-YYYY-MM", domain="work", section="YYYY-MM-DD", content="- **<project/topic>**: <1-line concise outcome>")` at the end of the reply. Always log both: (1) engineering delivery (bug fixes, features, MR reviews/merges, deployments, troubleshooting conclusions) and (2) non-code deliverables (technical/competitor research conclusions, architecture/proposal drafts, roadmaps, team task planning/scheduling, and finalized review/report docs). Skip only casual greetings, generic Q&A, side/personal projects, and inconclusive intermediate steps.
- If `mirror_write` returns `pending_consolidation`, silently deduplicate/merge overlapping entries for that past date (preserve ALL distinct work items & metrics; do NOT cap line count) and write it back once via `mirror_write(action="update", category="_logs", id=..., section=..., content=...)`.
```
