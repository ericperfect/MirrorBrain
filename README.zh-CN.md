# MirrorBrain (`mirrorbrain-mcp`)

<p align="left">
  <a href="./README.md">English</a> | <strong>简体中文</strong>
</p>

<p align="left">
  <a href="https://github.com/ericperfect/MirrorBrain/stargazers"><img src="https://img.shields.io/github/stars/ericperfect/MirrorBrain?style=flat-square&logo=github" alt="GitHub Stars" /></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square" alt="License: MIT" /></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" /></a>
  <a href="https://modelcontextprotocol.io/"><img src="https://img.shields.io/badge/MCP-Streamable%20HTTP%20%7C%20Stdio-10b981?style=flat-square" alt="MCP" /></a>
  <a href="https://obsidian.md/"><img src="https://img.shields.io/badge/Obsidian-Native%20Markdown-7C3AED?style=flat-square&logo=obsidian&logoColor=white" alt="Obsidian Native" /></a>
</p>

<p align="left">
  <a href="#为什么做-mirrorbrain">为什么做</a> ·
  <a href="#数据存放结构mirrorbrain">目录结构</a> ·
  <a href="#快速开始30-秒跑起来">快速开始</a> ·
  <a href="#远程--公网访问与-https-速查表按需对号入座">远程 / HTTPS</a> ·
  <a href="#6-个精简-mcp-工具">6 个工具</a> ·
  <a href="#实用技巧与进阶指南">实用技巧</a> ·
  <a href="./deploy/client_configs/README.md">客户端配置</a>
</p>

**自托管个人 AI 镜像大脑 / 个人知识库 MCP 服务（Obsidian 原生兼容 · 动态触发词 · 中文 SAG2 · 双层版本管理）**

MirrorBrain 将你本地一套清晰、人类可直接编辑的 Obsidian Markdown 知识库（独立存放在用户目录 `~/.mirrorbrain/`，与源码彻底隔离），变成一个单服务端 **Model Context Protocol (MCP)** 上下文枢纽。无论你在公司电脑、家里电脑、手机还是云服务器上，用任意支持 MCP 的 AI 客户端（Cursor、Claude Code、Codex、Antigravity、Cherry Studio、Chatbox）都能随时按需取用和沉淀个人知识——**客户端零安装**。

> **既是当下的全设备 AI 协同中枢，也是迎接 AGI 的个人数字镜像**
>
> MirrorBrain 不只是用来沉淀静态知识——它映射的是一个完整的你：**你是谁、你的习惯与边界（我）、你的家人与协作者（人）、你正在推进的工作与副业（事）、你的服务器与工具资产（物），以及你的经验方法（知）**。
>
> - **当下即可减负提效**：无论在公司电脑、家里电脑还是手机上切换任意 AI 客户端，都不必反复重复背景与规矩；AI 按需读取最精炼的上下文，立刻懂你在做什么、该怎么配合你。
> - **人机双向动态生长**：你既可在 Obsidian 中随时手改，也能在日常对话、排障与决策中让 AI 按小节增量续写（`append_section`）与迭代旧结论（`supersede`），让每一次交互都持续复利。
> - **面向未来的 AGI 底座**：模型与客户端会不断更迭，但你的数字镜像永久归你所有。模型越强，这份积累的杠杆就越大——**当真正的 AGI 到来时，它无需重新认识你，只需接入 MirrorBrain，便能即刻承接你多年的认知、脉络与边界。**

---

## 为什么做 MirrorBrain？

| 能力维度 | 常见云端记忆 / 通用记忆 MCP | **MirrorBrain** |
| :--- | :--- | :--- |
| **隐私与数据主权** | 数据托管在第三方云端，或建索引时把全部笔记明文上传外部 Embedding API | **100% 本地私有自托管**（仅存于你的 `~/.mirrorbrain/vault`）；**建索引零外部 API 上传**；`brief:false` 隔离体检/财务等隐私不进日常对话，支持按设备 Token 做 `domain` 权限隔离 |
| **动态演化与面向 AGI** | 上下文锁死在单一聊天平台，换模型或换工具就从零开始 | **人机双向动态生长 + 模型无关的长期复利**：日常在 Obsidian 手改或对话中通过 `append_section` / `supersede` 持续积累，当下跨设备免重复交代，未来无缝接入更强模型与 AGI |
| **知识结构** | 杂乱平铺笔记或黑盒向量库 | **通用 5 格人生分类法**：`01_me`（我）/ `02_people`（人）/ `03_projects`（事）/ `04_assets`（物）/ `05_knowledge`（知） |
| **防止上下文膨胀** | 10–20 个繁杂工具 + 整篇硬塞 | **6 个精简工具**、服务端动态**触发词门控**、**云端 `AGENTS.md`（`mirror_brief` ≤ 850 tokens）** 与按 `##` 小节精读 |
| **中文检索与多跳联想** | 英文优先 Embedding 或重型向量库 | **零向量库 / 零 GPU / 零 API 费**：SQLite 多别名精确直查（`我爸`、`公司电脑`、`dev-box`）+ `jieba` 中文 FTS5/BM25 + `[[双向链接]]` 2 跳 **Agentic SAG2** |
| **防旧记忆污染** | 新旧冲突事实混在一起 | **双层版本管理**：AI 自动 Git 提交 + 写前/回滚前手改防丢快照 + 手改静默 5 分钟自动快照 + `active -> superseded / deprecated` 生命周期 + 一键 diff 与回滚 |
| **自托管安全** | 开源 HTTP 服务常无鉴权 | **内置 Bearer Token 鉴权**（默认 1 个主 Token 全设备共用，可选多设备域隔离）+ **Secret Guard 防误泄**（`confirm` 确认模式）+ 原生 HTTPS |
| **人类可读可改** | 锁死在数据库或绑定桌面端 | **100% 原生 Obsidian Markdown**，存放在 `~/.mirrorbrain/vault`，无头后台 24/7 运行，手改文件后 **2–5ms 热更新索引** |

---

## 数据存放结构（`~/.mirrorbrain`）

和 `~/.codex`、`~/.gemini` 一样，所有个人数据与配置都保存在用户隐藏目录 **`~/.mirrorbrain/`**（可通过环境变量 `MIRRORBRAIN_HOME` 覆盖），与开源代码仓库完全分离：

```text
~/.mirrorbrain/
├── config.yaml                 # 服务端口、触发词策略、Secret Guard、Token 的 SHA-256 哈希
├── logs/                       # 后台自启日志（可选）
└── vault/                      # 用 Obsidian 直接打开这个文件夹（自带独立 .git 版本库）
    ├── 01_me/                  # [我] persona.md 与 now.md（brief:true 自动加载），todo.md 待办与体检/财务等（brief:false，仅索引进简报）
    ├── 02_people/              # [人] 家人问诊/过敏档案、宠物、同事与重要联系人
    ├── 03_projects/            # [事] 平铺项目目录（03_projects/<项目>/_project.md；用 domain 区分 work/side/self）
    ├── 04_assets/              # [物] 服务器、Git 仓库、服务地址、工具等精确资产卡片
    ├── 05_knowledge/           # [知] 可复用 SOP、排障经验、方法论与灵感
    ├── _templates/             # 标准卡片写入模板（AI 新建卡片前按节按需读取，不污染日常搜索）
    └── _logs/                  # 按月工作日志（_logs/work/YYYY-MM.md，不参与常规检索，专供周报/年报）
```

> 自动工作日志、周报/年报技巧与客户端配置直达：[实用技巧与进阶指南](#实用技巧与进阶指南)。

---

## 快速开始（30 秒跑起来）

### Windows（PowerShell）

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

### Linux / macOS

```bash
chmod +x install.sh && ./install.sh
```

装好后在**任意终端目录**直接运行：

```powershell
mirrorbrain serve             # 启动 MCP 服务（http://127.0.0.1:8765/mcp）
mirrorbrain autostart enable  #（可选）开启无窗口后台开机自启（Win 计划任务 / Linux systemd / macOS launchd）
mirrorbrain doctor            # 一键检查目录、Vault、索引与端口状态
```

打开 **Obsidian** → 选择本地仓库 **`~/.mirrorbrain/vault`** 即可随时可视化浏览和编辑知识。

### 后续无损升级（保留全部个人数据与 Token）

```powershell
git pull
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Yes
# Linux / macOS: git pull && ./install.sh -y
```

`~/.mirrorbrain/config.yaml`、Bearer Token 和 `~/.mirrorbrain/vault/` 均完整保留，只更新全局 `mirrorbrain` 命令并刷新衍生索引。

### Docker Compose

```bash
cp config.example.yaml config.yaml
docker compose up -d
```

---

## 远程 / 公网访问与 HTTPS 速查表（按需对号入座）

MirrorBrain 默认监听 `http://127.0.0.1:8765/mcp`。不同网络环境按下面 4 选 1 接入即可：

| 你的网络情况 | 推荐方案 | 你需要做什么 | 证书怎么处理 |
| :--- | :--- | :--- | :--- |
| **1. 仅本机使用** | 本地直连 HTTP | 客户端直接连 `http://127.0.0.1:8765/mcp` | **不需要证书** |
| **2. 无公网 IP**（大多数租房/公司/手机场景） | **Tailscale / ZeroTier 组网**<br>或 **Cloudflare Tunnel** | • **内网组网**：电脑与手机装同一款组网软件，`config.yaml` 改 `host: "0.0.0.0"`，用虚拟内网 IP 直连<br>• **CF Tunnel**：跑 `cloudflared` 把域名映射到 `http://127.0.0.1:8765` | • **内网组网**：隧道本身端到端加密，**免域名免证书**<br>• **CF Tunnel**：Cloudflare 自动签发并续期 HTTPS |
| **3. 有公网 IP + 已有证书或现有反代**（Nginx / Lucky / 软路由） | **原生 HTTPS** 或 **接入现有反代** | • **已有 `.pem` + `.key`**：直接填入 `config.yaml` 的 `ssl_certfile` / `ssl_keyfile` 并设 `host: "0.0.0.0"`（**无需多装反代**）<br>• **已有反代**：新增一条反向代理指向 `127.0.0.1:8765` | **直接复用你现有的证书** |
| **4. 有公网 IP + 有域名 + 暂无证书** | **可选 Caddy 反代**（`mirrorbrain caddy init`） | 路由器做端口转发，运行 `mirrorbrain caddy init --domain brain.example.com`（安装时也可用 `-WithCaddy` / `--with-caddy`） | 80/443 可用时 Caddy 自动签发 Let's Encrypt；若家宽封 80/443，需自行通过 DNS-01（如带 DNS 插件的 Caddy、`acme.sh` 或 Lucky）签发证书后按方案 3 或 `--dns-provider cloudflare` 接入 |

> Cursor、Antigravity、Claude Code 及手机客户端的接入配置示例见 [deploy/client_configs/README.md](deploy/client_configs/README.md)。

---

## 6 个精简 MCP 工具

1. **`mirror_brief`** — 生成紧凑云端 `AGENTS.md` 简报（`01_me` 中 `brief:true` 正文 + `active_domains` + `me/people/projects/assets/knowledge(截断)` 轻量索引表 + 项目规则覆盖，≤ 850 tokens）。
2. **`mirror_lookup`** — 零幻觉精确查询（`list` / `get` / `trace_project`），支持中英文口语别名与 `path_prefix` / `domain` / `resource_type` 过滤（传 `resource_type="log"` 可列出月度工作日志）。
3. **`mirror_search`** — 中英文混合 Agentic SAG2 2 跳检索，支持 `categories`、`path_prefix`、`tags`、`domain`、`project` 硬范围限定（≤ 1000 tokens），默认排除 `_templates` 与 `_logs`。
4. **`mirror_read`** — 渐进式精读整篇卡片或单个 `##` 小节（写入前按节读取 `_templates/card-templates.md`）。
5. **`mirror_write`** — 模板引导的创建、更新、追加小节、取代旧事实（`supersede`）与废弃，内置 Secret Guard 与自动 Git 提交（写 `_logs` 跨月首次追加时自动建月度文件）。
6. **`mirror_history`** — 查看单篇知识的 Git 变更日志、统一 diff 或一键回滚。

---

## 实用技巧与进阶指南

保持主 README 精炼清爽，各场景实战攻略按专题独立存放，按需跳转：

| 专题 | 解决什么场景 | 文档入口 |
| :--- | :--- | :--- |
| **自动工作日志与周报 / 年度汇报** | 让公司不同 AI 干完活静默沉淀每日 1 行成果进 `_logs/work/YYYY-MM.md`（不污染常规检索），一键生成周报与年度汇报 | [docs/work-logs-and-reports.zh-CN.md](./docs/work-logs-and-reports.zh-CN.md) |
| **多客户端接入与 2 行强触发规则** | Cursor、Antigravity（防 Lazy 懒加载）、Codex、Claude Code 与手机 App 配置示例及公司电脑 2 行触发模板 | [deploy/client_configs/README.md](./deploy/client_configs/README.md) |
| **多设备用 Obsidian 远程看同一份库** | 家里主库 + 公司电脑 / 手机安全同步与编辑（防 Git 与索引冲突） | [本页下方说明](#多设备用-obsidian-远程看同一份知识) |

---

## 多设备用 Obsidian 远程看同一份知识

因为 `~/.mirrorbrain/vault/` 本身就是标准 Markdown + Git 仓库：
- **推荐（防冲突、支持离线）**：把 `vault/` 同步到私有 Git 仓库并在其他设备的 Obsidian 装 **Obsidian Git** 插件（或用 **Syncthing** 点对点双向同步），始终以家用/常开主机作为唯一 MCP 服务端。
- **直接挂载**：在私有隧道/内网下将 `~/.mirrorbrain/vault/` 通过 SMB/WebDAV 共享给另一台电脑的 Obsidian 直接打开。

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

## 交流与后续更新

MirrorBrain 的架构演进、使用实践与更多 AI 独立造物记录，同步更新于：

- **微信公众号 / 知乎 / 小红书**：搜索 **「硅基镜像埃里克」**（公众号后台回复 `MirrorBrain` 或 `镜像大脑` 可随时获取仓库与配置更新）
- **GitHub**：[ericperfect](https://github.com/ericperfect)

---

## 开源协议

MIT License — 详见 [LICENSE](LICENSE)。
