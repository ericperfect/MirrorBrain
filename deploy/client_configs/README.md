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

## 2. Mobile AI Apps (Cherry Studio Mobile / Chatbox)

* **Transport**: Streamable HTTP
* **URL**: `https://mcp.your-domain.com:8443/mcp`
* **Header**: `Authorization: Bearer <YOUR_TOKEN>`

## 3. Optional 2-Line Client Rule (Belt-and-Suspenders Trigger Gate)

MirrorBrain already injects your `trigger_policy` dynamically into MCP `instructions` and tool descriptions. For smaller models that occasionally over-call tools, you can optionally paste these 2 lines into your Cursor Rules / `CLAUDE.md` / `AGENTS.md`:

```markdown
- Do NOT call MirrorBrain MCP tools for general technical Q&A unless I mention `个人知识库` / `MirrorBrain` or ask about my own projects, servers, or family.
- On the first turn of a coding/project task, call `mirror_brief` once; then use `mirror_lookup` / `mirror_search` -> `mirror_read(section=...)` progressively.
```
