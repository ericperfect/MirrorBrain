"""End-to-end Streamable HTTP MCP tests: auth, domain isolation, trigger descriptions, and tool calls."""

import json
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn

from mirrorbrain.config import (
    MirrorBrainConfig,
    TokenConfig,
    TriggerPolicyConfig,
    hash_token,
    save_config,
)
from mirrorbrain.mcp_server import create_fastmcp, create_http_app
from mirrorbrain.service import MirrorBrainService


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture()
def live_mcp_server(tmp_path: Path):
    vault_dir = tmp_path / "vault"
    master_tok = "mb_test_master_token_12345"
    family_tok = "mb_test_family_only_67890"

    cfg = MirrorBrainConfig(
        vault_path=str(vault_dir),
        tokens=[
            TokenConfig(
                name="master",
                token_hash=hash_token(master_tok),
                allowed_domains=["*"],
                permissions=["read", "write", "admin"],
            ),
            TokenConfig(
                name="family-phone",
                token_hash=hash_token(family_tok),
                allowed_domains=["family", "life"],
                permissions=["read"],
            ),
        ],
        trigger_policy=TriggerPolicyConfig(
            mode="strict",
            bootstrap_brief="on_work_task",
            keywords=["个人数字智库", "MirrorBrain"],
            write_keywords=["记到个人数字智库"],
        ),
    )
    svc = MirrorBrainService(cfg, vault_dir)
    svc.write(
        action="create",
        id="asset-dev-box",
        title="公司开发机 dev-box",
        doc_type="server",
        domain="work",
        aliases=["dev-box"],
        content="ssh dev-box 公司内网机。\n",
    )
    svc.write(
        action="create",
        id="person-father",
        title="父亲档案",
        doc_type="person",
        domain="family",
        aliases=["我爸"],
        meta={"allergies": ["青霉素"]},
        content="高血压，青霉素过敏。\n",
    )

    port = _free_port()
    app = create_http_app(svc, enable_watcher=False)
    uv_cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(uv_cfg)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 8.0
    while time.time() < deadline:
        try:
            r = httpx.get(f"{base_url}/health", timeout=0.5)
            if r.status_code == 200:
                break
        except Exception:
            time.sleep(0.1)

    yield base_url, master_tok, family_tok

    server.should_exit = True
    thread.join(timeout=3.0)


def _rpc(client: httpx.Client, url: str, token: str | None, method: str, params: dict | None = None, req_id: int = 1) -> httpx.Response:
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
    return client.post(f"{url}/mcp", headers=headers, json=payload)


def test_http_auth_trigger_descriptions_and_domain_isolation(live_mcp_server) -> None:
    base_url, master_tok, family_tok = live_mcp_server
    with httpx.Client(timeout=10.0) as client:
        # 1. Health endpoint open without auth
        h = client.get(f"{base_url}/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        # 2. Missing or invalid token rejected with 401
        r_unauth = _rpc(client, base_url, None, "tools/list")
        assert r_unauth.status_code == 401
        r_bad = _rpc(client, base_url, "wrong-token", "tools/list")
        assert r_bad.status_code == 401

        # 3. Initialize returns dynamic instructions with configured trigger keywords
        r_init = _rpc(
            client,
            base_url,
            master_tok,
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "0.1"},
            },
        )
        assert r_init.status_code == 200
        init_body = r_init.json()
        instr = init_body["result"]["instructions"]
        assert "个人数字智库" in instr
        assert "STRICT TRIGGER GATE" in instr
        # Fixed 5-bucket vault schema & routing semantics are always injected at handshake
        assert "FIXED VAULT SCHEMA" in instr
        for bucket in ("01_me", "02_people", "03_projects", "04_assets", "05_knowledge"):
            assert bucket in instr
        assert "brief:true" in instr
        assert "NEVER mix with 01_me" in instr
        assert "_project.md" in instr
        assert "BEFORE running shell commands" in instr
        assert "SELF-HEALING" in instr
        assert "_logs" in instr

        # 4. tools/list returns exactly 6 tools with injected trigger keywords & fixed bucket schema
        r_tools = _rpc(client, base_url, master_tok, "tools/list", req_id=2)
        assert r_tools.status_code == 200
        tools = r_tools.json()["result"]["tools"]
        names = {t["name"] for t in tools}
        assert names == {
            "mirror_brief",
            "mirror_lookup",
            "mirror_search",
            "mirror_read",
            "mirror_write",
            "mirror_history",
        }
        brief_tool = next(t for t in tools if t["name"] == "mirror_brief")
        assert "BEFORE running shell commands" in brief_tool["description"]
        assert "even after greetings" in brief_tool["description"]
        search_tool = next(t for t in tools if t["name"] == "mirror_search")
        assert "个人数字智库" in search_tool["description"]
        search_props = search_tool["inputSchema"]["properties"]
        for scope_param in ("categories", "path_prefix", "tags", "domain", "project"):
            assert scope_param in search_props
            assert search_props[scope_param].get("description")
        assert "04_assets" in search_props["categories"]["description"]
        lookup_tool = next(t for t in tools if t["name"] == "mirror_lookup")
        assert "path_prefix" in lookup_tool["inputSchema"]["properties"]
        write_tool = next(t for t in tools if t["name"] == "mirror_write")
        assert "04_assets" in write_tool["description"]
        assert "mirror-card-templates" in write_tool["description"]
        assert "wrong/outdated" in write_tool["description"]
        assert "category='_logs'" in write_tool["description"]
        cat_desc = write_tool["inputSchema"]["properties"]["category"]["description"]
        for bucket in ("01_me", "02_people", "03_projects", "04_assets", "05_knowledge"):
            assert bucket in cat_desc

        # 5. Master token sees work server `dev-box`
        r_master_dev = _rpc(
            client,
            base_url,
            master_tok,
            "tools/call",
            {"name": "mirror_lookup", "arguments": {"action": "get", "alias": "dev-box"}},
            req_id=3,
        )
        assert r_master_dev.status_code == 200
        master_data = json.loads(r_master_dev.json()["result"]["content"][0]["text"])
        assert master_data["found"] is True

        # 6. Restricted family token sees `我爸` but CANNOT see `dev-box` (work) and CANNOT write
        r_fam_father = _rpc(
            client,
            base_url,
            family_tok,
            "tools/call",
            {"name": "mirror_lookup", "arguments": {"action": "get", "alias": "我爸"}},
            req_id=4,
        )
        fam_father = json.loads(r_fam_father.json()["result"]["content"][0]["text"])
        assert fam_father["found"] is True

        r_fam_dev = _rpc(
            client,
            base_url,
            family_tok,
            "tools/call",
            {"name": "mirror_lookup", "arguments": {"action": "get", "alias": "dev-box"}},
            req_id=5,
        )
        fam_dev = json.loads(r_fam_dev.json()["result"]["content"][0]["text"])
        assert fam_dev["found"] is False

        r_fam_write = _rpc(
            client,
            base_url,
            family_tok,
            "tools/call",
            {
                "name": "mirror_write",
                "arguments": {"action": "create", "title": "test", "content": "x", "domain": "life"},
            },
            req_id=6,
        )
        fam_write = json.loads(r_fam_write.json()["result"]["content"][0]["text"])
        assert fam_write["ok"] is False

        # 7. Secret Guard blocks unconfirmed secret, then succeeds with allow_secrets=true
        r_sec_block = _rpc(
            client,
            base_url,
            master_tok,
            "tools/call",
            {
                "name": "mirror_write",
                "arguments": {
                    "action": "create",
                    "title": "测试库密码备忘",
                    "content": "password: dev_only_pwd_123",
                    "domain": "life",
                },
            },
            req_id=7,
        )
        sec_block = json.loads(r_sec_block.json()["result"]["content"][0]["text"])
        assert sec_block["ok"] is False
        assert sec_block["blocked_by"] == "secret_guard"

        r_sec_ok = _rpc(
            client,
            base_url,
            master_tok,
            "tools/call",
            {
                "name": "mirror_write",
                "arguments": {
                    "action": "create",
                    "title": "测试库密码备忘",
                    "content": "password: dev_only_pwd_123",
                    "domain": "life",
                    "allow_secrets": True,
                },
            },
            req_id=8,
        )
        sec_ok = json.loads(r_sec_ok.json()["result"]["content"][0]["text"])
        assert sec_ok["ok"] is True


def test_custom_domains_injected_into_mcp_schema(tmp_path: Path) -> None:
    """Verify configured domain labels & descriptions dynamically inject into MCP instructions and tool schemas."""
    cfg = MirrorBrainConfig(
        vault_path=str(tmp_path / "vault"),
        domains={
            "all": "通用知识",
            "work": "主业研发",
            "side": "独立接单",
            "study": "学习笔记",
        },
    )
    cfg_path = tmp_path / "config.yaml"
    vault_root = cfg.resolve_vault_path(cfg_path)
    vault_root.mkdir(parents=True, exist_ok=True)
    save_config(cfg, cfg_path)

    service = MirrorBrainService(cfg, vault_root)
    mcp = create_fastmcp(service)
    assert "side (独立接单)" in (mcp.instructions or "")
    assert "study (学习笔记)" in (mcp.instructions or "")

    from mirrorbrain.mcp_server import (
        build_vault_schema_guide,
        format_domains_filter_hint,
        format_domains_summary,
    )

    guide = build_vault_schema_guide(cfg.domains)
    assert "DOMAINS: all (通用知识) | work (主业研发) | side (独立接单) | study (学习笔记) (or custom)." in guide
    assert format_domains_filter_hint(cfg.domains) == "work | side | study"
    assert "study (学习笔记)" in format_domains_summary(cfg.domains)


def test_logs_pure_append_replace_line_and_overwrite_guard(tmp_path: Path) -> None:
    """Verify append_section is pure append, replace_line edits/deletes exactly 1 line, and update guards drops."""
    cfg = MirrorBrainConfig(vault_path=str(tmp_path / "vault"))
    cfg_path = tmp_path / "config.yaml"
    vault_root = cfg.resolve_vault_path(cfg_path)
    vault_root.mkdir(parents=True, exist_ok=True)
    save_config(cfg, cfg_path)
    service = MirrorBrainService(cfg, vault_root)

    r1 = service.write(
        action="append_section",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-22",
        content="- **project-a**：完成初版接口",
    )
    assert r1["ok"] is True

    # Pure append allows multiple entries for the same project on the same day
    r2 = service.write(
        action="append_section",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-22",
        content="- **project-a**：补充全量单测",
    )
    assert r2["ok"] is True

    r3 = service.write(
        action="append_section",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-22",
        content="- **project-b**：修复线上鉴权",
    )
    assert r3["ok"] is True

    doc = service.read(ids=["log-work-2026-12"], section="2026-12-22")["documents"][0]["content"]
    assert doc.count("**project-a**") == 2
    assert "完成初版接口" in doc
    assert "补充全量单测" in doc
    assert "修复线上鉴权" in doc

    # Ambiguous replace_line must fail safely without modifying anything
    amb = service.write(
        action="replace_line",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-22",
        match="project-a",
        content="- **project-a**：不应写入",
    )
    assert amb["ok"] is False
    assert "Ambiguous match" in amb["error"]

    # Unique replace_line updates exactly that one line
    rep = service.write(
        action="replace_line",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-22",
        match="完成初版接口",
        content="- **project-a**：完成初版接口与文档",
    )
    assert rep["ok"] is True
    assert "完成初版接口" in rep["replaced_line"]

    # Unique replace_line with blank content deletes only that one line
    deleted = service.write(
        action="replace_line",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-22",
        match="补充全量单测",
        content="",
    )
    assert deleted["ok"] is True

    doc_after = service.read(ids=["log-work-2026-12"], section="2026-12-22")["documents"][0]["content"]
    assert "完成初版接口与文档" in doc_after
    assert "补充全量单测" not in doc_after
    assert "修复线上鉴权" in doc_after

    # Direct update dropping project-b must still be blocked
    blocked = service.write(
        action="update",
        category="_logs",
        id="log-work-2026-12",
        domain="work",
        section="2026-12-22",
        content="- **project-a**：只保留 A",
    )
    assert blocked["ok"] is False
    assert blocked["blocked_by"] == "log_overwrite_guard"
    assert blocked["missing_projects"] == ["project-b"]
