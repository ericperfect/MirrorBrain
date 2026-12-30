# 自动工作日志与周报 / 年度汇报指南

<p align="left">
  <a href="../README.zh-CN.md">← 返回首页</a> · <a href="./work-logs-and-reports.md">English</a> | <strong>简体中文</strong>
</p>

MirrorBrain 内置独立的 **`_logs/`** 系统目录，让公司电脑上的不同 AI 客户端在你完成实质性工作后自动沉淀 1 行简要成果——**平时完全不污染常规知识检索**，到周五写周报、月底写月报或年底写年度汇报时一句话直接出稿。

---

## 1. `_logs/` 隔离机制（零检索污染）

```text
~/.mirrorbrain/vault/
└── _logs/
    └── work/
        ├── 2026-12.md   # 按月 1 个文件，每天 1 个 `## YYYY-MM-DD` 小节
        └── 2027-01.md
```

- **一年仅 12 个文件**（而不是 250 篇碎日记），Obsidian 目录清爽，年终总结一次汇总极省 Token。
- **日常检索彻底隐身**：`_logs/` 默认从 `mirror_brief`（`index_map`）、常规 `mirror_search`（含 2 跳反链）以及 `trace_project` 中硬排除，攒满一年也不会干扰平时查代码或 SOP。
- **跨月自动建档零报错**：每月 1 号首次调用 `mirror_write(action="append_section", category="_logs", id="log-work-YYYY-MM", domain="work", section="YYYY-MM-DD", content=...)` 时，服务端会自动创建 `_logs/work/YYYY-MM.md`（若文件已存在，即便 AI 漏传 `id` 也会安全续写、绝不覆盖）。
- **零定时任务跨天自动去重规整**：同日完全重复行由服务端自动跳过；跨天首次写日志时（支持跨月衔接），服务端自动附带一次 `pending_consolidation`（含 5 分钟并发租约防多窗口撞车），由当前对话 AI 顺手合并前一天重复流水账与 MR 复述（不限制条数、保留全部实际工作与指标），原始流水账保留在 Git 历史中随时可回溯。
- **随时可人工补记**：线下开会、跨团队评审、带新人等没跟 AI 聊过的事项，直接用 Obsidian 打开当月文件补一行即可。

---

## 2. 月度日志样例

```markdown
## 2026-12-18
- **order-service**：完成支付幂等锁改造与压测验证
- **auth-gateway**：排查并修复回调超时重试异常

## 2026-12-19
- **order-service**：完成生产 v2.4 发布与监控巡检
```

---

## 3. 配置方法（两步搞定）

### 第一步：在云端 `AGENTS.md`（`01_me/persona.md`）中授权

在 `01_me/persona.md` 的 `## AI 自主边界` 下追加 1 行：

```markdown
- **自动工作日志**：完成本职工作（`domain: work` / 公司项目）实质性产出后（无论是否改动代码），静默调 `mirror_write(action="append_section", category="_logs", id="log-work-YYYY-MM", domain="work", section="YYYY-MM-DD")` 记 1 行 `- **项目/主题**：核心结果`；涵盖研发交付（修 bug/新功能/MR/部署/排障）与非代码产出（技术/竞品调研结论、方案制定整理、工作规划与团队任务安排/排期、评审/汇报定稿）；仅排除纯寒暄、通用百科、私活/个人项目及未定论碎步。
```

> 说明：MirrorBrain 服务端已对 `category="_logs"` 开通写触发词白名单豁免，既不会和 `01_me`~`05_knowledge` 的严格写入门控冲突，也不会每次打断问你“要不要记”。

### 第二步（强烈推荐，仅配公司电脑）：加 2 行本地强触发规则

由于 **Codex** 会压低外部 MCP 描述的指令优先级、**Antigravity** 默认对 MCP 做 Lazy 懒加载，建议**仅在公司电脑**的 `~/.codex/AGENTS.md` 和 `~/.gemini/config/GEMINI.md` 写入 2 行本地规则——既确保 100% 自动读简报和记日志，又天然不会误伤家里电脑的私活与个人对话。

→ 直接复制现成模板：[deploy/client_configs/README.md](../deploy/client_configs/README.md#4-work-pc-optional-auto-brief--silent-daily-work-log)。

---

## 4. 一键出周报 / 月报 / 年终汇报（现成提问模板）

直接对任意接入了 MirrorBrain 的 AI 客户端说：

- **生成周报**：
  > 读取个人知识库 `_logs/work/2026-12.md` 本周的工作日志，按项目整理一份简洁清晰、适合发给领导的周报。
- **生成月报**：
  > 读取 `_logs/work/2026-12.md`，按项目提炼本月核心交付、解决的关键问题与下月重点。
- **起草年度汇报**：
  > 通过 `mirror_lookup(resource_type="log", domain="work")` 列出 2026 年全部工作日志并读取汇总，按项目梳理全年核心成果、技术攻坚亮点与可量化产出，帮我起草年度汇报。
- **按关键词查历史日志**（仅显式指定查 `_logs` 时才会检索）：
  > 在 `_logs` 工作日志里搜一下（`categories=["_logs"]`），我们大概是什么时候上线支付幂等锁改造的？
