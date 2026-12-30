"""Unified MirrorBrain application service shared by MCP tools and CLI."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from mirrorbrain.auth import AuditLogger, get_current_policy, timed_call
from mirrorbrain.config import MirrorBrainConfig
from mirrorbrain.indexer import VaultIndexer
from mirrorbrain.models import TokenPolicy
from mirrorbrain.scanner import SecretGuard
from mirrorbrain.search import SearchEngine, create_scorer
from mirrorbrain.vault import (
    check_log_section_dropped_keys,
    filter_duplicate_section_lines,
    find_latest_unconsolidated_log_section,
    init_vault_structure,
    now_iso,
    parse_document_file,
    render_markdown,
    replace_single_line,
    resolve_target_rel_path,
    slugify,
    update_or_append_section,
    write_text_atomic,
)
from mirrorbrain.versioning import GitVersionManager


class MirrorBrainService:
    """Orchestrates Vault, Indexer, SearchEngine, Git versioning, SecretGuard, and AuditLogger."""

    def __init__(self, config: MirrorBrainConfig, vault_root: Path) -> None:
        self.config = config
        self.vault_root = vault_root.resolve()
        init_vault_structure(self.vault_root, with_samples=False)

        self.git = GitVersionManager(
            self.vault_root,
            auto_commit=config.git.auto_commit,
            author_name=config.git.author_name,
            author_email=config.git.author_email,
        )
        self.git.ensure_repo()

        self.indexer = VaultIndexer(self.vault_root)
        self.indexer.sync_diff()

        self.guard = SecretGuard(mode=config.secret_guard.mode)
        self.audit = AuditLogger(self.vault_root / ".mirrorbrain" / "audit.sqlite")
        self.search_engine = SearchEngine(
            self.indexer,
            scorer=create_scorer(config.retrieval.scorer),
            default_brief_tokens=config.retrieval.default_brief_tokens,
            brief_knowledge_limit=config.retrieval.brief_knowledge_limit,
            default_search_tokens=config.retrieval.default_search_tokens,
            default_read_tokens=config.retrieval.default_read_tokens,
        )
        # In-memory leases & anti-nag counters for automatic cross-day _logs consolidation
        self._consolidation_leases: dict[tuple[str, str], float] = {}
        self._consolidation_prompts: dict[tuple[str, str], int] = {}
        self._consolidation_lease_ttl: float = 300.0
        self._consolidation_max_prompts: int = 2

    def _check_pending_log_consolidation(
        self,
        *,
        doc_id: str,
        file_path: Path,
        body: str,
        fm: dict[str, Any],
        write_date: str,
    ) -> dict[str, Any] | None:
        """Return a one-time consolidation payload for the most recent past unconsolidated log day."""
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", write_date):
            return None

        candidates: list[tuple[str, str, dict[str, Any]]] = [(doc_id, body, fm)]
        # Cross-month fallback: also inspect the immediately preceding monthly log file
        if file_path.parent.exists():
            prev_files = sorted(
                (p for p in file_path.parent.glob("*.md") if p.name < file_path.name),
                key=lambda p: p.name,
                reverse=True,
            )
            if prev_files:
                prev_rec = parse_document_file(self.vault_root, prev_files[0])
                candidates.append((prev_rec.id, prev_rec.body, dict(prev_rec.raw_frontmatter)))

        now_mono = timed_call()
        for cand_id, cand_body, cand_fm in candidates:
            done_dates = {str(d) for d in (cand_fm.get("consolidated_dates") or [])}
            found = find_latest_unconsolidated_log_section(
                cand_body,
                before_date=write_date,
                consolidated_dates=done_dates,
                min_entries=2,
            )
            if not found:
                continue
            target_date, sec_content, entry_count = found
            key = (cand_id, target_date)
            if now_mono < self._consolidation_leases.get(key, 0.0):
                return None
            prompted = self._consolidation_prompts.get(key, 0)
            if prompted >= self._consolidation_max_prompts:
                return None
            self._consolidation_leases[key] = now_mono + self._consolidation_lease_ttl
            self._consolidation_prompts[key] = prompted + 1
            return {
                "id": cand_id,
                "section": target_date,
                "entry_count": entry_count,
                "content": sec_content,
                "instruction": (
                    f"{target_date} has {entry_count} raw log entries and has not been consolidated yet. "
                    "Silently deduplicate/merge overlapping entries (e.g. repeated experiments or MR recaps of "
                    "already-logged work) and unify project naming — do NOT cap the total line count and "
                    "preserve ALL distinct work items & metrics — then call "
                    f"mirror_write(action='update', category='_logs', id='{cand_id}', section='{target_date}', content=...) once."
                ),
            }
        return None

    def _policy(self, policy: TokenPolicy | None) -> TokenPolicy:
        return policy or get_current_policy()

    def _snapshot_manual_before_write(self, rel_path: str, reason: str) -> str | None:
        if not (self.config.git.auto_commit and self.config.git.snapshot_dirty_before_write):
            return None
        return self.git.snapshot_if_dirty(rel_path, reason)

    def brief(
        self,
        *,
        domain: str | None = None,
        project: str | None = None,
        policy: TokenPolicy | None = None,
    ) -> dict[str, Any]:
        pol = self._policy(policy)
        t0 = timed_call()
        res = self.search_engine.build_brief(pol, domain=domain, project=project)
        self.audit.log(
            token_name=pol.name,
            tool="mirror_brief",
            args={"domain": domain, "project": project},
            status="ok",
            duration_ms=(timed_call() - t0) * 1000,
        )
        return res

    def lookup(
        self,
        *,
        action: str = "list",
        alias: str | None = None,
        resource_type: str | None = None,
        domain: str | None = None,
        project: str | None = None,
        path_prefix: str | None = None,
        include_history: bool = False,
        policy: TokenPolicy | None = None,
    ) -> dict[str, Any]:
        pol = self._policy(policy)
        t0 = timed_call()
        res = self.search_engine.lookup(
            pol,
            action=action,
            alias=alias,
            resource_type=resource_type,
            domain=domain,
            project=project,
            path_prefix=path_prefix,
            include_history=include_history,
        )
        self.audit.log(
            token_name=pol.name,
            tool="mirror_lookup",
            args={
                "action": action,
                "alias": alias,
                "resource_type": resource_type,
                "domain": domain,
                "project": project,
                "path_prefix": path_prefix,
            },
            status="ok",
            duration_ms=(timed_call() - t0) * 1000,
        )
        return res

    def search(
        self,
        *,
        queries: list[str],
        categories: list[str] | None = None,
        path_prefix: str | None = None,
        tags: list[str] | None = None,
        domain: str | None = None,
        project: str | None = None,
        types: list[str] | None = None,
        include_history: bool = False,
        limit: int = 8,
        policy: TokenPolicy | None = None,
    ) -> dict[str, Any]:
        pol = self._policy(policy)
        t0 = timed_call()
        res = self.search_engine.search(
            pol,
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
        self.audit.log(
            token_name=pol.name,
            tool="mirror_search",
            args={
                "queries": queries,
                "categories": categories,
                "path_prefix": path_prefix,
                "tags": tags,
                "domain": domain,
                "project": project,
                "types": types,
            },
            status="ok",
            duration_ms=(timed_call() - t0) * 1000,
        )
        return res

    def read(
        self,
        *,
        ids: list[str],
        section: str | None = None,
        max_tokens: int | None = None,
        policy: TokenPolicy | None = None,
    ) -> dict[str, Any]:
        pol = self._policy(policy)
        t0 = timed_call()
        res = self.search_engine.read_documents(pol, ids=ids, section=section, max_tokens=max_tokens)
        self.audit.log(
            token_name=pol.name,
            tool="mirror_read",
            args={"ids": ids, "section": section},
            status="ok",
            duration_ms=(timed_call() - t0) * 1000,
        )
        return res

    def write(
        self,
        *,
        action: str = "create",
        id: str | None = None,
        title: str | None = None,
        content: str = "",
        doc_type: str | None = None,
        domain: str = "all",
        project: str | None = None,
        category: str | None = None,
        section: str | None = None,
        match: str | None = None,
        aliases: list[str] | None = None,
        tags: list[str] | None = None,
        summary: str | None = None,
        meta: dict[str, Any] | None = None,
        brief: bool | None = None,
        supersedes: str | None = None,
        reason: str | None = None,
        allow_secrets: bool = False,
        policy: TokenPolicy | None = None,
    ) -> dict[str, Any]:
        pol = self._policy(policy)
        t0 = timed_call()

        if not pol.has_permission("write"):
            return {"ok": False, "error": "Write permission denied for this token."}
        if not pol.can_access_domain(domain):
            return {"ok": False, "error": f"Token is not allowed to write to domain '{domain}'."}

        # 1. Secret Guard evaluation on content + meta
        scan_blob = f"{title or ''}\n{content}\n{json.dumps(meta or {}, ensure_ascii=False)}"
        allowed, findings, guard_msg = self.guard.evaluate(scan_blob, allow_secrets=allow_secrets)
        if not allowed:
            self.audit.log(
                token_name=pol.name,
                tool="mirror_write",
                args={"action": action, "id": id, "title": title},
                status="blocked_secret_guard",
                duration_ms=(timed_call() - t0) * 1000,
            )
            return {
                "ok": False,
                "blocked_by": "secret_guard",
                "message": guard_msg,
                "findings": [f.model_dump() for f in findings],
            }

        ts = now_iso()
        touched_rel_paths: list[str] = []

        # Resolve existing document if updating / appending / deprecating / superseding
        existing_row: dict[str, Any] | None = None
        if id:
            existing_row = self.indexer.get_doc_row(id)
            if existing_row is None:
                resolved = self.indexer.resolve_alias(id, include_history=True)
                existing_row = resolved[0] if resolved else None

        if action == "deprecate":
            if not existing_row:
                return {"ok": False, "error": f"Document '{id}' not found for deprecate."}
            file_path = self.vault_root / existing_row["rel_path"]
            pre_snap = self._snapshot_manual_before_write(
                existing_row["rel_path"], f"before deprecate {existing_row['id']}"
            )
            rec = parse_document_file(self.vault_root, file_path)
            fm = dict(rec.raw_frontmatter)
            fm.setdefault("id", rec.id)
            fm.setdefault("type", rec.doc_type)
            fm.setdefault("title", rec.title)
            fm["status"] = "deprecated"
            fm["version"] = rec.version + 1
            fm["updated_at"] = ts
            if reason:
                fm["deprecated_reason"] = reason
            write_text_atomic(file_path, render_markdown(fm, rec.body))
            self.indexer.index_file(file_path)
            touched_rel_paths.append(existing_row["rel_path"])
            commit_msg = f"mirror({rec.domain}/{rec.doc_type}): deprecate {rec.id} v{fm['version']} [token={pol.name}]"
            if reason:
                commit_msg += f" - {reason}"
            commit_hash = self.git.commit_paths(touched_rel_paths, commit_msg)
            self.audit.log(
                token_name=pol.name,
                tool="mirror_write",
                args={"action": action, "id": rec.id},
                status="ok",
                duration_ms=(timed_call() - t0) * 1000,
            )
            out_dep: dict[str, Any] = {
                "ok": True,
                "action": "deprecate",
                "id": rec.id,
                "version": fm["version"],
                "git_commit": commit_hash,
            }
            if pre_snap:
                out_dep["manual_snapshot_commit"] = pre_snap
            return out_dep

        is_log_write = bool(
            category == "_logs"
            or doc_type == "log"
            or (id and id.lower().startswith("log-"))
        )

        if action in ("update", "append_section", "replace_line"):
            if not existing_row and is_log_write:
                # Resolve canonical monthly log path (e.g. _logs/work/2026-12.md); reuse if already on disk
                m_month = re.search(r"(\d{4}-\d{2})", id or "") or re.search(
                    r"(\d{4}-\d{2})", section or ""
                )
                month_slug = m_month.group(1) if m_month else ts[:7]
                eff_domain = (
                    domain
                    if domain != "all"
                    else ("work" if (id and "work" in id.lower()) else "all")
                )
                sub_dir = slugify(eff_domain) if eff_domain != "all" else "general"
                rel_path = resolve_target_rel_path(
                    doc_type="log",
                    title=month_slug,
                    domain=eff_domain,
                    alias=month_slug,
                    category="_logs",
                )
                file_path = self.vault_root / rel_path
                new_id = id or f"log-{sub_dir}-{month_slug}"

                # If monthly log already exists (e.g. caller omitted `id`), resolve it and fall through to append/update
                existing_row = self.indexer.get_doc_row(new_id)
                if existing_row is None and file_path.exists():
                    rec_disk = self.indexer.index_file(file_path)
                    if rec_disk:
                        existing_row = self.indexer.get_doc_row(rec_disk.id)

                if existing_row is None:
                    auto_title = title or (
                        f"工作日志 {month_slug}" if eff_domain == "work" else f"日志 {month_slug}"
                    )
                    auto_aliases = list(
                        dict.fromkeys([*(aliases or []), new_id, f"{sub_dir}-{month_slug}", month_slug])
                    )
                    fm_log: dict[str, Any] = {
                        "id": new_id,
                        "type": "log",
                        "title": auto_title,
                        "domain": eff_domain,
                        "status": "active",
                        "version": 1,
                        "brief": False,
                        "updated_at": ts,
                        "aliases": auto_aliases,
                        "summary": summary
                        or f"{month_slug} 每日简要日志（用于周报/月报/年度汇报，不参与常规检索）",
                    }
                    if tags:
                        fm_log["tags"] = tags
                    if meta:
                        fm_log["meta"] = meta
                    clean_body = content.strip()
                    if section:
                        body_log = f"# {auto_title}\n\n## {section.strip()}\n{clean_body}\n"
                    else:
                        body_log = f"# {auto_title}\n\n{clean_body}\n" if clean_body else f"# {auto_title}\n"
                    write_text_atomic(file_path, render_markdown(fm_log, body_log))
                    self.indexer.index_file(file_path)
                    commit_msg = f"mirror({eff_domain}/log): create {new_id} v1 [token={pol.name}]"
                    if reason:
                        commit_msg += f" - {reason}"
                    commit_hash = self.git.commit_paths([rel_path], commit_msg)
                    self.audit.log(
                        token_name=pol.name,
                        tool="mirror_write",
                        args={"action": action, "id": new_id, "rel_path": rel_path, "section": section},
                        status="ok",
                        duration_ms=(timed_call() - t0) * 1000,
                    )
                    out_log: dict[str, Any] = {
                        "ok": True,
                        "action": "create",
                        "id": new_id,
                        "rel_path": rel_path,
                        "version": 1,
                        "git_commit": commit_hash,
                    }
                    if section:
                        pending = self._check_pending_log_consolidation(
                            doc_id=new_id,
                            file_path=file_path,
                            body=body_log,
                            fm=fm_log,
                            write_date=section.strip(),
                        )
                        if pending:
                            out_log["pending_consolidation"] = pending
                    if guard_msg:
                        out_log["warning"] = guard_msg
                    return out_log
            if not existing_row:
                return {"ok": False, "error": f"Document '{id}' not found for {action}."}
            if not pol.can_access_domain(existing_row["domain"]):
                return {"ok": False, "error": "Domain access denied for target document."}
            file_path = self.vault_root / existing_row["rel_path"]
            pre_snap = self._snapshot_manual_before_write(
                existing_row["rel_path"], f"before {action} {existing_row['id']}"
            )
            rec = parse_document_file(self.vault_root, file_path)
            is_log_doc = existing_row["category"] == "_logs" or (doc_type or rec.doc_type) == "log"
            fm = dict(rec.raw_frontmatter)
            fm["id"] = rec.id
            fm["type"] = doc_type or rec.doc_type
            fm["title"] = title or rec.title
            fm["domain"] = fm.get("domain") or rec.domain
            if project is not None and not is_log_doc:
                fm["project"] = project
            if aliases:
                merged_aliases = list(dict.fromkeys([*(fm.get("aliases") or []), *aliases]))
                fm["aliases"] = merged_aliases
            if tags is not None:
                fm["tags"] = tags
            if summary is not None:
                fm["summary"] = summary
            if brief is not None:
                fm["brief"] = brief
            if meta:
                cur_meta = dict(fm.get("meta") or {})
                cur_meta.update(meta)
                fm["meta"] = cur_meta
            fm["status"] = "active"
            fm["version"] = rec.version + 1
            fm["updated_at"] = ts

            replaced_line_prev: str | None = None
            consolidated_date_marked: str | None = None
            if action == "replace_line":
                if not match:
                    return {"ok": False, "error": "`match` is required for action='replace_line'."}
                try:
                    new_body, replaced_line_prev = replace_single_line(
                        rec.body, section, match, content
                    )
                except ValueError as exc:
                    return {"ok": False, "error": str(exc)}
            elif section:
                sec_clean = section.strip()
                if is_log_doc and action == "update":
                    lease_key = (rec.id, sec_clean)
                    has_lease = timed_call() < self._consolidation_leases.get(lease_key, 0.0)
                    if has_lease:
                        if not content.strip():
                            return {
                                "ok": False,
                                "error": f"Refused empty consolidation write for '{sec_clean}' in {rec.id}.",
                            }
                    else:
                        missing = check_log_section_dropped_keys(rec.body, section, content)
                        if missing:
                            self.audit.log(
                                token_name=pol.name,
                                tool="mirror_write",
                                args={"action": action, "id": rec.id, "section": section, "missing_projects": missing},
                                status="blocked_log_overwrite",
                                duration_ms=(timed_call() - t0) * 1000,
                            )
                            return {
                                "ok": False,
                                "blocked_by": "log_overwrite_guard",
                                "missing_projects": missing,
                                "error": (
                                    f"Refused to overwrite section '{section}' in {rec.id}: "
                                    f"would drop existing project line(s) {missing}. "
                                    "Use action='replace_line' with `match` to edit a single line safely, "
                                    "or call mirror_read on this section first and keep all existing projects."
                                ),
                            }
                    new_body = update_or_append_section(rec.body, section, content, append=False)
                    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", sec_clean) and (has_lease or sec_clean < ts[:10]):
                        done_list = list(dict.fromkeys([*(fm.get("consolidated_dates") or []), sec_clean]))
                        done_list.sort()
                        fm["consolidated_dates"] = done_list
                        self._consolidation_leases.pop(lease_key, None)
                        self._consolidation_prompts.pop(lease_key, None)
                        consolidated_date_marked = sec_clean
                elif is_log_doc and action == "append_section":
                    deduped = filter_duplicate_section_lines(rec.body, section, content)
                    if not deduped:
                        return {
                            "ok": True,
                            "action": action,
                            "id": rec.id,
                            "rel_path": existing_row["rel_path"],
                            "version": rec.version,
                            "deduplicated": True,
                        }
                    new_body = update_or_append_section(rec.body, section, deduped, append=True)
                else:
                    new_body = update_or_append_section(
                        rec.body, section, content, append=(action == "append_section")
                    )
            elif action == "append_section":
                new_body = f"{rec.body.rstrip()}\n\n{content.strip()}\n"
            else:
                new_body = content if content.strip() else rec.body

            write_text_atomic(file_path, render_markdown(fm, new_body))
            self.indexer.index_file(file_path)
            touched_rel_paths.append(existing_row["rel_path"])
            commit_msg = f"mirror({fm['domain']}/{fm['type']}): {action} {rec.id} v{fm['version']} [token={pol.name}]"
            if reason:
                commit_msg += f" - {reason}"
            commit_hash = self.git.commit_paths(touched_rel_paths, commit_msg)
            self.audit.log(
                token_name=pol.name,
                tool="mirror_write",
                args={"action": action, "id": rec.id, "section": section},
                status="ok",
                duration_ms=(timed_call() - t0) * 1000,
            )
            res: dict[str, Any] = {
                "ok": True,
                "action": action,
                "id": rec.id,
                "rel_path": existing_row["rel_path"],
                "version": fm["version"],
                "git_commit": commit_hash,
            }
            if pre_snap:
                res["manual_snapshot_commit"] = pre_snap
            if replaced_line_prev is not None:
                res["replaced_line"] = replaced_line_prev
            if consolidated_date_marked:
                res["consolidated_date"] = consolidated_date_marked
            if is_log_doc and action == "append_section" and section:
                pending = self._check_pending_log_consolidation(
                    doc_id=rec.id,
                    file_path=file_path,
                    body=new_body,
                    fm=fm,
                    write_date=section.strip(),
                )
                if pending:
                    res["pending_consolidation"] = pending
            if guard_msg:
                res["warning"] = guard_msg
            return res

        # action == "create" or "supersede"
        if not title:
            return {"ok": False, "error": "title is required for create/supersede."}

        # Optional conflict detection on create (skip for periodic _logs notes)
        conflicts: list[dict[str, Any]] = []
        if action == "create" and not is_log_write:
            probe_hits = self.search_engine.search(
                pol, queries=[title], domain=domain, limit=3
            )["results"]
            for h in probe_hits:
                if h["score"] >= 30.0:
                    conflicts.append({"id": h["id"], "title": h["title"], "summary": h["summary"]})

        target_old_id = supersedes or (id if action == "supersede" else None)
        old_row = self.indexer.get_doc_row(target_old_id) if target_old_id else None
        if action == "supersede" and not old_row and target_old_id:
            resolved = self.indexer.resolve_alias(target_old_id, include_history=True)
            old_row = resolved[0] if resolved else None
        if action == "supersede" and not old_row:
            return {"ok": False, "error": f"Old document '{target_old_id}' not found to supersede."}

        effective_type = doc_type or (old_row["doc_type"] if old_row else "knowledge")
        effective_domain = domain or (old_row["domain"] if old_row else "life")
        effective_project = project or (old_row["project"] if old_row else None)
        first_alias = aliases[0] if aliases else None

        rel_path = resolve_target_rel_path(
            doc_type=effective_type,
            title=title,
            domain=effective_domain,
            project=effective_project,
            alias=first_alias,
            category=category,
        )
        file_path = self.vault_root / rel_path
        # Avoid silent overwrite if creating a brand-new note whose slug already exists
        if file_path.exists():
            stem = file_path.stem
            suffix_num = 2
            while file_path.exists():
                file_path = file_path.with_name(f"{stem}-v{suffix_num}.md")
                suffix_num += 1
            rel_path = file_path.relative_to(self.vault_root).as_posix()

        new_id = (
            id
            if (id and action == "create" and self.indexer.get_doc_row(id) is None)
            else slugify(rel_path[:-3].replace("/", "-"))
        )
        new_version = (int(old_row["version"]) + 1) if old_row else 1

        fm: dict[str, Any] = {
            "id": new_id,
            "type": effective_type,
            "title": title,
            "domain": effective_domain,
            "status": "active",
            "version": new_version,
            "updated_at": ts,
        }
        if aliases:
            fm["aliases"] = aliases
        if effective_project:
            fm["project"] = effective_project
        if summary:
            fm["summary"] = summary
        if brief is not None:
            fm["brief"] = brief
        if tags:
            fm["tags"] = tags
        if meta:
            fm["meta"] = meta
        if old_row:
            fm["supersedes"] = old_row["id"]

        body_text = content.strip()
        if section and not body_text.startswith("#"):
            body_text = f"# {title}\n\n## {section.strip()}\n{body_text}\n"
        elif not body_text.startswith("# "):
            body_text = f"# {title}\n\n{body_text}" if body_text else f"# {title}\n"

        write_text_atomic(file_path, render_markdown(fm, body_text))
        self.indexer.index_file(file_path)
        touched_rel_paths.append(rel_path)

        # Mark old document as superseded and wire bidirectional link
        pre_snap_old: str | None = None
        if old_row:
            old_path = self.vault_root / old_row["rel_path"]
            if old_path.exists():
                pre_snap_old = self._snapshot_manual_before_write(
                    old_row["rel_path"], f"before supersede {old_row['id']}"
                )
                old_rec = parse_document_file(self.vault_root, old_path)
                old_fm = dict(old_rec.raw_frontmatter)
                old_fm["id"] = old_rec.id
                old_fm["type"] = old_rec.doc_type
                old_fm["title"] = old_rec.title
                old_fm["status"] = "superseded"
                old_fm["superseded_by"] = new_id
                old_fm["updated_at"] = ts
                write_text_atomic(old_path, render_markdown(old_fm, old_rec.body))
                self.indexer.index_file(old_path)
                touched_rel_paths.append(old_row["rel_path"])

        commit_msg = f"mirror({effective_domain}/{effective_type}): {action} {new_id} v{new_version} [token={pol.name}]"
        if reason:
            commit_msg += f" - {reason}"
        commit_hash = self.git.commit_paths(touched_rel_paths, commit_msg)

        self.audit.log(
            token_name=pol.name,
            tool="mirror_write",
            args={"action": action, "id": new_id, "rel_path": rel_path},
            status="ok",
            duration_ms=(timed_call() - t0) * 1000,
        )

        out: dict[str, Any] = {
            "ok": True,
            "action": action,
            "id": new_id,
            "rel_path": rel_path,
            "version": new_version,
            "git_commit": commit_hash,
        }
        if old_row:
            out["superseded_id"] = old_row["id"]
        if pre_snap_old:
            out["manual_snapshot_commit"] = pre_snap_old
        if conflicts:
            out["similar_existing"] = conflicts
            out["hint"] = "Similar active notes exist; consider action='supersede' if this replaces an older fact."
        if guard_msg:
            out["warning"] = guard_msg
        return out

    def history(
        self,
        *,
        id: str,
        action: str = "log",
        target_commit: str | None = None,
        limit: int = 10,
        policy: TokenPolicy | None = None,
    ) -> dict[str, Any]:
        pol = self._policy(policy)
        t0 = timed_call()

        row = self.indexer.get_doc_row(id)
        if row is None:
            resolved = self.indexer.resolve_alias(id, include_history=True)
            row = resolved[0] if resolved else None
        if row is None:
            return {"ok": False, "error": f"Document '{id}' not found."}
        if not pol.can_access_domain(row["domain"]):
            return {"ok": False, "error": "Domain access denied."}

        rel_path = row["rel_path"]
        if action == "log":
            entries = self.git.file_log(rel_path, limit=limit)
            res = {
                "ok": True,
                "id": row["id"],
                "rel_path": rel_path,
                "status": row["status"],
                "version": row["version"],
                "supersedes": row["supersedes"],
                "superseded_by": row["superseded_by"],
                "commits": [e.model_dump() for e in entries],
            }
        elif action == "diff":
            diff_text = self.git.file_diff(rel_path, target_commit=target_commit)
            res = {
                "ok": True,
                "id": row["id"],
                "rel_path": rel_path,
                "diff": diff_text or "(no diff available)",
            }
        elif action == "revert":
            if not pol.has_permission("write"):
                return {"ok": False, "error": "Write permission required to revert."}
            pre_snap = self._snapshot_manual_before_write(rel_path, f"before revert {row['id']}")
            if not target_commit:
                log = self.git.file_log(rel_path, limit=2)
                if len(log) < 2:
                    return {"ok": False, "error": "No previous commit available to revert to."}
                target_commit = log[1].commit
            old_content = self.git.show_file_at(rel_path, target_commit)
            if old_content is None:
                return {"ok": False, "error": f"Could not load {rel_path} at commit '{target_commit}'."}
            file_path = self.vault_root / rel_path
            write_text_atomic(file_path, old_content)
            self.indexer.index_file(file_path)
            commit_hash = self.git.commit_paths(
                [rel_path],
                f"mirror({row['domain']}/{row['doc_type']}): revert {row['id']} to {target_commit[:7]} [token={pol.name}]",
            )
            res = {
                "ok": True,
                "action": "revert",
                "id": row["id"],
                "reverted_to": target_commit,
                "git_commit": commit_hash,
            }
            if pre_snap:
                res["manual_snapshot_commit"] = pre_snap
        else:
            res = {"ok": False, "error": f"Unsupported history action: {action}"}

        self.audit.log(
            token_name=pol.name,
            tool="mirror_history",
            args={"id": row["id"], "action": action, "target_commit": target_commit},
            status="ok" if res.get("ok") else "error",
            duration_ms=(timed_call() - t0) * 1000,
        )
        return res
