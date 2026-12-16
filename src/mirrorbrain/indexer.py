"""SQLite FTS5 + Exact Entity/Alias + Wikilink Edge Indexer with Chinese + Technical tokenization."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

import jieba

from mirrorbrain.models import DocumentRecord
from mirrorbrain.vault import iter_vault_markdown_files, parse_document_file

jieba.setLogLevel(logging.WARNING)

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_TECH_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\-]*[A-Za-z0-9]|[A-Za-z0-9]+")
_SUBWORD_SPLIT_RE = re.compile(r"[._:/\-]+")


def normalize_alias(text: str) -> str:
    """Normalize an alias for exact case-insensitive lookup."""
    return re.sub(r"\s+", " ", text.strip()).lower()


def tokenize_mixed(text: str) -> str:
    """Hybrid Chinese (jieba search mode) + technical symbol tokenizer for SQLite FTS5.

    Preserves full technical identifiers (e.g. `order-service`, `gitlab.corp.com`, `/data1/docker`)
    as well as their sub-parts and Chinese search terms.
    """
    if not text:
        return ""

    tokens: list[str] = []
    # 1. CJK segments via jieba cut_for_search
    for m in _CJK_RUN_RE.finditer(text):
        seg = m.group(0)
        for tok in jieba.cut_for_search(seg):
            t = tok.strip()
            if t:
                tokens.append(t)
        # Also include bigrams for short/rare CJK compounds
        if 2 <= len(seg) <= 8:
            tokens.append(seg)

    # 2. ASCII / technical tokens (keep full identifier + split subparts)
    for m in _TECH_TOKEN_RE.finditer(text):
        raw = m.group(0).lower()
        tokens.append(raw)
        # Normalize punctuation inside technical token to underscore so FTS5 unicode61 indexes intact form
        joined = _SUBWORD_SPLIT_RE.sub("_", raw).strip("_")
        if joined and joined != raw:
            tokens.append(joined)
        parts = [p for p in _SUBWORD_SPLIT_RE.split(raw) if p]
        if len(parts) > 1:
            tokens.extend(parts)

    return " ".join(tokens)


def extract_query_terms(query: str) -> list[str]:
    """Extract deduplicated safe FTS5 query tokens from a user query string."""
    raw_tokens = tokenize_mixed(query).split()
    seen: set[str] = set()
    terms: list[str] = []
    for tok in raw_tokens:
        clean = tok.replace('"', "").strip()
        if not clean or clean in seen:
            continue
        # Drop single-character ASCII noise except digits/single CJK when query is short
        if len(clean) == 1 and clean.isascii() and not clean.isdigit():
            continue
        seen.add(clean)
        terms.append(clean)
    return terms


class VaultIndexer:
    """Manages vault/.mirrorbrain/index.sqlite as a rebuildable derived cache."""

    def __init__(self, vault_root: Path) -> None:
        self.vault_root = vault_root.resolve()
        self.db_path = self.vault_root / ".mirrorbrain" / "index.sqlite"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._known_mtimes: dict[str, float] | None = None
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    rel_path TEXT UNIQUE NOT NULL,
                    category TEXT NOT NULL,
                    doc_type TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    project TEXT,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    status TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    brief INTEGER NOT NULL DEFAULT 0,
                    supersedes TEXT,
                    superseded_by TEXT,
                    aliases_json TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    meta_json TEXT NOT NULL,
                    links_json TEXT NOT NULL,
                    sections_json TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    mtime REAL NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_docs_status ON documents(status);
                CREATE INDEX IF NOT EXISTS idx_docs_category ON documents(category);
                CREATE INDEX IF NOT EXISTS idx_docs_domain ON documents(domain);
                CREATE INDEX IF NOT EXISTS idx_docs_project ON documents(project);
                CREATE INDEX IF NOT EXISTS idx_docs_type ON documents(doc_type);
                CREATE INDEX IF NOT EXISTS idx_docs_brief ON documents(brief);

                CREATE TABLE IF NOT EXISTS aliases (
                    alias_norm TEXT NOT NULL,
                    alias_raw TEXT NOT NULL,
                    doc_id TEXT NOT NULL,
                    PRIMARY KEY (alias_norm, doc_id)
                );
                CREATE INDEX IF NOT EXISTS idx_aliases_norm ON aliases(alias_norm);
                CREATE INDEX IF NOT EXISTS idx_aliases_doc ON aliases(doc_id);

                CREATE TABLE IF NOT EXISTS edges (
                    src_id TEXT NOT NULL,
                    target_raw TEXT NOT NULL,
                    target_norm TEXT NOT NULL,
                    PRIMARY KEY (src_id, target_norm)
                );
                CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src_id);
                CREATE INDEX IF NOT EXISTS idx_edges_target ON edges(target_norm);

                CREATE TABLE IF NOT EXISTS chunks (
                    chunk_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_id TEXT NOT NULL,
                    section_title TEXT NOT NULL,
                    body TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id);

                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                    doc_id UNINDEXED,
                    chunk_id UNINDEXED,
                    title_tokens,
                    section_tokens,
                    body_tokens,
                    tags_tokens,
                    tokenize = "unicode61 tokenchars '_'"
                );
                """
            )

    def _delete_doc_rows(self, conn: sqlite3.Connection, doc_id: str) -> None:
        conn.execute("DELETE FROM chunks_fts WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM aliases WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM edges WHERE src_id = ?", (doc_id,))
        conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))

    def _upsert_record(self, conn: sqlite3.Connection, rec: DocumentRecord) -> None:
        # Remove any previous record occupying the same rel_path or id
        existing_by_path = conn.execute(
            "SELECT id FROM documents WHERE rel_path = ?", (rec.rel_path,)
        ).fetchone()
        if existing_by_path and existing_by_path["id"] != rec.id:
            self._delete_doc_rows(conn, existing_by_path["id"])
        self._delete_doc_rows(conn, rec.id)

        section_names = [s.section_title for s in rec.sections if s.section_title != "_intro"]
        conn.execute(
            """
            INSERT INTO documents (
                id, rel_path, category, doc_type, domain, project, title, summary,
                status, version, brief, supersedes, superseded_by,
                aliases_json, tags_json, meta_json, links_json, sections_json,
                content_hash, mtime, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rec.id,
                rec.rel_path,
                rec.category,
                rec.doc_type,
                rec.domain,
                rec.project,
                rec.title,
                rec.summary,
                rec.status,
                rec.version,
                1 if rec.brief else 0,
                rec.supersedes,
                rec.superseded_by,
                json.dumps(rec.aliases, ensure_ascii=False),
                json.dumps(rec.tags, ensure_ascii=False),
                json.dumps(rec.meta, ensure_ascii=False),
                json.dumps(rec.links, ensure_ascii=False),
                json.dumps(section_names, ensure_ascii=False),
                rec.content_hash,
                rec.mtime,
                rec.updated_at,
            ),
        )

        # Populate multi-alias lookup table (always include doc_id too)
        alias_pairs: dict[str, str] = {normalize_alias(rec.id): rec.id}
        for a in rec.aliases:
            norm = normalize_alias(a)
            if norm:
                alias_pairs[norm] = a
        for norm, raw in alias_pairs.items():
            conn.execute(
                "INSERT OR REPLACE INTO aliases (alias_norm, alias_raw, doc_id) VALUES (?, ?, ?)",
                (norm, raw, rec.id),
            )

        # Populate wikilink graph edges
        for link in rec.links:
            norm = normalize_alias(link)
            if norm:
                conn.execute(
                    "INSERT OR REPLACE INTO edges (src_id, target_raw, target_norm) VALUES (?, ?, ?)",
                    (rec.id, link, norm),
                )

        # Populate section chunks + FTS5
        title_tok = tokenize_mixed(f"{rec.title} {' '.join(rec.aliases)} {rec.project or ''}")
        tags_tok = tokenize_mixed(
            f"{' '.join(rec.tags)} {rec.doc_type} {rec.domain} {json.dumps(rec.meta, ensure_ascii=False)}"
        )
        chunks_to_index = rec.sections or []
        if not chunks_to_index:
            cur = conn.execute(
                "INSERT INTO chunks (doc_id, section_title, body) VALUES (?, ?, ?)",
                (rec.id, "_intro", rec.summary or rec.title),
            )
            conn.execute(
                "INSERT INTO chunks_fts (doc_id, chunk_id, title_tokens, section_tokens, body_tokens, tags_tokens) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    rec.id,
                    cur.lastrowid,
                    title_tok,
                    "",
                    tokenize_mixed(rec.summary or rec.title),
                    tags_tok,
                ),
            )
        else:
            for sec in chunks_to_index:
                cur = conn.execute(
                    "INSERT INTO chunks (doc_id, section_title, body) VALUES (?, ?, ?)",
                    (rec.id, sec.section_title, sec.body),
                )
                conn.execute(
                    "INSERT INTO chunks_fts (doc_id, chunk_id, title_tokens, section_tokens, body_tokens, tags_tokens) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        rec.id,
                        cur.lastrowid,
                        title_tok,
                        tokenize_mixed(sec.section_title),
                        tokenize_mixed(sec.body),
                        tags_tok,
                    ),
                )

    def index_file(self, file_path: Path) -> DocumentRecord | None:
        """Incrementally index or re-index a single Markdown file (typically 2-5ms)."""
        resolved = file_path.resolve()
        if not resolved.exists() or not resolved.is_file() or resolved.suffix.lower() != ".md":
            return None
        rec = parse_document_file(self.vault_root, resolved)
        with self._lock, self._connect() as conn:
            self._upsert_record(conn, rec)
            if self._known_mtimes is not None:
                self._known_mtimes[rec.rel_path] = rec.mtime
        return rec

    def remove_rel_path(self, rel_path: str) -> bool:
        """Remove a deleted Markdown file from the index."""
        posix_rel = rel_path.replace("\\", "/")
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM documents WHERE rel_path = ?", (posix_rel,)
            ).fetchone()
            if self._known_mtimes is not None:
                self._known_mtimes.pop(posix_rel, None)
            if not row:
                return False
            self._delete_doc_rows(conn, row["id"])
            return True

    def sync_diff_paths(self) -> tuple[dict[str, int], list[str]]:
        """Startup/polling diff sync: zero SQLite I/O when idle, returns (stats, changed_rel_paths)."""
        disk_files = iter_vault_markdown_files(self.vault_root)
        disk_map: dict[str, Path] = {}
        disk_mtimes: dict[str, float] = {}
        for p in disk_files:
            resolved = p.resolve()
            rel = resolved.relative_to(self.vault_root).as_posix()
            try:
                disk_mtimes[rel] = resolved.stat().st_mtime
                disk_map[rel] = resolved
            except OSError:
                continue

        with self._lock:
            # Fast zero-I/O path: if no file added, removed, or modified since last check, skip SQLite entirely
            if (
                self._known_mtimes is not None
                and disk_mtimes.keys() == self._known_mtimes.keys()
                and all(abs(disk_mtimes[k] - self._known_mtimes[k]) < 1e-6 for k in disk_mtimes)
            ):
                return {"updated": 0, "removed": 0, "unchanged": len(disk_mtimes)}, []

            updated = 0
            removed = 0
            unchanged = 0
            changed_paths: list[str] = []

            with self._connect() as conn:
                db_rows = conn.execute("SELECT id, rel_path, mtime, content_hash FROM documents").fetchall()
                db_map = {r["rel_path"]: r for r in db_rows}

                # Prune deleted files
                for rel_path, row in db_map.items():
                    if rel_path not in disk_map:
                        self._delete_doc_rows(conn, row["id"])
                        removed += 1
                        changed_paths.append(rel_path)

                # Index new or modified files
                for rel_path, full_path in disk_map.items():
                    stat_mtime = disk_mtimes[rel_path]
                    prev = db_map.get(rel_path)
                    if prev is not None and abs(prev["mtime"] - stat_mtime) < 1e-6:
                        unchanged += 1
                        continue
                    rec = parse_document_file(self.vault_root, full_path)
                    if prev is not None and prev["content_hash"] == rec.content_hash:
                        conn.execute(
                            "UPDATE documents SET mtime = ? WHERE id = ?", (rec.mtime, prev["id"])
                        )
                        unchanged += 1
                        continue
                    self._upsert_record(conn, rec)
                    updated += 1
                    changed_paths.append(rel_path)

            self._known_mtimes = disk_mtimes
        return {"updated": updated, "removed": removed, "unchanged": unchanged}, changed_paths

    def sync_diff(self) -> dict[str, int]:
        """Startup/polling diff sync: zero SQLite I/O when idle, reindex only changed files."""
        stats, _ = self.sync_diff_paths()
        return stats

    def full_reindex(self) -> int:
        """Rebuild the entire SQLite index from Markdown files on disk."""
        disk_files = iter_vault_markdown_files(self.vault_root)
        new_mtimes: dict[str, float] = {}
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                DELETE FROM chunks_fts;
                DELETE FROM chunks;
                DELETE FROM aliases;
                DELETE FROM edges;
                DELETE FROM documents;
                """
            )
            count = 0
            for path in disk_files:
                rec = parse_document_file(self.vault_root, path)
                self._upsert_record(conn, rec)
                new_mtimes[rec.rel_path] = rec.mtime
                count += 1
            self._known_mtimes = new_mtimes
        return count

    def stats(self) -> dict[str, Any]:
        """Return index statistics by category and status."""
        with self._lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            active = conn.execute(
                "SELECT COUNT(*) FROM documents WHERE status = 'active'"
            ).fetchone()[0]
            cat_rows = conn.execute(
                "SELECT category, COUNT(*) AS cnt FROM documents WHERE status = 'active' GROUP BY category"
            ).fetchall()
            alias_count = conn.execute("SELECT COUNT(*) FROM aliases").fetchone()[0]
            edge_count = conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
        return {
            "total_documents": total,
            "active_documents": active,
            "by_category": {r["category"]: r["cnt"] for r in cat_rows},
            "aliases": alias_count,
            "edges": edge_count,
        }

    def get_doc_row(self, doc_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
            return dict(row) if row else None

    def resolve_alias(self, alias: str, *, include_history: bool = False) -> list[dict[str, Any]]:
        """Resolve an exact (case-insensitive) alias or ID to matching document rows."""
        norm = normalize_alias(alias)
        if not norm:
            return []
        status_clause = "" if include_history else "AND d.status = 'active'"
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT DISTINCT d.*
                FROM aliases a
                JOIN documents d ON d.id = a.doc_id
                WHERE a.alias_norm = ? {status_clause}
                ORDER BY
                    CASE d.category
                        WHEN '02_people' THEN 1
                        WHEN '04_assets' THEN 2
                        WHEN '03_projects' THEN 3
                        WHEN '01_me' THEN 4
                        ELSE 5
                    END,
                    d.updated_at DESC
                """,
                (norm,),
            ).fetchall()
        return [dict(r) for r in rows]
