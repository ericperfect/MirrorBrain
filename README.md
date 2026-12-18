# MirrorBrain (`mirrorbrain-mcp`)

<p align="left">
  <strong>English</strong> | <a href="./README.zh-CN.md">简体中文</a>
</p>

<p align="left">
  <a href="https://github.com/ericperfect/MirrorBrain/stargazers"><img src="https://img.shields.io/github/stars/ericperfect/MirrorBrain?style=flat-square&logo=github" alt="GitHub Stars" /></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square" alt="License: MIT" /></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" /></a>
  <a href="https://modelcontextprotocol.io/"><img src="https://img.shields.io/badge/MCP-Streamable%20HTTP%20%7C%20Stdio-10b981?style=flat-square" alt="MCP" /></a>
  <a href="https://obsidian.md/"><img src="https://img.shields.io/badge/Obsidian-Native%20Markdown-7C3AED?style=flat-square&logo=obsidian&logoColor=white" alt="Obsidian Native" /></a>
</p>

<p align="left">
  <a href="#why-mirrorbrain">Why MirrorBrain</a> ·
  <a href="#data-directory-layout-mirrorbrain">Vault Layout</a> ·
  <a href="#quick-start-30-seconds">Quick Start</a> ·
  <a href="#remote-access--https-guide-pick-your-setup">Remote &amp; HTTPS</a> ·
  <a href="#the-6-mcp-tools">6 Tools</a> ·
  <a href="#tips--guides">Tips &amp; Guides</a> ·
  <a href="./deploy/client_configs/README.md">Client Configs</a>
</p>

**Self-Hosted Personal AI Digital Mirror & Second Brain MCP Server**  
**自托管个人 AI 镜像大脑 / 个人知识库 MCP 服务（Obsidian 原生兼容 · 动态触发词 · 中文 SAG2 · 双层版本管理）**

MirrorBrain turns a clean, human-editable Obsidian Markdown vault (stored in your user home `~/.mirrorbrain/`, cleanly separated from source code) into a single-server **Model Context Protocol (MCP)** context hub for all your devices (home PC, work PC, mobile, cloud servers) and AI clients (Cursor, Claude Code, Codex, Antigravity, Cherry Studio, Chatbox) — **zero client installation required**.

> **Your Cross-Device AI Hub Today, Your Personal Digital Mirror for the AGI Era**
>
> MirrorBrain is more than a place to archive knowledge — it mirrors your full working and personal context: **who you are and your boundaries (`me`), your family and collaborators (`people`), active work and side projects (`projects`), your machines and tools (`assets`), and your reusable craft (`knowledge`)**.
>
> - **Immediate leverage today**: Switch freely across devices and AI clients without re-explaining your habits, servers, or current priorities — AI loads just the right context on demand and collaborates like it already knows you.
> - **Living, co-evolving memory**: Edit freely in Obsidian anytime, or let AI dynamically append insights (`append_section`) and supersede outdated facts (`supersede`) during everyday work and life, turning every session into compounding leverage.
> - **Model-agnostic foundation for AGI**: Models and apps will keep changing, but your digital mirror stays permanently yours. **When AGI arrives, you won't start from scratch — just plug in MirrorBrain and hand it years of accumulated context, judgment, and boundaries.**

---

## Why MirrorBrain?

| Feature | Generic Memory MCPs / Cloud Memory | **MirrorBrain** |
| :--- | :--- | :--- |
| **Privacy & Data Sovereignty** | Stored on third-party clouds or uploaded to external Embedding APIs | **100% local self-hosted** in `~/.mirrorbrain/vault`; **zero external Embedding API uploads** during indexing; `brief:false` keeps private health/finance out of routine chats, plus per-device `domain` token isolation |
| **Co-Evolving & AGI-Ready** | Context trapped in vendor chat logs; start from scratch whenever you switch tools or models | **Model-agnostic, living digital mirror**: grows continuously via human Obsidian edits + AI `append_section` / `supersede` in plain Markdown — immediate cross-device leverage today, plug-and-play personal foundation for future frontier models and AGI |
| **Knowledge Structure** | Flat note dumps or opaque vector DBs | **Universal 5-folder human taxonomy**: `01_me` (我) / `02_people` (人) / `03_projects` (事) / `04_assets` (物) / `05_knowledge` (知) |
| **Context Bloat Control** | 10–20 tools + uncontrolled full-note dumps | **6 crisp tools**, dynamic **Trigger-Word Gating**, **Cloud `AGENTS.md` (`mirror_brief` ≤ 850 tokens)**, and surgical `##` section reads |
| **Chinese & Multi-Hop Search** | English-first embeddings or heavy vector DBs | **Zero vector DB / zero GPU**: exact multi-alias SQLite tables (`我爸`, `公司电脑`, `dev-box`) + `jieba` Chinese FTS5/BM25 + `[[wikilink]]` 2-hop **Agentic SAG2** |
| **Stale Fact / Log Rot Prevention** | Contradictory old & new notes mixed together | **Dual-layer versioning**: AI Git auto-commits + pre-write dirty snapshot + 5-min idle auto-snapshot for manual edits + `active -> superseded / deprecated` lifecycle + one-click revert |
| **Self-Hosted Security** | Open-source HTTP endpoints often unauthenticated | **Built-in Bearer Token auth** (single master token by default, optional multi-token/domain scoping) + **Secret Guard** (`confirm` mode) + native HTTPS support |
| **Human Editing & Clean Storage** | Mixed with source code or locked in DB | **100% Obsidian-native Markdown** stored in `~/.mirrorbrain/vault`, works headless 24/7, hot-indexes manual edits in **2–5ms** |

---

## Data Directory Layout (`~/.mirrorbrain`)

Like `~/.codex` or `~/.gemini`, all your personal data and configs live in **`~/.mirrorbrain/`** (override via `MIRRORBRAIN_HOME`), completely isolated from the open-source code repository:

```text
~/.mirrorbrain/
├── config.yaml                 # Server settings, trigger policy, Secret Guard, SHA-256 token hashes
├── logs/                       # Background autostart logs (optional)
└── vault/                      # Open this folder directly in Obsidian (own isolated .git repo)
    ├── 01_me/                  # [我] persona.md & now.md (brief:true), todo.md & private cards (brief:false, in index_map.me)
    ├── 02_people/              # [人] Family (medical/allergy cards), pets, colleagues, contacts
    ├── 03_projects/            # [事] Flat project folders (03_projects/<proj>/_project.md; domain: work/side/self)
    ├── 04_assets/              # [物] Exact cards for servers, repos, services, tools
    ├── 05_knowledge/           # [知] Reusable SOPs, troubleshooting notes, methodology, ideas
    ├── _templates/             # Standard card templates (read on-demand before mirror_write)
    └── _logs/                  # Monthly work logs (_logs/work/YYYY-MM.md, hidden from routine search)
```

> See [Tips & Guides](#tips--guides) for auto work logging, weekly/annual reports, and client trigger recipes.

---

## Quick Start (30 Seconds)

### Windows (PowerShell)

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

### Linux / macOS

```bash
chmod +x install.sh && ./install.sh
```

Then from **any terminal**:

```powershell
mirrorbrain serve             # Start MCP server at http://127.0.0.1:8765/mcp
mirrorbrain autostart enable  # (Optional) Silent background autostart on logon (Win / Linux / macOS)
mirrorbrain doctor            # Check home dir, vault, index, and ports
```

Open **`~/.mirrorbrain/vault`** directly in **Obsidian** to browse and edit your notes visually.

### Upgrading Later (Preserves All Your Data)

```powershell
git pull
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Yes
```

Your `~/.mirrorbrain/config.yaml`, Bearer tokens, and `~/.mirrorbrain/vault/` are untouched; only the global `mirrorbrain` CLI and derived SQLite index are upgraded.

### Docker Compose

```bash
cp config.example.yaml config.yaml
docker compose up -d
```

---

## Remote Access & HTTPS Guide (Pick Your Setup)

MirrorBrain itself listens on `http://127.0.0.1:8765/mcp` by default. Pick the row that matches your network environment:

| Your Network Setup | Recommended Approach | What You Do | TLS Certificate Handling |
| :--- | :--- | :--- | :--- |
| **1. Local PC only** | Direct HTTP | Connect clients to `http://127.0.0.1:8765/mcp` | **Not needed** |
| **2. No public IP** *(most home/office/mobile users)* | **Tailscale / ZeroTier** *(or Cloudflare Tunnel)* | • **Tailscale/ZeroTier**: Install on PC & phone, set `server.host: "0.0.0.0"` in `config.yaml`, connect via mesh IP (`http://<mesh-ip>:8765/mcp`)<br>• **Cloudflare Tunnel**: Point `cloudflared` from `https://brain.example.com` to `http://127.0.0.1:8765` | • **Mesh VPN**: Encrypted tunnel — **no domain or cert needed**<br>• **CF Tunnel**: Managed automatically by Cloudflare |
| **3. Public IP + existing cert or reverse proxy** *(Nginx / Lucky / router)* | **Native HTTPS** or **existing proxy** | • **Existing `.pem` + `.key`**: Set `ssl_certfile` / `ssl_keyfile` + `host: "0.0.0.0"` in `config.yaml` (**zero extra proxy needed**)<br>• **Existing proxy**: Add a reverse proxy pointing to `127.0.0.1:8765` | **Reuse your existing cert directly** |
| **4. Public IP + domain + no cert yet** | **Optional Caddy** (`mirrorbrain caddy init`) | Forward router port to your PC and run `mirrorbrain caddy init --domain brain.example.com` (or install with `.\install.ps1 -WithCaddy`) | Caddy auto-issues Let's Encrypt if ports 80/443 are open. If your ISP blocks 80/443, obtain a cert via DNS-01 (e.g. Caddy DNS plugin / `acme.sh` / Lucky) and use Case 3 or `--dns-provider cloudflare` |

> Client JSON snippets for Cursor, Antigravity, Claude Code, and mobile apps are in [deploy/client_configs/README.md](deploy/client_configs/README.md).

---

## The 6 MCP Tools

1. **`mirror_brief`** — Synthesizes your compact Cloud `AGENTS.md` (`01_me` `brief:true` + `active_domains` + `me/people/projects/assets/knowledge(truncated)` index map + project overrides, ≤ 850 tokens).
2. **`mirror_lookup`** — Zero-hallucination exact lookup (`list` / `get` / `trace_project`) supporting Chinese & English colloquial `aliases` and `path_prefix` / `domain` / `resource_type` filtering (pass `resource_type="log"` to list monthly work logs).
3. **`mirror_search`** — Chinese/English Agentic SAG2 2-hop search with hard scope filters (`categories`, `path_prefix`, `tags`, `domain`, `project`), returning compact summaries + section menus (≤ 1000 tokens). Excludes `_templates` and `_logs` by default.
4. **`mirror_read`** — Progressive disclosure reader for full notes or a single `## section` (also reads `_templates/card-templates.md` on demand before creating new cards).
5. **`mirror_write`** — Template-guided create, update, `append_section`, `supersede`, or `deprecate` with Secret Guard + Git auto-commit + 0ms reindex (auto-creates monthly `_logs/work/YYYY-MM.md` files on first append).
6. **`mirror_history`** — View Git commit history, unified diff, or revert a note cleanly.

---

## Tips & Guides

Keep the main README concise — jump directly to detailed playbooks below:

| Guide | Best For | Link |
| :--- | :--- | :--- |
| **Auto Work Logs → Weekly & Annual Reports** | Silently capture daily work across AI clients into `_logs/work/YYYY-MM.md` (zero search noise) & draft weekly/annual reports in one prompt | [docs/work-logs-and-reports.md](./docs/work-logs-and-reports.md) |
| **Client Integration & 2-Line Trigger Rules** | Setup for Cursor, Antigravity (lazy MCP), Codex, Claude Code, and mobile apps + work-PC local trigger boost | [deploy/client_configs/README.md](./deploy/client_configs/README.md) |
| **Remote Obsidian Access** | View & edit the single `vault/` across home PC, work PC, and mobile without Git/index conflicts | [See section below](#remote-obsidian-access-single-source-of-truth) |

---

## Remote Obsidian Access (Single Source of Truth)

Because `~/.mirrorbrain/vault/` is a plain Markdown Git repository:
* **Recommended (conflict-safe & offline-capable)**: Sync `vault/` with **Obsidian Git** (private GitHub/Gitea repo) or **Syncthing** across devices; your always-on PC remains the single MCP server.
* **Direct mount alternative**: Share `~/.mirrorbrain/vault/` over a private VPN/tunnel via SMB/WebDAV so remote Obsidian edits the exact same folder in real time.

---

## Star History

<a href="https://www.star-history.com/#ericperfect/MirrorBrain&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=ericperfect/MirrorBrain&type=Date&theme=dark" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=ericperfect/MirrorBrain&type=Date" />
   <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=ericperfect/MirrorBrain&type=Date" />
 </picture>
</a>

---

## License

MIT License — see [LICENSE](LICENSE).
