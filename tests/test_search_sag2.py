"""Tests for Chinese multi-alias exact lookup, project trace, SAG2 2-hop, section read, and watcher."""

import time
from pathlib import Path

from mirrorbrain.config import MirrorBrainConfig
from mirrorbrain.service import MirrorBrainService
from mirrorbrain.vault import write_text_atomic
from mirrorbrain.watcher import VaultWatcher


def _seed_sample_vault(tmp_path: Path) -> MirrorBrainService:
    vault_dir = tmp_path / "vault"
    cfg = MirrorBrainConfig(vault_path=str(vault_dir))
    svc = MirrorBrainService(cfg, vault_dir)

    svc.write(
        action="create",
        id="person-father",
        title="父亲健康档案",
        doc_type="person",
        domain="family",
        aliases=["父亲", "我爸", "老爸"],
        summary="65岁高血压，青霉素过敏，服缬沙坦 80mg。",
        meta={"allergies": ["青霉素"]},
        content="## 就医提醒\n严禁使用阿莫西林等青霉素类药物。\n",
    )
    svc.write(
        action="create",
        id="person-zhangsan",
        title="张三（支付组负责人）",
        doc_type="person",
        domain="work",
        aliases=["张三", "zhangsan"],
        summary="负责支付网关与 order-service 审批。",
        content="## 协作\n核心退款 MR 需他审批。\n",
    )
    svc.write(
        action="create",
        id="know-docker-disk",
        title="Docker 磁盘占满通用排查 SOP",
        doc_type="knowledge",
        domain="all",
        aliases=["docker-disk-troubleshooting", "docker磁盘满"],
        summary="定位 overlay2 与容器日志暴涨并安全清理。",
        content=(
            "## 定位大文件\ndocker system df -v\n\n"
            "## 快速清理步骤\ndocker builder prune -f && docker image prune -f\n\n"
            "## 根治配置\n在 daemon.json 限制 max-size 为 50m。\n"
        ),
    )
    svc.write(
        action="create",
        id="asset-dev-box",
        title="公司主力开发机 (dev-box)",
        doc_type="server",
        domain="work",
        aliases=["dev-box", "公司电脑", "公司开发机"],
        summary="公司后端联调主机，数据盘在 /data1。",
        meta={"ssh_command": "ssh dev-box", "ports": ["8080: gateway", "5433: postgres-dev"]},
        content=(
            "## 机器特定配置\n"
            "Docker 数据目录在 /data1/docker，磁盘不足见 [[docker-disk-troubleshooting]]。\n"
        ),
    )
    svc.write(
        action="create",
        id="proj-order-service",
        title="订单核心服务",
        doc_type="project",
        domain="work",
        project="order-service",
        aliases=["order-service", "订单服务"],
        summary="订单退款状态机服务，联调在 dev-box。",
        content="部署在 [[dev-box]]，审批人 [[张三]]。\n",
    )
    return svc


def test_chinese_colloquial_alias_lookup_isolates_subject(tmp_path: Path) -> None:
    svc = _seed_sample_vault(tmp_path)
    res = svc.lookup(action="get", alias="我爸")
    assert res["found"] is True
    assert res["matches"][0]["id"] == "person-father"
    assert "青霉素" in res["matches"][0]["meta"]["allergies"]


def test_trace_project_links_assets_and_people(tmp_path: Path) -> None:
    svc = _seed_sample_vault(tmp_path)
    trace = svc.lookup(action="trace_project", project="order-service")
    assert trace["found"] is True
    asset_ids = [a["id"] for a in trace["linked_assets"]]
    people_ids = [p["id"] for p in trace["linked_people"]]
    assert "asset-dev-box" in asset_ids
    assert "person-zhangsan" in people_ids


def test_sag2_two_hop_and_surgical_section_read(tmp_path: Path) -> None:
    svc = _seed_sample_vault(tmp_path)
    # Query mentions 公司电脑 -> Hop 1 hits asset-dev-box -> Hop 2 follows [[docker-disk-troubleshooting]]
    res = svc.search(queries=["公司电脑 Docker 磁盘清理"], domain="work")
    hits = {h["id"]: h for h in res["results"]}
    assert "asset-dev-box" in hits
    assert "know-docker-disk" in hits
    assert res["estimated_tokens"] <= 1000

    # Read ONLY one section
    sec = svc.read(ids=["know-docker-disk"], section="快速清理步骤")
    doc = sec["documents"][0]
    assert doc["section"] == "快速清理步骤"
    assert "docker builder prune -f" in doc["content"]
    assert "daemon.json" not in doc["content"]


def test_search_and_lookup_hard_scope_filters(tmp_path: Path) -> None:
    svc = _seed_sample_vault(tmp_path)
    # Create a nested subfolder knowledge note with a specific tag
    sql_note = svc.vault_root / "05_knowledge" / "sql" / "pg-vacuum.md"
    write_text_atomic(
        sql_note,
        "---\n"
        "id: know-pg-vacuum\n"
        "title: PostgreSQL 磁盘膨胀与 VACUUM 排查\n"
        "domain: all\n"
        "tags: [SQL-Tuning, Postgres]\n"
        "---\n\n"
        "## 清理步骤\n检查 dead tuples 并执行 VACUUM ANALYZE，避免磁盘占满。\n",
    )
    svc.indexer.sync_diff()

    # 1. categories hard filter blocks SAG2 2-hop from escaping into 05_knowledge
    res_assets_only = svc.search(
        queries=["公司电脑 Docker 磁盘清理"],
        categories=["04_assets"],
    )
    asset_ids = [h["id"] for h in res_assets_only["results"]]
    assert "asset-dev-box" in asset_ids
    assert "know-docker-disk" not in asset_ids
    assert all(h["category"] == "04_assets" for h in res_assets_only["results"])

    # 2. path_prefix hard filter limits search & lookup to exact subfolder
    res_sql_dir = svc.search(queries=["磁盘"], path_prefix="05_knowledge/sql")
    assert [h["id"] for h in res_sql_dir["results"]] == ["know-pg-vacuum"]

    lookup_sql_dir = svc.lookup(action="list", path_prefix="05_knowledge/sql")
    assert [i["id"] for i in lookup_sql_dir["items"]] == ["know-pg-vacuum"]

    # 3. tags hard filter (case-insensitive & tolerates leading '#')
    res_tag = svc.search(queries=["磁盘"], tags=["#sql-tuning"])
    assert [h["id"] for h in res_tag["results"]] == ["know-pg-vacuum"]

    # 4. domain hard filter keeps matching domain + universal 'all', excludes 'family'
    res_work = svc.search(queries=["青霉素", "dev-box", "Docker"], domain="work")
    work_ids = {h["id"] for h in res_work["results"]}
    assert "asset-dev-box" in work_ids
    assert "know-docker-disk" in work_ids
    assert "person-father" not in work_ids


def test_card_templates_readable_by_section_and_hidden_from_normal_search(tmp_path: Path) -> None:
    from mirrorbrain.vault import init_vault_structure

    vault_dir = tmp_path / "vault"
    init_vault_structure(vault_dir, with_samples=True)
    assert (vault_dir / "_templates" / "card-templates.md").exists()
    # Custom frontmatter-less note dropped in _templates/ auto-infers type='template'
    write_text_atomic(vault_dir / "_templates" / "meeting.md", "# 会议纪要模板\n\n含示例词 奇异模板词99。\n")
    cfg = MirrorBrainConfig(vault_path=str(vault_dir))
    svc = MirrorBrainService(cfg, vault_dir)

    # 1. Surgical section read fetches ONLY the requested bucket's template
    sec = svc.read(ids=["mirror-card-templates"], section="02_people")
    assert sec["documents"]
    doc = sec["documents"][0]
    assert doc["section"] == "02_people"
    assert "allergies" in doc["content"]
    assert "ssh_command" not in doc["content"]

    # 2. Normal search is NOT polluted by built-in or custom templates
    normal = svc.search(queries=["青霉素", "奇异模板词99"])
    normal_ids = {h["id"] for h in normal["results"]}
    assert "mirror-card-templates" not in normal_ids
    assert "_templates-meeting" not in normal_ids

    # 3. Explicitly requesting types=['template'] or lookup(resource_type='template') finds them
    explicit = svc.search(queries=["青霉素"], types=["template"])
    assert [h["id"] for h in explicit["results"]] == ["mirror-card-templates"]
    listed = svc.lookup(action="list", resource_type="template")
    listed_ids = {i["id"] for i in listed["items"]}
    assert "mirror-card-templates" in listed_ids
    assert "_templates-meeting" in listed_ids


def test_default_todo_initialized_and_indexed_without_brief_bloat(tmp_path: Path) -> None:
    from mirrorbrain.vault import init_vault_structure

    vault_dir = tmp_path / "vault"
    created = init_vault_structure(vault_dir, with_samples=True)
    assert "01_me/todo.md" in created
    assert (vault_dir / "01_me" / "todo.md").exists()

    cfg = MirrorBrainConfig(vault_path=str(vault_dir))
    svc = MirrorBrainService(cfg, vault_dir)

    brief = svc.brief()
    self_ids = {item["id"] for item in brief["self"]}
    assert "me-persona" in self_ids
    assert "me-now" in self_ids
    # todo.md must NOT be inlined into brief self blocks, only surfaced in index_map.me
    assert "me-todo" not in self_ids
    assert any("todo/待办事项" in entry for entry in brief["index_map"]["me"])

    # Appending a new checkbox item into a section works cleanly via mirror_write
    res = svc.write(
        action="append_section",
        id="me-todo",
        section="个人与家庭 (self & family)",
        content="- [ ] 整理自动日志宣传文案",
    )
    assert res["ok"] is True
    sec = svc.read(ids=["me-todo"], section="个人与家庭 (self & family)")
    assert "整理自动日志宣传文案" in sec["documents"][0]["content"]


def test_sag2_backlink_unbracketed_mention_same_project_and_hub_dampening(tmp_path: Path) -> None:
    vault_dir = tmp_path / "vault"
    cfg = MirrorBrainConfig(vault_path=str(vault_dir))
    svc = MirrorBrainService(cfg, vault_dir)

    svc.write(
        action="create",
        id="asset-dev-box",
        title="公司主力开发机 (dev-box)",
        doc_type="server",
        domain="work",
        aliases=["dev-box", "公司电脑"],
        content="内网主力开发机。\n",
    )
    svc.write(
        action="create",
        id="asset-hub",
        title="通用枢纽节点 (super-hub)",
        doc_type="server",
        domain="work",
        aliases=["super-hub"],
        content="所有项目共用的流量入口。\n",
    )
    svc.write(
        action="create",
        id="proj-pay",
        title="支付网关",
        doc_type="project",
        domain="work",
        project="pay",
        aliases=["pay-gw"],
        content="部署在 [[dev-box]]，入口经过 [[super-hub]]。\n",
    )
    # Same-project sibling WITHOUT wikilink
    write_text_atomic(
        vault_dir / "03_projects" / "pay" / "incident-timeout.md",
        "# 支付超时排障\n\n高峰期连接池打满导致超时，需调大 max_pool_size。\n",
    )
    # Plain Markdown note WITHOUT frontmatter and WITHOUT [[brackets]], only plain text 'dev-box'
    write_text_atomic(
        vault_dir / "05_knowledge" / "oom-note.md",
        "# 容器内存溢出处理\n\n在 dev-box 跑容器出现 OOM 内存爆了时执行清理。\n",
    )
    # Connect 7 unrelated projects to super-hub so super-hub becomes a high-degree hub
    for i in range(7):
        svc.write(
            action="create",
            id=f"proj-noise-{i}",
            title=f"杂项服务 {i}",
            doc_type="project",
            domain="work",
            project=f"noise-{i}",
            content="经过 [[super-hub]]。\n",
        )
    svc.indexer.sync_diff()

    # 1. Unbracketed implicit mention: OOM note -> asset-dev-box (no [[brackets]]!)
    r_impl = svc.search(queries=["容器 OOM 怎么连"])
    ids_impl = [h["id"] for h in r_impl["results"]]
    assert ids_impl[0] == "05_knowledge-oom-note"
    assert "asset-dev-box" in ids_impl
    dev_hit = next(h for h in r_impl["results"] if h["id"] == "asset-dev-box")
    assert dev_hit["hop"] == 2 and "mention:" in dev_hit["via"]

    # 2. Backlink: searching '公司电脑' finds proj-pay via backlink even though dev-box never linked proj-pay
    r_back = svc.search(queries=["公司电脑 OOM"])
    back_ids = [h["id"] for h in r_back["results"]]
    assert "proj-pay" in back_ids
    pay_hit = next(h for h in r_back["results"] if h["id"] == "proj-pay")
    assert pay_hit["hop"] == 2 and "backlink->" in pay_hit["via"]

    # 3. Same-project sibling: searching 'dev-box' hops through proj-pay to its sibling incident-timeout
    r_sib = svc.search(queries=["dev-box"])
    sib_ids = [h["id"] for h in r_sib["results"]]
    assert "03_projects-pay-incident-timeout" in sib_ids

    # 4. Hub dampening: focused dev-box outranks noisy 8-degree super-hub when querying proj-pay
    r_hub = svc.search(queries=["pay-gw"])
    hub_scores = {h["id"]: h["score"] for h in r_hub["results"]}
    assert hub_scores["asset-dev-box"] > hub_scores["asset-hub"]


def test_file_watcher_hot_reindexes_manual_obsidian_edit(tmp_path: Path) -> None:
    svc = _seed_sample_vault(tmp_path)
    # Idle sync_diff should hit zero-SQLite fast path (no _connect call when nothing changed)
    connect_calls = 0
    orig_connect = svc.indexer._connect

    def _counting_connect():
        nonlocal connect_calls
        connect_calls += 1
        return orig_connect()

    svc.indexer.sync_diff()
    svc.indexer._connect = _counting_connect  # type: ignore[method-assign]
    idle = svc.indexer.sync_diff()
    assert idle["updated"] == 0 and idle["removed"] == 0
    assert connect_calls == 0
    svc.indexer._connect = orig_connect  # type: ignore[method-assign]

    watcher = VaultWatcher(svc.indexer, debounce_seconds=0.1, poll_seconds=0.5)
    watcher.start()
    try:
        new_file = svc.vault_root / "05_knowledge" / "hot-edit.md"
        write_text_atomic(new_file, "# 量子同步备忘\n\n新增热更新测试关键词 mirror_hot_token_99。\n")
        deadline = time.time() + 4.0
        found = False
        while time.time() < deadline:
            r = svc.search(queries=["mirror_hot_token_99"])
            if r["results"]:
                found = True
                break
            time.sleep(0.15)
        assert found, "VaultWatcher did not hot-index manually written Obsidian file in time"
    finally:
        watcher.stop()
