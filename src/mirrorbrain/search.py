"""Three-stage Chinese Agentic SAG2 search, exact lookup, and cloud AGENTS.md brief builder."""

from __future__ import annotations

import json
import re
from typing import Any, Protocol

from mirrorbrain.indexer import VaultIndexer, extract_query_terms
from mirrorbrain.models import SearchHit, TokenPolicy
from mirrorbrain.vault import estimate_tokens, parse_document_file, truncate_to_tokens

_EDGE_WEIGHTS: dict[str, float] = {
    "wikilink_out": 0.38,
    "same_project": 0.34,
    "wikilink_in": 0.28,
    "implicit_mention": 0.22,
}

_IMPLICIT_STOP_ALIASES: set[str] = {
    "home",
    "work",
    "self",
    "side",
    "life",
    "family",
    "now",
    "all",
    "vps",
    "git",
    "web",
    "app",
    "api",
    "dev",
    "test",
    "prod",
    "server",
    "project",
    "note",
}


def _is_high_signal_alias(alias_norm: str) -> bool:
    """Return True if an alias is specific enough for unbracketed implicit entity matching."""
    if not alias_norm or alias_norm in _IMPLICIT_STOP_ALIASES:
        return False
    if alias_norm.isascii():
        return len(alias_norm) >= 3
    return len(alias_norm) >= 2


def _text_mentions_alias(text_low: str, alias_norm: str) -> bool:
    """Word-boundary-safe check for whether plain text mentions a known entity alias."""
    if alias_norm not in text_low:
        return False
    if alias_norm.isascii():
        return bool(re.search(rf"(?<![a-z0-9_]){re.escape(alias_norm)}(?![a-z0-9_])", text_low))
    return True


def _hub_dampening(degree: int) -> float:
    """Penalize super-hub nodes (degree > 2) while leaving focused 1-to-1/1-to-2 links untouched."""
    return 1.0 / (1.0 + 0.18 * max(0, degree - 2))


def _term_in_text(text_low: str, term: str) -> bool:
    """Boundary-aware term containment so short ASCII tokens like 'es' never match inside 'tests'."""
    t = term.lower()
    if not t or t not in text_low:
        return False
    if t.isascii():
        return bool(re.search(rf"(?<![a-z0-9_]){re.escape(t)}(?![a-z0-9_])", text_low))
    return True


def _extract_clause_groups(queries: list[str]) -> list[tuple[str, list[str]]]:
    """Split user queries into (full_clause, sub_terms) pairs to reward exact clauses over partial sub-tokens."""
    groups: list[tuple[str, list[str]]] = []
    for q in queries:
        for clause in q.split():
            c = clause.strip()
            if not c:
                continue
            raw_terms = extract_query_terms(c)
            is_dotted_num = bool(re.fullmatch(r"\d+(?:\.\d+)+", c))
            filtered = [
                t for t in raw_terms if not (is_dotted_num and t.isdigit()) and (not t.isascii() or len(t) >= 2)
            ]
            if filtered:
                groups.append((c.lower(), filtered))
    return groups


def _clause_overlap(text_low: str, clause_groups: list[tuple[str, list[str]]]) -> float:
    """Weighted clause coverage: exact full clause = 1.0, partial sub-token only = 0.35."""
    score = 0.0
    for full_clause, group in clause_groups:
        if _term_in_text(text_low, full_clause):
            score += 1.0
        elif any(_term_in_text(text_low, t) for t in group):
            score += 0.35
    return score


class EvidenceScorer(Protocol):
    """Pluggable SAG2 decision/reranker interface (none | local_reranker | jev_api)."""

    def score(self, query: str, hits: list[SearchHit]) -> list[SearchHit]:
        ...


class NoopScorer:
    """Default zero-API-cost scorer (Agentic SAG2: let the calling LLM judge compact hits)."""

    def score(self, query: str, hits: list[SearchHit]) -> list[SearchHit]:
        return hits


def create_scorer(mode: str = "none") -> EvidenceScorer:
    # v0.1 ships with zero-cost Agentic SAG2; v0.2 plugs in local_reranker / jev_api here.
    return NoopScorer()


def _row_to_meta(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "rel_path": row["rel_path"],
        "category": row["category"],
        "type": row["doc_type"],
        "domain": row["domain"],
        "project": row["project"],
        "title": row["title"],
        "aliases": json.loads(row["aliases_json"]),
        "summary": row["summary"],
        "status": row["status"],
        "version": row["version"],
        "tags": json.loads(row["tags_json"]),
        "meta": json.loads(row["meta_json"]),
        "links": json.loads(row["links_json"]),
        "sections": json.loads(row["sections_json"]),
        "updated_at": row["updated_at"],
    }


def _compact_snippet(text: str, terms: list[str], max_chars: int = 160) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= max_chars:
        return clean
    low = clean.lower()
    pos = -1
    for term in terms:
        idx = low.find(term.lower())
        if idx != -1:
            pos = idx
            break
    if pos <= 0:
        return clean[: max_chars - 1].rstrip() + "…"
    start = max(0, pos - 40)
    end = min(len(clean), start + max_chars)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(clean) else ""
    return f"{prefix}{clean[start:end].strip()}{suffix}"


class SearchEngine:
    """Handles mirror_brief, mirror_lookup, mirror_search (SAG2 2-hop), and mirror_read."""

    def __init__(
        self,
        indexer: VaultIndexer,
        *,
        scorer: EvidenceScorer | None = None,
        default_brief_tokens: int = 600,
        brief_knowledge_limit: int = 12,
        default_search_tokens: int = 1000,
        default_read_tokens: int = 1800,
    ) -> None:
        self.indexer = indexer
        self.vault_root = indexer.vault_root
        self.scorer = scorer or NoopScorer()
        self.default_brief_tokens = default_brief_tokens
        self.brief_knowledge_limit = max(0, int(brief_knowledge_limit))
        self.default_search_tokens = default_search_tokens
        self.default_read_tokens = default_read_tokens

    def build_brief(
        self,
        policy: TokenPolicy,
        *,
        domain: str | None = None,
        project: str | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Synthesize compact Cloud AGENTS.md brief (01_me brief:true + project overrides + index map)."""
        budget = max_tokens or self.default_brief_tokens

        with self.indexer._lock, self.indexer._connect() as conn:
            # 1. Load brief:true documents (strictly excludes brief:false private files and system buckets)
            brief_rows = conn.execute(
                "SELECT * FROM documents "
                "WHERE status = 'active' AND brief = 1 "
                "AND category NOT IN ('_templates', '_logs') "
                "AND doc_type NOT IN ('template', 'log') "
                "ORDER BY rel_path"
            ).fetchall()

            # 2. Load active me(brief:false) / people / projects / assets for compact alias map (names only, zero bodies)
            map_rows = conn.execute(
                """
                SELECT id, category, doc_type, domain, project, title, aliases_json, brief
                FROM documents
                WHERE status = 'active' AND category IN ('01_me', '02_people', '03_projects', '04_assets')
                ORDER BY category, domain, title
                """
            ).fetchall()

            # 2b. Load active 05_knowledge ordered by recency (truncated by count & remaining token budget)
            knowledge_rows = conn.execute(
                """
                SELECT id, rel_path, domain, title, aliases_json, updated_at
                FROM documents
                WHERE status = 'active' AND category = '05_knowledge'
                ORDER BY updated_at DESC, title ASC
                """
            ).fetchall()

            domain_rows = conn.execute(
                "SELECT DISTINCT domain FROM documents "
                "WHERE status = 'active' AND category NOT IN ('_templates', '_logs') "
                "ORDER BY domain"
            ).fetchall()

            # 3. Optional project overrides (03_projects > 01_me inheritance)
            proj_row = None
            if project:
                proj_matches = self.indexer.resolve_alias(project)
                for pm in proj_matches:
                    if pm["category"] == "03_projects" or pm["doc_type"] == "project":
                        proj_row = pm
                        break
                if proj_row is None:
                    r = conn.execute(
                        "SELECT * FROM documents WHERE status = 'active' AND project = ? "
                        "ORDER BY CASE WHEN rel_path LIKE '%_project.md' THEN 0 ELSE 1 END LIMIT 1",
                        (project,),
                    ).fetchone()
                    if r:
                        proj_row = dict(r)

        self_blocks: list[dict[str, str]] = []
        for r in brief_rows:
            if not policy.can_access_domain(r["domain"]):
                continue
            full_path = self.vault_root / r["rel_path"]
            if not full_path.exists():
                continue
            rec = parse_document_file(self.vault_root, full_path)
            self_blocks.append(
                {
                    "id": rec.id,
                    "title": rec.title,
                    "content": rec.body.strip(),
                }
            )

        project_overrides: dict[str, Any] | None = None
        if proj_row and policy.can_access_domain(proj_row["domain"]):
            meta = json.loads(proj_row["meta_json"])
            project_overrides = {
                "project": proj_row["project"] or proj_row["title"],
                "domain": proj_row["domain"],
                "summary": proj_row["summary"],
                "override_habits": meta.get("override_habits", []),
                "repo": meta.get("repo"),
                "branch_rule": meta.get("branch_rule"),
                "links": json.loads(proj_row["links_json"]),
            }

        index_map: dict[str, list[str]] = {
            "me": [],
            "people": [],
            "projects": [],
            "assets": [],
            "knowledge": [],
        }
        seen_proj: set[str] = set()
        for r in map_rows:
            if not policy.can_access_domain(r["domain"]):
                continue
            aliases = json.loads(r["aliases_json"])
            label = "/".join(aliases[:2]) if aliases else r["title"]
            if r["category"] == "01_me" and not r["brief"]:
                index_map["me"].append(f"{r['domain']}: {label}")
            elif r["category"] == "02_people" and r["doc_type"] == "person":
                index_map["people"].append(f"{r['domain']}: {label}")
            elif r["category"] == "03_projects":
                pname = r["project"] or r["title"]
                if pname not in seen_proj:
                    seen_proj.add(pname)
                    index_map["projects"].append(f"{r['domain']}: {pname}")
            elif r["category"] == "04_assets":
                index_map["assets"].append(f"{r['domain']}: {label}")

        active_domains = [
            r["domain"]
            for r in domain_rows
            if r["domain"] and r["domain"] != "all" and policy.can_access_domain(r["domain"])
        ]

        # Populate truncated 05_knowledge entries using remaining token budget so 01_me brief blocks are never squeezed
        accessible_knowledge: list[str] = []
        for r in knowledge_rows:
            if not policy.can_access_domain(r["domain"]):
                continue
            aliases = json.loads(r["aliases_json"])
            raw_label = aliases[0] if aliases else r["title"]
            if len(raw_label) > 28:
                raw_label = raw_label[:27].rstrip() + "…"
            rel_parts = [p for p in r["rel_path"].replace("\\", "/").split("/") if p]
            sub_prefix = f"{'/'.join(rel_parts[1:-1])}/" if len(rel_parts) > 2 else ""
            accessible_knowledge.append(f"{r['domain']}: {sub_prefix}{raw_label}")

        total_knowledge = len(accessible_knowledge)
        base_overhead = estimate_tokens(
            json.dumps(
                {
                    "active_domains": active_domains,
                    "project_overrides": project_overrides,
                    "index_map": index_map,
                },
                ensure_ascii=False,
            )
        )
        block_sizes = [estimate_tokens(b["content"]) for b in self_blocks]
        total_self_needed = sum(block_sizes)

        if total_knowledge > 0 and self.brief_knowledge_limit > 0:
            # Reserve full space for self_blocks; allocate remaining budget (at least 40 tokens) to knowledge titles
            knowledge_budget = max(40, budget - base_overhead - total_self_needed)
            used_k_tokens = 0
            shown_k: list[str] = []
            max_items = min(self.brief_knowledge_limit, total_knowledge)
            for idx, entry in enumerate(accessible_knowledge[:max_items]):
                need = estimate_tokens(entry) + 2
                # Reserve ~14 tokens for truncation footer if more items remain
                has_more_after = (idx + 1) < total_knowledge
                footer_reserve = 14 if has_more_after else 0
                if shown_k and (used_k_tokens + need + footer_reserve) > knowledge_budget:
                    break
                shown_k.append(entry)
                used_k_tokens += need
            if len(shown_k) < total_knowledge:
                shown_k.append(f"... (+{total_knowledge - len(shown_k)} more; use mirror_search)")
            index_map["knowledge"] = shown_k
        elif total_knowledge > 0:
            index_map["knowledge"] = [f"... ({total_knowledge} notes; use mirror_search)"]

        # Enforce token budget across self_blocks while keeping index_map + project_overrides intact
        overhead = estimate_tokens(
            json.dumps(
                {
                    "active_domains": active_domains,
                    "project_overrides": project_overrides,
                    "index_map": index_map,
                },
                ensure_ascii=False,
            )
        )
        remaining = max(160, budget - overhead)
        trimmed_blocks: list[dict[str, str]] = []
        # Allocate budget fairly: shorter blocks take only what they need, leaving extra budget for longer blocks
        total_needed = total_self_needed
        if total_needed <= remaining:
            trimmed_blocks = list(self_blocks)
        else:
            left_budget = remaining
            left_count = len(self_blocks)
            # Sort indices by size ascending so short docs don't waste quota
            alloc: dict[int, int] = {}
            for idx in sorted(range(len(self_blocks)), key=lambda i: block_sizes[i]):
                share = max(80, left_budget // max(1, left_count))
                take = min(block_sizes[idx], share)
                alloc[idx] = take
                left_budget = max(0, left_budget - take)
                left_count -= 1
            for idx, blk in enumerate(self_blocks):
                body_trim, _ = truncate_to_tokens(blk["content"], alloc[idx])
                trimmed_blocks.append({"id": blk["id"], "title": blk["title"], "content": body_trim})

        result: dict[str, Any] = {
            "brief_scope": domain or "all",
            "active_domains": active_domains,
            "self": trimmed_blocks,
            "index_map": index_map,
        }
        if project_overrides:
            result["project_overrides"] = project_overrides
        result["estimated_tokens"] = estimate_tokens(json.dumps(result, ensure_ascii=False))
        return result

    def lookup(
        self,
        policy: TokenPolicy,
        *,
        action: str = "list",
        alias: str | None = None,
        resource_type: str | None = None,
        domain: str | None = None,
        project: str | None = None,
        path_prefix: str | None = None,
        include_history: bool = False,
    ) -> dict[str, Any]:
        """Exact zero-hallucination lookup for people, assets, and project topologies."""
        norm_prefix = (
            path_prefix.replace("\\", "/").strip().strip("/").lower() if path_prefix else None
        )

        def _matches_prefix(rel_path: str) -> bool:
            if not norm_prefix:
                return True
            rp = rel_path.replace("\\", "/").lower()
            return rp == norm_prefix or rp.startswith(f"{norm_prefix}/") or rp.startswith(f"{norm_prefix}.")

        if action == "get":
            if not alias:
                return {"error": "alias is required for action='get'."}
            rows = self.indexer.resolve_alias(alias, include_history=include_history)
            rows = [
                r
                for r in rows
                if policy.can_access_domain(r["domain"]) and _matches_prefix(r["rel_path"])
            ]
            if resource_type:
                rows = [
                    r
                    for r in rows
                    if r["doc_type"] == resource_type or r["category"] == resource_type
                ]
            if domain and domain != "all":
                rows = [r for r in rows if r["domain"] in (domain, "all")]
                rows.sort(key=lambda r: 0 if r["domain"] == domain else 1)
            if not rows:
                return {"found": False, "alias": alias, "matches": []}
            matches = [_row_to_meta(r) for r in rows[:5]]
            return {"found": True, "alias": alias, "matches": matches}

        if action == "trace_project":
            target = project or alias
            if not target:
                return {"error": "project (or alias) is required for action='trace_project'."}
            proj_rows = [
                r
                for r in self.indexer.resolve_alias(target, include_history=include_history)
                if policy.can_access_domain(r["domain"])
            ]
            if not proj_rows:
                with self.indexer._lock, self.indexer._connect() as conn:
                    r = conn.execute(
                        "SELECT * FROM documents WHERE project = ? AND status = 'active' "
                        "ORDER BY CASE WHEN rel_path LIKE '%_project.md' THEN 0 ELSE 1 END LIMIT 1",
                        (target,),
                    ).fetchone()
                    if r and policy.can_access_domain(r["domain"]):
                        proj_rows = [dict(r)]
            if not proj_rows:
                return {"found": False, "project": target}

            proj = proj_rows[0]
            proj_id = proj["id"]
            proj_name = proj["project"] or target

            # Collect all docs belonging to project + 1-hop linked assets/people (bidirectional edges)
            with self.indexer._lock, self.indexer._connect() as conn:
                proj_docs = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM documents WHERE project = ? AND status = 'active'",
                        (proj_name,),
                    ).fetchall()
                    if policy.can_access_domain(r["domain"])
                ]
                out_edges = conn.execute(
                    "SELECT target_norm FROM edges WHERE src_id = ?", (proj_id,)
                ).fetchall()
                in_edges = conn.execute(
                    """
                    SELECT DISTINCT d.*
                    FROM edges e
                    JOIN documents d ON d.id = e.src_id
                    WHERE d.status = 'active' AND e.target_norm IN (
                        SELECT alias_norm FROM aliases WHERE doc_id = ?
                    )
                    """,
                    (proj_id,),
                ).fetchall()

            linked_map: dict[str, dict[str, Any]] = {}
            for e in out_edges:
                for target_row in self.indexer.resolve_alias(e["target_norm"]):
                    if target_row["id"] != proj_id and policy.can_access_domain(target_row["domain"]):
                        linked_map[target_row["id"]] = target_row
            for r in in_edges:
                if (
                    r["id"] != proj_id
                    and r["category"] not in ("_logs", "_templates")
                    and policy.can_access_domain(r["domain"])
                ):
                    linked_map[r["id"]] = dict(r)

            linked_assets = [
                _row_to_meta(r) for r in linked_map.values() if r["category"] == "04_assets"
            ]
            linked_people = [
                _row_to_meta(r) for r in linked_map.values() if r["category"] == "02_people"
            ]
            linked_other = [
                _row_to_meta(r)
                for r in linked_map.values()
                if r["category"] not in ("04_assets", "02_people")
            ]

            return {
                "found": True,
                "project": _row_to_meta(proj),
                "project_docs": [
                    {"id": d["id"], "title": d["title"], "summary": d["summary"], "sections": json.loads(d["sections_json"])}
                    for d in proj_docs
                    if d["id"] != proj_id
                ],
                "linked_assets": linked_assets,
                "linked_people": linked_people,
                "linked_knowledge": linked_other,
            }

        # Default: action == "list"
        clauses = []
        params: list[Any] = []
        if not include_history:
            clauses.append("status = 'active'")
        if resource_type:
            if resource_type == "person":
                clauses.append("(doc_type = 'person' OR category = '02_people')")
            elif resource_type == "project":
                clauses.append("(doc_type = 'project' OR category = '03_projects')")
            elif resource_type == "asset":
                clauses.append("category = '04_assets'")
            else:
                clauses.append("(doc_type = ? OR category = ?)")
                params.extend([resource_type, resource_type])
        elif not norm_prefix:
            clauses.append("category IN ('02_people', '03_projects', '04_assets')")

        if domain and domain != "all":
            clauses.append("domain IN (?, 'all')")
            params.append(domain)
        if project:
            clauses.append("project = ?")
            params.append(project)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.indexer._lock, self.indexer._connect() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    f"SELECT * FROM documents {where} ORDER BY category, domain, title LIMIT 50",
                    params,
                ).fetchall()
                if policy.can_access_domain(r["domain"]) and _matches_prefix(r["rel_path"])
            ]

        return {
            "count": len(rows),
            "items": [
                {
                    "id": r["id"],
                    "title": r["title"],
                    "type": r["doc_type"],
                    "category": r["category"],
                    "domain": r["domain"],
                    "aliases": json.loads(r["aliases_json"])[:4],
                    "summary": r["summary"],
                    "status": r["status"],
                    "version": r["version"],
                }
                for r in rows
            ],
        }

    def search(
        self,
        policy: TokenPolicy,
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
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Three-stage search: Exact Alias/Title -> Chinese FTS5/BM25 (Hop 1) -> SAG2 Wikilink 2-Hop."""
        budget = max_tokens or self.default_search_tokens
        clean_queries = [q.strip() for q in queries if q and q.strip()]
        if not clean_queries:
            return {"results": [], "total": 0}

        combined_query = " ".join(clean_queries)
        all_terms = extract_query_terms(combined_query)
        clause_groups = _extract_clause_groups(clean_queries)
        candidates: dict[str, SearchHit] = {}

        norm_categories = {c.strip() for c in categories if c and c.strip()} if categories else None
        norm_prefix = (
            path_prefix.replace("\\", "/").strip().strip("/").lower() if path_prefix else None
        )
        norm_tags = (
            {t.strip().lstrip("#").lower() for t in tags if t and t.strip()} if tags else None
        )

        def _passes_filters(row: dict[str, Any]) -> bool:
            if not policy.can_access_domain(row["domain"]):
                return False
            if not include_history and row["status"] != "active":
                return False
            # Keep template & log cards out of everyday search results unless explicitly requested
            if (row["doc_type"] == "template" or row["category"] == "_templates") and not (
                (types and ("template" in types or "_templates" in types))
                or (norm_categories and "_templates" in norm_categories)
                or (norm_prefix and norm_prefix.startswith("_templates"))
            ):
                return False
            if (row["doc_type"] == "log" or row["category"] == "_logs") and not (
                (types and ("log" in types or "_logs" in types))
                or (norm_categories and "_logs" in norm_categories)
                or (norm_prefix and norm_prefix.startswith("_logs"))
            ):
                return False
            if domain and domain != "all" and row["domain"] not in (domain, "all"):
                return False
            if norm_categories and row["category"] not in norm_categories:
                return False
            if norm_prefix:
                rp = row["rel_path"].replace("\\", "/").lower()
                if not (
                    rp == norm_prefix
                    or rp.startswith(f"{norm_prefix}/")
                    or rp.startswith(f"{norm_prefix}.")
                ):
                    return False
            if norm_tags:
                doc_tags = {str(t).strip().lstrip("#").lower() for t in json.loads(row["tags_json"])}
                if not (doc_tags & norm_tags):
                    return False
            if project and row["project"] and row["project"] != project:
                # Still allow cross-project linked assets/knowledge, only filter other projects
                if row["category"] == "03_projects":
                    return False
            if types and row["doc_type"] not in types and row["category"] not in types:
                return False
            return True

        def _domain_boost(row_domain: str) -> float:
            if not domain or domain == "all":
                return 1.0
            if row_domain == domain:
                return 1.35
            if row_domain == "all":
                return 1.1
            return 0.85

        # Stage 1: Exact alias hit (including sub-terms matching known aliases like "我爸", "dev-box", "公司电脑")
        exact_probe_terms = list(dict.fromkeys([*clean_queries, *all_terms]))
        for probe in exact_probe_terms:
            for row in self.indexer.resolve_alias(probe, include_history=include_history):
                if not _passes_filters(row):
                    continue
                score = 100.0 * _domain_boost(row["domain"])
                if row["id"] not in candidates or score > candidates[row["id"]].score:
                    candidates[row["id"]] = SearchHit(
                        id=row["id"],
                        title=row["title"],
                        doc_type=row["doc_type"],
                        category=row["category"],
                        domain=row["domain"],
                        project=row["project"],
                        status=row["status"],
                        version=row["version"],
                        hop=1,
                        via=f"alias:{probe}",
                        score=round(score, 2),
                        summary=row["summary"],
                        snippet=row["summary"],
                        sections=json.loads(row["sections_json"]),
                        aliases=json.loads(row["aliases_json"])[:4],
                        rel_path=row["rel_path"],
                    )

        # Stage 2 (Hop 1): Multi-query Chinese + Technical FTS5 BM25
        with self.indexer._lock, self.indexer._connect() as conn:
            for q in clean_queries:
                # Filter bare numeric fragments from dotted IPs/versions so '10' from '10.0.0.10' doesn't match all docs
                q_clauses = _extract_clause_groups([q])
                terms = list(dict.fromkeys(t for _, g in q_clauses for t in g)) or extract_query_terms(q)
                if not terms:
                    continue
                fts_expr = " OR ".join(f'"{t}"' for t in terms[:16])
                try:
                    rows = conn.execute(
                        """
                        SELECT
                            d.*,
                            c.section_title AS hit_section,
                            c.body AS hit_body,
                            bm25(chunks_fts, 4.0, 2.5, 1.0, 2.0) AS rank_val
                        FROM chunks_fts
                        JOIN chunks c ON c.chunk_id = chunks_fts.chunk_id
                        JOIN documents d ON d.id = chunks_fts.doc_id
                        WHERE chunks_fts MATCH ?
                        ORDER BY rank_val
                        LIMIT 24
                        """,
                        (fts_expr,),
                    ).fetchall()
                except Exception:
                    rows = []

                for r in rows:
                    row = dict(r)
                    if not _passes_filters(row):
                        continue
                    # SQLite bm25 returns negative values (more negative = better match)
                    raw_bm25 = max(0.1, -float(row["rank_val"]))
                    # Bonus based on distinct user query clauses matched (boundary-safe)
                    blob_low = f"{row['title']} {row['summary']} {row['hit_body']}".lower()
                    overlap = _clause_overlap(blob_low, q_clauses)
                    # Extra reward when title/summary directly hits a clause (distinguishes dedicated cards from casual mentions)
                    title_low = f"{row['title']} {row['summary']}".lower()
                    title_hits = _clause_overlap(title_low, q_clauses)
                    score = (raw_bm25 * 5.0 + overlap * 8.0 + title_hits * 10.0) * _domain_boost(row["domain"])
                    snippet = _compact_snippet(row["hit_body"], terms)

                    prev = candidates.get(row["id"])
                    if prev is None:
                        candidates[row["id"]] = SearchHit(
                            id=row["id"],
                            title=row["title"],
                            doc_type=row["doc_type"],
                            category=row["category"],
                            domain=row["domain"],
                            project=row["project"],
                            status=row["status"],
                            version=row["version"],
                            hop=1,
                            via=f"section:{row['hit_section']}",
                            score=round(score, 2),
                            summary=row["summary"],
                            snippet=snippet,
                            sections=json.loads(row["sections_json"]),
                            aliases=json.loads(row["aliases_json"])[:4],
                            rel_path=row["rel_path"],
                        )
                    else:
                        prev.score = round(prev.score + score * 0.5, 2)
                        if len(snippet) > len(prev.snippet):
                            prev.snippet = snippet

        # Stage 3 (Hop 2 — Upgraded SAG2 Multi-Hop Graph Expansion:
        # 1) explicit [[wikilink]] out-edges (0.38)
        # 2) same-project sibling docs (0.34)
        # 3) explicit [[wikilink]] backlinks / in-edges (0.28)
        # 4) unbracketed implicit entity mentions via known aliases (0.22)
        # Ranked with query-term overlap boost, hub-degree dampening, and multi-path resonance.)
        seed_hits = sorted(candidates.values(), key=lambda h: h.score, reverse=True)[:4]
        hop1_ids = set(candidates.keys())
        hop2_candidates: dict[str, SearchHit] = {}

        with self.indexer._lock, self.indexer._connect() as conn:
            # Precompute graph degree per document for hub dampening
            doc_degree: dict[str, int] = {}
            for r in conn.execute("SELECT src_id, COUNT(*) AS cnt FROM edges GROUP BY src_id").fetchall():
                doc_degree[r["src_id"]] = doc_degree.get(r["src_id"], 0) + int(r["cnt"])
            for r in conn.execute(
                """
                SELECT a.doc_id, COUNT(DISTINCT e.src_id) AS cnt
                FROM edges e
                JOIN aliases a ON a.alias_norm = e.target_norm
                GROUP BY a.doc_id
                """
            ).fetchall():
                doc_degree[r["doc_id"]] = doc_degree.get(r["doc_id"], 0) + int(r["cnt"])

            # Load high-signal entity aliases (people / projects / assets) once for unbracketed matching
            entity_alias_rows = conn.execute(
                """
                SELECT a.alias_norm, a.alias_raw, a.doc_id
                FROM aliases a
                JOIN documents d ON d.id = a.doc_id
                WHERE d.status = 'active'
                  AND d.category IN ('02_people', '03_projects', '04_assets')
                """
            ).fetchall()
            high_signal_entities: list[tuple[str, str, str]] = [
                (r["alias_norm"], r["alias_raw"], r["doc_id"])
                for r in entity_alias_rows
                if _is_high_signal_alias(r["alias_norm"])
            ]

            doc_row_cache: dict[str, dict[str, Any]] = {}

            def _get_doc(doc_id: str) -> dict[str, Any] | None:
                if doc_id in doc_row_cache:
                    return doc_row_cache[doc_id]
                r = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
                if r:
                    doc_row_cache[doc_id] = dict(r)
                    return doc_row_cache[doc_id]
                return None

            def _doc_body(doc_id: str) -> str:
                rows = conn.execute("SELECT body FROM chunks WHERE doc_id = ?", (doc_id,)).fetchall()
                return "\n".join(r["body"] for r in rows)

            def _queue(
                seed_id: str,
                target_row: dict[str, Any],
                kind: str,
                via_label: str,
                seen_pair_kind: set[tuple[str, str]],
                raw_neighbors: list[tuple[dict[str, Any], str, str]],
            ) -> None:
                tid = target_row["id"]
                if tid == seed_id or not _passes_filters(target_row):
                    return
                key = (tid, kind)
                if key in seen_pair_kind:
                    return
                seen_pair_kind.add(key)
                raw_neighbors.append((target_row, kind, via_label))

            for seed in seed_hits:
                raw_neighbors: list[tuple[dict[str, Any], str, str]] = []
                seen_pair_kind: set[tuple[str, str]] = set()

                # 3a. Explicit [[wikilink]] out-edges
                out_edges = conn.execute(
                    "SELECT target_raw, target_norm FROM edges WHERE src_id = ?", (seed.id,)
                ).fetchall()
                for edge in out_edges:
                    for target_row in self.indexer.resolve_alias(
                        edge["target_norm"], include_history=include_history
                    ):
                        _queue(
                            seed.id,
                            target_row,
                            "wikilink_out",
                            f"[[{edge['target_raw']}]] from {seed.id}",
                            seen_pair_kind,
                            raw_neighbors,
                        )

                # 3b. Same-project sibling documents
                if seed.project:
                    sib_rows = conn.execute(
                        "SELECT * FROM documents WHERE project = ? AND id != ?",
                        (seed.project, seed.id),
                    ).fetchall()
                    for sr in sib_rows:
                        _queue(
                            seed.id,
                            dict(sr),
                            "same_project",
                            f"project:{seed.project} from {seed.id}",
                            seen_pair_kind,
                            raw_neighbors,
                        )

                # 3c. Explicit [[wikilink]] backlinks (in-edges pointing TO seed)
                in_rows = conn.execute(
                    """
                    SELECT DISTINCT d.*
                    FROM edges e
                    JOIN documents d ON d.id = e.src_id
                    WHERE d.id != ?
                      AND e.target_norm IN (SELECT alias_norm FROM aliases WHERE doc_id = ?)
                    """,
                    (seed.id, seed.id),
                ).fetchall()
                for ir in in_rows:
                    _queue(
                        seed.id,
                        dict(ir),
                        "wikilink_in",
                        f"backlink->[{seed.id}]",
                        seen_pair_kind,
                        raw_neighbors,
                    )

                # 3d. Implicit unbracketed entity mentions (bidirectional)
                # Direction A: seed plain text mentions another known entity alias
                seed_text_low = f"{seed.title} {seed.summary} {_doc_body(seed.id)}".lower()
                for alias_norm, alias_raw, target_doc_id in high_signal_entities:
                    if target_doc_id == seed.id:
                        continue
                    if _text_mentions_alias(seed_text_low, alias_norm):
                        trow = _get_doc(target_doc_id)
                        if trow:
                            _queue(
                                seed.id,
                                trow,
                                "implicit_mention",
                                f"mention:{alias_raw} in {seed.id}",
                                seen_pair_kind,
                                raw_neighbors,
                            )

                # Direction B: seed itself is an entity; find plain-text notes mentioning seed's aliases
                if seed.category in ("02_people", "03_projects", "04_assets"):
                    seed_aliases = [
                        (r["alias_norm"], r["alias_raw"])
                        for r in conn.execute(
                            "SELECT alias_norm, alias_raw FROM aliases WHERE doc_id = ?", (seed.id,)
                        ).fetchall()
                        if _is_high_signal_alias(r["alias_norm"])
                    ][:6]
                    if seed_aliases:
                        fts_probes: list[str] = []
                        for a_norm, _ in seed_aliases:
                            toks = extract_query_terms(a_norm)
                            if toks:
                                fts_probes.append(f'"{toks[0]}"')
                        if fts_probes:
                            probe_expr = " OR ".join(dict.fromkeys(fts_probes))
                            try:
                                mrows = conn.execute(
                                    """
                                    SELECT DISTINCT d.*, c.body AS hit_body
                                    FROM chunks_fts
                                    JOIN chunks c ON c.chunk_id = chunks_fts.chunk_id
                                    JOIN documents d ON d.id = chunks_fts.doc_id
                                    WHERE chunks_fts MATCH ? AND d.id != ?
                                    LIMIT 16
                                    """,
                                    (probe_expr, seed.id),
                                ).fetchall()
                            except Exception:
                                mrows = []
                            for mr in mrows:
                                mdict = dict(mr)
                                body_low = f"{mdict['title']} {mdict['hit_body']}".lower()
                                matched_alias = next(
                                    (a_raw for a_norm, a_raw in seed_aliases if _text_mentions_alias(body_low, a_norm)),
                                    None,
                                )
                                if matched_alias:
                                    _queue(
                                        seed.id,
                                        mdict,
                                        "implicit_mention",
                                        f"mention:{matched_alias}->[{seed.id}]",
                                        seen_pair_kind,
                                        raw_neighbors,
                                    )

                # Score collected neighbors with hub dampening, query overlap, and multi-path resonance
                seed_fanout_deg = max(doc_degree.get(seed.id, 0), len(raw_neighbors))
                seed_damp = _hub_dampening(seed_fanout_deg)

                for target_row, kind, via_label in raw_neighbors:
                    tid = target_row["id"]
                    target_damp = _hub_dampening(doc_degree.get(tid, 0))
                    # Combine seed and target hub dampening softly (geometric mean)
                    combined_damp = (seed_damp * target_damp) ** 0.5
                    edge_w = _EDGE_WEIGHTS[kind]

                    # Graph corroboration: if target ALREADY matched Hop 1 and is linked from a stronger seed,
                    # give it a bounded corroboration boost (satisfies both query clauses across the graph).
                    if tid in hop1_ids:
                        existing_h1 = candidates[tid]
                        if seed.score > existing_h1.score:
                            corr_boost = min(seed.score, 45.0) * edge_w * combined_damp * 0.65
                            existing_h1.score = round(existing_h1.score + corr_boost, 2)
                        continue

                    target_body = _doc_body(tid)
                    target_blob = f"{target_row['title']} {target_row['summary']} {target_row['tags_json']} {target_body}".lower()
                    overlap = _clause_overlap(target_blob, clause_groups)
                    raw_score = min(seed.score, 45.0) * edge_w * combined_damp + min(overlap, 3.0) * 8.5
                    hop2_score = round(raw_score * _domain_boost(target_row["domain"]), 2)
                    snippet = _compact_snippet(target_body, all_terms) if overlap > 0 and target_body else target_row["summary"]

                    prev = hop2_candidates.get(tid)
                    if prev is None:
                        hop2_candidates[tid] = SearchHit(
                            id=tid,
                            title=target_row["title"],
                            doc_type=target_row["doc_type"],
                            category=target_row["category"],
                            domain=target_row["domain"],
                            project=target_row["project"],
                            status=target_row["status"],
                            version=target_row["version"],
                            hop=2,
                            via=via_label,
                            score=hop2_score,
                            summary=target_row["summary"],
                            snippet=snippet,
                            sections=json.loads(target_row["sections_json"]),
                            aliases=json.loads(target_row["aliases_json"])[:4],
                            rel_path=target_row["rel_path"],
                        )
                    else:
                        # Bounded multi-path resonance: stronger path dominates, secondary adds 25%
                        hi, lo = max(prev.score, hop2_score), min(prev.score, hop2_score)
                        if hop2_score > prev.score:
                            prev.via = via_label
                            if overlap > 0:
                                prev.snippet = snippet
                        prev.score = round(hi + lo * 0.25, 2)

        candidates.update(hop2_candidates)

        ranked = sorted(candidates.values(), key=lambda h: (-h.score, h.hop, h.id))
        ranked = self.scorer.score(combined_query, ranked)[: max(1, limit)]

        # Enforce server-side token budget strictly
        packed: list[dict[str, Any]] = []
        used_tokens = 30
        truncated_count = 0
        for hit in ranked:
            item = {
                "id": hit.id,
                "title": hit.title,
                "type": hit.doc_type,
                "category": hit.category,
                "domain": hit.domain,
                "status": hit.status,
                "version": hit.version,
                "hop": hit.hop,
                "via": hit.via,
                "score": hit.score,
                "summary": hit.summary,
                "snippet": hit.snippet,
                "sections": hit.sections,
            }
            item_tokens = estimate_tokens(json.dumps(item, ensure_ascii=False))
            if packed and used_tokens + item_tokens > budget:
                truncated_count += 1
                continue
            packed.append(item)
            used_tokens += item_tokens

        return {
            "results": packed,
            "total_matched": len(candidates),
            "omitted_for_budget": truncated_count,
            "estimated_tokens": used_tokens,
        }

    def read_documents(
        self,
        policy: TokenPolicy,
        *,
        ids: list[str],
        section: str | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Surgically read full documents or specific ## sections with token budget enforcement."""
        budget = max_tokens or self.default_read_tokens
        docs_out: list[dict[str, Any]] = []
        per_doc_budget = max(250, budget // max(1, len(ids)))

        for doc_id in ids:
            row = self.indexer.get_doc_row(doc_id)
            if row is None:
                # Fallback: allow passing an alias directly to mirror_read
                resolved = self.indexer.resolve_alias(doc_id, include_history=True)
                row = resolved[0] if resolved else None
            if row is None:
                docs_out.append({"id": doc_id, "error": "Document not found."})
                continue
            if not policy.can_access_domain(row["domain"]):
                docs_out.append({"id": doc_id, "error": "Access denied for this token's domain policy."})
                continue

            file_path = self.vault_root / row["rel_path"]
            if not file_path.exists():
                docs_out.append({"id": row["id"], "error": f"File missing on disk: {row['rel_path']}"})
                continue

            rec = parse_document_file(self.vault_root, file_path)
            all_sections = [s.section_title for s in rec.sections if s.section_title != "_intro"]

            if section:
                sec_norm = section.strip().lower()
                matched_sec = None
                for s in rec.sections:
                    if s.section_title.strip().lower() == sec_norm:
                        matched_sec = s
                        break
                if matched_sec is None:
                    # Substring fallback match on section heading
                    for s in rec.sections:
                        if sec_norm in s.section_title.strip().lower():
                            matched_sec = s
                            break
                if matched_sec is None:
                    docs_out.append(
                        {
                            "id": rec.id,
                            "title": rec.title,
                            "error": f"Section '{section}' not found.",
                            "available_sections": all_sections,
                        }
                    )
                    continue
                content, was_truncated = truncate_to_tokens(matched_sec.body, per_doc_budget)
                docs_out.append(
                    {
                        "id": rec.id,
                        "title": rec.title,
                        "version": rec.version,
                        "status": rec.status,
                        "section": matched_sec.section_title,
                        "content": content,
                        "truncated": was_truncated,
                        "available_sections": all_sections,
                    }
                )
            else:
                content, was_truncated = truncate_to_tokens(rec.body.strip(), per_doc_budget)
                docs_out.append(
                    {
                        "id": rec.id,
                        "title": rec.title,
                        "type": rec.doc_type,
                        "domain": rec.domain,
                        "version": rec.version,
                        "status": rec.status,
                        "meta": rec.meta,
                        "content": content,
                        "truncated": was_truncated,
                        "available_sections": all_sections,
                    }
                )

        return {
            "documents": docs_out,
            "estimated_tokens": estimate_tokens(json.dumps(docs_out, ensure_ascii=False)),
        }
