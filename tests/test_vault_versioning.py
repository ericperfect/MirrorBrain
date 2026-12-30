"""Tests for Obsidian-safe vault parsing, brief privacy, section updates, supersede, and Git revert."""

from pathlib import Path

from mirrorbrain.config import MirrorBrainConfig
from mirrorbrain.service import MirrorBrainService
from mirrorbrain.vault import write_text_atomic


def _make_service(tmp_path: Path) -> MirrorBrainService:
    vault_dir = tmp_path / "vault"
    cfg = MirrorBrainConfig(vault_path=str(vault_dir))
    return MirrorBrainService(cfg, vault_dir)


def test_frontmatterless_obsidian_note_auto_indexed(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    note = svc.vault_root / "05_knowledge" / "随手笔记.md"
    write_text_atomic(note, "# Redis 缓存击穿\n\n使用互斥锁或逻辑过期解决热点 key 失效问题。\n")
    svc.indexer.index_file(note)

    res = svc.search(queries=["Redis 缓存击穿 互斥锁"])
    assert res["results"]
    assert res["results"][0]["title"] == "Redis 缓存击穿"


def test_brief_excludes_private_health_and_applies_project_override(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    svc.write(
        action="create",
        id="me-persona",
        title="个人画像与习惯",
        doc_type="self",
        domain="life",
        brief=True,
        content="## 默认习惯\nPython 默认使用 uv 和 Ruff。\n",
    )
    svc.write(
        action="create",
        id="me-now",
        title="当前焦点",
        doc_type="now",
        domain="life",
        brief=True,
        content="- 推进 order-service 退款幂等改造\n",
    )
    svc.write(
        action="create",
        id="me-health",
        title="个人体检隐私",
        doc_type="self_private",
        domain="life",
        brief=False,
        content="轻度脂肪肝，需要多运动。\n",
    )
    proj_res = svc.write(
        action="create",
        id="proj-order-service",
        title="订单核心服务",
        doc_type="project",
        domain="work",
        project="order-service",
        aliases=["order-service", "订单服务"],
        meta={"override_habits": ["本项目必须使用 poetry 1.8，不要用 uv"]},
        content="## 概述\n核心订单服务。\n",
    )
    assert proj_res["rel_path"] == "03_projects/order-service/_project.md"

    svc.write(
        action="create",
        id="person-father",
        title="父亲档案",
        doc_type="person",
        domain="family",
        aliases=["父亲", "我爸"],
        content="高血压。\n",
    )
    svc.write(
        action="create",
        id="people-readme",
        title="人物目录说明",
        doc_type="knowledge",
        category="02_people",
        domain="all",
        content="说明文档不应进入 index_map.people。\n",
    )

    brief = svc.brief(domain="work", project="order-service")
    serialized = str(brief)
    assert "uv 和 Ruff" in serialized
    assert "退款幂等改造" in serialized
    assert "轻度脂肪肝" not in serialized  # brief:false body strictly excluded!
    assert brief["index_map"]["me"] == ["life: 个人体检隐私"]  # brief:false title/alias discoverable in index_map.me
    assert brief["project_overrides"]["override_habits"] == ["本项目必须使用 poetry 1.8，不要用 uv"]
    assert brief["index_map"]["people"] == ["family: 父亲/我爸"]
    assert "work: order-service" in brief["index_map"]["projects"]
    assert "work" in brief["active_domains"] and "family" in brief["active_domains"]
    assert brief["estimated_tokens"] <= 600


def test_section_update_supersede_and_git_revert(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)

    # 1. Create father card
    c1 = svc.write(
        action="create",
        id="person-father",
        title="父亲健康档案",
        doc_type="person",
        domain="family",
        aliases=["父亲", "我爸", "老爸"],
        meta={"allergies": ["青霉素"], "current_medications": ["缬沙坦 80mg"]},
        content="## 近期就医\n- 2026-10 复诊换药。\n\n## 日常提醒\n- 青霉素过敏。\n",
    )
    assert c1["ok"] and c1["version"] == 1 and c1["git_commit"]

    # 2. Surgical append_section preserves other sections untouched
    c2 = svc.write(
        action="append_section",
        id="person-father",
        section="近期就医",
        content="- 2026-12 复诊调量至 160mg。",
        meta={"current_medications": ["缬沙坦 160mg"]},
        reason="复诊加量",
    )
    assert c2["ok"] and c2["version"] == 2
    read_after = svc.read(ids=["person-father"])
    body = read_after["documents"][0]["content"]
    assert "2026-10 复诊换药" in body
    assert "2026-12 复诊调量至 160mg" in body
    assert "青霉素过敏" in body

    # 3. Git history & revert back to v1
    hist = svc.history(id="person-father", action="log")
    assert hist["ok"] and len(hist["commits"]) >= 2
    diff = svc.history(id="person-father", action="diff")
    assert "160mg" in diff["diff"]

    rev = svc.history(id="person-father", action="revert")
    assert rev["ok"]
    read_reverted = svc.read(ids=["person-father"])
    assert "160mg" not in read_reverted["documents"][0]["content"]

    # 4. Supersede old fact hides old doc from default search
    old = svc.write(
        action="create",
        id="asset-db-old",
        title="测试库旧端口配置",
        doc_type="service",
        domain="work",
        aliases=["测试库端口"],
        content="Postgres 端口是 5432。\n",
    )
    assert old["ok"]
    new = svc.write(
        action="supersede",
        supersedes="asset-db-old",
        title="测试库新端口配置",
        doc_type="service",
        domain="work",
        aliases=["测试库端口"],
        content="Postgres 端口已迁移至 5433。\n",
        reason="端口迁移",
    )
    assert new["ok"] and new["superseded_id"] == "asset-db-old"

    search_default = svc.search(queries=["测试库端口 Postgres"])
    hit_ids = [r["id"] for r in search_default["results"]]
    assert new["id"] in hit_ids
    assert "asset-db-old" not in hit_ids

    search_with_hist = svc.search(queries=["测试库端口 5432"], include_history=True)
    hist_ids = [r["id"] for r in search_with_hist["results"]]
    assert "asset-db-old" in hist_ids


def test_default_home_dir_and_caddyfile_rendering(tmp_path: Path, monkeypatch) -> None:
    from mirrorbrain.config import default_config_path, default_home_dir, render_caddyfile

    custom_home = tmp_path / ".mirrorbrain-test"
    monkeypatch.setenv("MIRRORBRAIN_HOME", str(custom_home))
    assert default_home_dir() == custom_home.resolve()
    assert default_config_path() == custom_home.resolve() / "config.yaml"

    local_cfg, local_url = render_caddyfile(upstream_port=8765, local_https_port=8443)
    assert local_url == "https://localhost:8443"
    assert "tls internal" in local_cfg
    assert "reverse_proxy 127.0.0.1:8765" in local_cfg

    pub_cfg, pub_url = render_caddyfile(upstream_port=8765, domain="brain.example.com")
    assert pub_url == "https://brain.example.com"
    assert "brain.example.com {" in pub_cfg
    assert "Strict-Transport-Security" in pub_cfg

    cf_cfg, cf_url = render_caddyfile(
        upstream_port=8765, domain="brain.example.com", https_port=8443, dns_provider="cloudflare"
    )
    assert cf_url == "https://brain.example.com:8443"
    assert "https://brain.example.com:8443 {" in cf_cfg
    assert "dns cloudflare {env.CF_API_TOKEN}" in cf_cfg


def test_pre_write_and_pre_revert_manual_dirty_snapshots(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    created = svc.write(
        action="create",
        id="note-ops",
        title="运维备忘",
        doc_type="knowledge",
        domain="work",
        content="## 部署\n- 初始版本 v1。\n",
    )
    assert created["ok"]
    note_path = svc.vault_root / created["rel_path"]

    # Create an unrelated uncommitted manual note to prove scoped commits never sweep it in
    unrelated = svc.vault_root / "05_knowledge" / "unrelated-draft.md"
    write_text_atomic(unrelated, "# 未完成草稿\n\n还在写。\n")

    # Simulate manual Obsidian edit directly on note_path (uncommitted)
    raw = note_path.read_text(encoding="utf-8")
    write_text_atomic(note_path, raw.rstrip() + "\n- 手动补充：发布前检查端口。\n")
    assert svc.git.has_uncommitted_changes(created["rel_path"])

    # AI appends a section -> must snapshot manual edit first, preserving it in Git history
    updated = svc.write(
        action="append_section",
        id="note-ops",
        section="部署",
        content="- AI 补充：开启健康检查。",
        reason="补充健康检查",
    )
    assert updated["ok"]
    assert updated.get("manual_snapshot_commit")
    assert svc.git.has_uncommitted_changes("05_knowledge/unrelated-draft.md")  # untouched!

    hist = svc.history(id="note-ops", action="log", limit=10)
    msgs = [c["message"] for c in hist["commits"]]
    assert any("manual: snapshot (before append_section note-ops)" in m for m in msgs)

    # Simulate a second manual edit, then AI runs revert -> manual edit is snapshotted and recoverable!
    raw2 = note_path.read_text(encoding="utf-8")
    write_text_atomic(note_path, raw2.rstrip() + "\n- 手改珍贵内容_v3。\n")
    rev = svc.history(id="note-ops", action="revert")
    assert rev["ok"]
    snap_commit = rev.get("manual_snapshot_commit")
    assert snap_commit
    assert "手改珍贵内容_v3" not in note_path.read_text(encoding="utf-8")

    # Recover the manually edited version losslessly using its snapshot commit
    recover = svc.history(id="note-ops", action="revert", target_commit=snap_commit)
    assert recover["ok"]
    assert "手改珍贵内容_v3" in note_path.read_text(encoding="utf-8")


def test_watcher_idle_manual_snapshot_and_zero_git_when_idle(tmp_path: Path) -> None:
    import time

    from mirrorbrain.watcher import VaultWatcher

    svc = _make_service(tmp_path)
    # Seed initial git commit so repo has HEAD
    svc.write(
        action="create",
        id="note-seed",
        title="种子笔记",
        doc_type="knowledge",
        content="初始内容。\n",
    )

    watcher = VaultWatcher(
        svc.indexer,
        git=svc.git,
        debounce_seconds=0.1,
        poll_seconds=30.0,
        manual_snapshot_idle_seconds=0.45,
    )

    # Idle check: flush_manual_snapshots must invoke zero git subprocess calls when nothing is dirty
    git_calls = 0
    orig_run_git = svc.git._run_git

    def _counting_git(*args, **kwargs):
        nonlocal git_calls
        git_calls += 1
        return orig_run_git(*args, **kwargs)

    svc.git._run_git = _counting_git  # type: ignore[method-assign]
    assert watcher.flush_manual_snapshots(force=False) is None
    assert git_calls == 0
    svc.git._run_git = orig_run_git  # type: ignore[method-assign]

    watcher.start()
    try:
        manual_file = svc.vault_root / "05_knowledge" / "obsidian-manual.md"
        original_text = "# Obsidian 手写笔记\n\n完全不带 frontmatter 的正文。\n"
        write_text_atomic(manual_file, original_text)

        # Wait for debounce + idle auto-snapshot (0.1s + 0.45s)
        deadline = time.time() + 5.0
        committed = False
        while time.time() < deadline:
            log = svc.git.file_log("05_knowledge/obsidian-manual.md", limit=5)
            if log and any("manual: edit 05_knowledge/obsidian-manual.md" in e.message for e in log):
                committed = True
                break
            time.sleep(0.15)

        assert committed, "VaultWatcher did not auto-snapshot idle manual edit to Git"
        # File content on disk must NEVER be rewritten or mutated by auto-snapshot
        assert manual_file.read_text(encoding="utf-8") == original_text
        assert not svc.git.has_uncommitted_changes("05_knowledge/obsidian-manual.md")

        # Manual delete should also be snapshotted cleanly after idle window
        manual_file.unlink()
        deadline = time.time() + 5.0
        deleted_committed = False
        while time.time() < deadline:
            if not svc.git.has_uncommitted_changes("05_knowledge/obsidian-manual.md"):
                log = svc.git.file_log("05_knowledge/obsidian-manual.md", limit=5)
                if len(log) >= 2:
                    deleted_committed = True
                    break
            time.sleep(0.15)
        assert deleted_committed, "VaultWatcher did not snapshot manual file deletion"
    finally:
        watcher.stop()


def test_brief_index_map_includes_and_truncates_knowledge(tmp_path: Path) -> None:
    vault_dir = tmp_path / "vault"
    cfg = MirrorBrainConfig(vault_path=str(vault_dir))
    cfg.retrieval.brief_knowledge_limit = 5
    svc = MirrorBrainService(cfg, vault_dir)

    svc.write(
        action="create",
        id="me-persona",
        title="核心规范",
        doc_type="self",
        domain="all",
        brief=True,
        content="## 原则\n核心简报正文必须完整保留，不能被海量知识目录挤占截断。\n",
    )

    # Seed 8 knowledge notes including subfolder notes under 05_knowledge/ideas/
    for i in range(1, 7):
        p = svc.vault_root / "05_knowledge" / f"sop-{i:02d}.md"
        write_text_atomic(
            p,
            f"---\nid: know-sop-{i:02d}\ntype: knowledge\ntitle: SOP规范{i:02d}\ndomain: all\n"
            f"updated_at: '2026-12-0{i}T10:00:00+08:00'\n---\n# SOP规范{i:02d}\n\n内容 {i}。\n",
        )
    idea_file = svc.vault_root / "05_knowledge" / "ideas" / "voice-idea.md"
    write_text_atomic(
        idea_file,
        "---\nid: know-idea-voice\ntype: knowledge\ntitle: 语音灵感采集器\ndomain: self\n"
        "aliases:\n- 语音灵感采集器\nupdated_at: '2026-12-17T16:00:00+08:00'\n---\n# 语音灵感采集器\n\n脑洞。\n",
    )
    idea_file2 = svc.vault_root / "05_knowledge" / "ideas" / "inbox.md"
    write_text_atomic(
        idea_file2,
        "---\nid: know-idea-inbox\ntype: knowledge\ntitle: 灵感收集箱\ndomain: self\n"
        "aliases:\n- 灵感收集箱\nupdated_at: '2026-12-17T15:00:00+08:00'\n---\n# 灵感收集箱\n\n碎想法。\n",
    )
    svc.indexer.sync_diff()

    brief = svc.brief()
    k_list = brief["index_map"]["knowledge"]
    # 5 shown + 1 truncation footer = 6 items total, most recent ideas first with subfolder prefix
    assert k_list[0] == "self: ideas/语音灵感采集器"
    assert k_list[1] == "self: ideas/灵感收集箱"
    assert len(k_list) == 6
    assert k_list[-1] == "... (+3 more; use mirror_search)"
    # Self brief block preserved intact
    assert "不能被海量知识目录挤占截断" in brief["self"][0]["content"]
    assert brief["estimated_tokens"] <= cfg.retrieval.default_brief_tokens


def test_work_logs_auto_upsert_and_hidden_from_default_search(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    svc.write(
        action="create",
        id="proj-order-service",
        title="订单核心服务",
        doc_type="project",
        domain="work",
        project="order-service",
        aliases=["order-service"],
        content="## 概述\n核心订单服务。\n",
    )

    # 1. First append_section on a new month auto-creates _logs/work/2026-12.md
    r1 = svc.write(
        action="append_section",
        category="_logs",
        doc_type="log",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-18",
        content="- **[[order-service]]**：完成支付幂等锁改造与压测验证（log_secret_marker_991）。",
    )
    assert r1["ok"] and r1["rel_path"] == "_logs/work/2026-12.md" and r1["id"] == "log-work-2026-12"

    # 2. Second append_section on same day even WITHOUT passing `id` appends instead of overwriting
    r2 = svc.write(
        action="append_section",
        category="_logs",
        domain="work",
        section="2026-12-18",
        content="- **order-service**：排查并修复回调超时重试 bug。",
    )
    assert r2["ok"] and r2["rel_path"] == "_logs/work/2026-12.md" and r2["version"] == 2

    # 3. Next day appends a new ## section cleanly
    r3 = svc.write(
        action="append_section",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-19",
        content="- **order-service**：发布生产 v2.4 并完成监控巡检。",
    )
    assert r3["ok"] and r3["version"] == 3

    # 4. Excluded from mirror_brief and default mirror_search (including 2-hop backlinks!)
    brief = svc.brief()
    assert "log-work-2026-12" not in str(brief)
    assert "2026-12" not in str(brief["index_map"])

    s_default = svc.search(queries=["log_secret_marker_991"])
    assert s_default["results"] == []
    s_hop = svc.search(queries=["order-service"])
    assert all(h["category"] != "_logs" for h in s_hop["results"])

    # 5. Excluded from trace_project backlinks too
    traced = svc.lookup(action="trace_project", project="order-service")
    assert all(x["category"] != "_logs" for x in traced["linked_knowledge"])

    # 6. Explicitly retrievable for weekly/annual reporting via lookup, scoped search, and read
    listed = svc.lookup(action="list", resource_type="log")
    assert listed["count"] == 1 and listed["items"][0]["id"] == "log-work-2026-12"

    s_explicit = svc.search(queries=["log_secret_marker_991"], categories=["_logs"])
    assert len(s_explicit["results"]) == 1 and s_explicit["results"][0]["id"] == "log-work-2026-12"

    day_read = svc.read(ids=["log-work-2026-12"], section="2026-12-18")
    day_text = day_read["documents"][0]["content"]
    assert "支付幂等锁改造" in day_text and "回调超时重试" in day_text
    assert "发布生产 v2.4" not in day_text


def test_work_logs_cross_day_consolidation_and_dedup(tmp_path: Path) -> None:
    vault_dir = tmp_path / "vault"
    cfg = MirrorBrainConfig(vault_path=str(vault_dir))
    svc = MirrorBrainService(cfg, vault_dir)

    # Day 1: two entries + one verbatim duplicate
    r1 = svc.write(
        action="append_section",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-29",
        content="- **法律评测中心（legal-eval-demo）**：完成 35 场实验并输出报告",
    )
    assert r1["ok"] and "pending_consolidation" not in r1

    # Verbatim duplicate on same day is skipped cleanly without bumping version
    r_dup = svc.write(
        action="append_section",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-29",
        content="- **法律评测中心（legal-eval-demo）**：完成 35 场实验并输出报告",
    )
    assert r_dup["ok"] and r_dup.get("deduplicated") is True
    assert r_dup["version"] == r1["version"]

    r2 = svc.write(
        action="append_section",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-29",
        content="- **legal-eval-demo（MR 合并）**：合入 MR !2 并同步 35 场实验报告",
    )
    assert r2["ok"] and "pending_consolidation" not in r2

    # Day 2 (Window A): first write triggers pending_consolidation for 2026-12-29
    r_day2_a = svc.write(
        action="append_section",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-30",
        content="- **legal-eval-demo**：落地通用低方差评估引擎",
    )
    assert r_day2_a["ok"]
    pending = r_day2_a.get("pending_consolidation")
    assert pending is not None
    assert pending["id"] == "log-work-2026-12"
    assert pending["section"] == "2026-12-29"
    assert pending["entry_count"] == 2
    assert "35 场实验" in pending["content"]

    # Day 2 (Window B concurrent): active lease prevents duplicate consolidation prompt
    r_day2_b = svc.write(
        action="append_section",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-30",
        content="- **hiray-harness**：排查云桌面预览白名单",
    )
    assert r_day2_b["ok"]
    assert "pending_consolidation" not in r_day2_b

    # Window A writes back consolidated 2026-12-29 with unified project label (allowed under lease)
    r_cons = svc.write(
        action="update",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-29",
        content="- **legal-eval-demo**：完成 35 场实验并输出报告，经 MR !2 合入 main",
    )
    assert r_cons["ok"]
    assert r_cons.get("consolidated_date") == "2026-12-29"

    # Subsequent write on Day 2 (or after lease cleared) never re-prompts 2026-12-29
    r_day2_c = svc.write(
        action="append_section",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-30",
        content="- **legal-eval-demo**：完成 thinking_token_budget 调优",
    )
    assert r_day2_c["ok"]
    assert "pending_consolidation" not in r_day2_c

    # Cross-month rollover: writing 2027-01-01 creates 2027-01.md and picks up unconsolidated 2026-12-30
    r_jan = svc.write(
        action="append_section",
        category="_logs",
        id="log-work-2027-01",
        domain="work",
        section="2027-01-01",
        content="- **hiray-harness**：新年巡检正常",
    )
    assert r_jan["ok"]
    jan_pending = r_jan.get("pending_consolidation")
    assert jan_pending is not None
    assert jan_pending["id"] == "log-work-2026-12"
    assert jan_pending["section"] == "2026-12-30"
    assert jan_pending["entry_count"] == 3
