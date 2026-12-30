# Auto Work Logs → Weekly & Annual Reports

<p align="left">
  <a href="../README.md">← Back to README</a> · <strong>English</strong> | <a href="./work-logs-and-reports.zh-CN.md">简体中文</a>
</p>

MirrorBrain ships a dedicated **`_logs/`** system folder designed to capture brief daily work outcomes across all your AI clients — **without polluting routine knowledge search** — so generating weekly, monthly, or annual reports takes one sentence.

---

## 1. How `_logs/` Works (Zero Search Noise)

```text
~/.mirrorbrain/vault/
└── _logs/
    └── work/
        ├── 2026-12.md   # One file per month, one `## YYYY-MM-DD` section per day
        └── 2027-01.md
```

* **Only 12 files per year** (instead of 250 fragmented daily files).
* **Hard-excluded from everyday chats**: `_logs/` never appears in `mirror_brief` (`index_map`), routine `mirror_search`, Hop-2 backlinks, or `trace_project`.
* **Zero-error cross-month auto-creation**: Calling `mirror_write(action="append_section", category="_logs", id="log-work-YYYY-MM", domain="work", section="YYYY-MM-DD", content=...)` on the 1st of a new month automatically creates `_logs/work/YYYY-MM.md` (and never overwrites if the monthly file already exists, even if `id` is omitted).
* **Zero-cron cross-day auto-consolidation**: Exact duplicate lines on the same day are automatically skipped; on the first write of a new day (including across month boundaries), the server attaches `pending_consolidation` once (with a 5-minute concurrency lease) so the active AI silently deduplicates and merges the previous day's overlapping entries while preserving every distinct item & metric (raw history remains safely in Git).
* **Human-editable anytime**: Open `_logs/work/2026-12.md` in Obsidian to add offline meetings, reviews, or coordination work that never happened in an AI chat.

---

## 2. Example Monthly Log Format

```markdown
## 2026-12-18
- **order-service**: Completed payment idempotency lock refactor and load testing
- **auth-gateway**: Diagnosed and fixed callback timeout retry regression

## 2026-12-19
- **order-service**: Shipped v2.4 to production and verified monitoring dashboards
```

---

## 3. Setup (Cross-AI Automatic Capture)

### Step A: Authorize in Your Cloud `AGENTS.md` (`01_me/persona.md`)

Add one line under `## AI Boundaries` / `## AI 自主边界` in `01_me/persona.md`:

```markdown
- **Auto Work Log**: After completing a substantive work deliverable (`domain: work` / work projects) — whether or not code changed — silently call `mirror_write(action="append_section", category="_logs", id="log-work-YYYY-MM", domain="work", section="YYYY-MM-DD")` to append 1 concise outcome line (`- **project/topic**: key result`). Cover both engineering delivery (bug fixes, features, MR reviews/merges, deployments, troubleshooting) and non-code deliverables (technical/competitor research, proposals/design docs, roadmaps, team planning/scheduling, finalized reviews/reports). Skip only casual greetings, generic Q&A, side/personal projects, and inconclusive intermediate steps.
```

### Step B (Recommended on Work PC Only): 2-Line Local Client Boost

Because **Codex** assigns lower priority to external MCP instructions and **Antigravity** lazy-loads MCP tool descriptions, pasting the 2-line work-PC rule into `~/.codex/AGENTS.md` and/or `~/.gemini/config/GEMINI.md` **on your work computer only** makes auto-brief + silent daily logging 100% reliable without affecting your home computer.

→ Copy the ready-to-use snippet from [deploy/client_configs/README.md](../deploy/client_configs/README.md#4-work-pc-optional-auto-brief--silent-daily-work-log).

---

## 4. One-Click Prompts for Reports

Ask any AI client connected to MirrorBrain:

* **Weekly report**:
  > Read `_logs/work/2026-12.md` for this week (`mirror_read(ids=["log-work-2026-12"])`) and draft a concise weekly status report grouped by project.
* **Monthly report**:
  > Read `_logs/work/2026-12.md` and summarize my December key deliverables, risks resolved, and next-month priorities.
* **Annual review**:
  > List all work logs for 2026 via `mirror_lookup(resource_type="log", domain="work")`, read them, and draft an annual performance summary highlighting major projects, measurable impact, and engineering improvements.
* **Targeted log search** (only when you explicitly want to search logs):
  > Search my `_logs` (`mirror_search(queries=["payment idempotency"], categories=["_logs"])`) to find when we shipped the payment refactor.
