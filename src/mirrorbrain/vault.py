"""Obsidian-compatible Markdown vault parser, writer, and brief synthesizer."""

from __future__ import annotations

import hashlib
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from mirrorbrain.models import (
    CATEGORY_DEFAULT_TYPE,
    TOP_CATEGORIES,
    DocumentRecord,
    SectionChunk,
)

IGNORED_DIRS: set[str] = {".obsidian", ".git", ".mirrorbrain", "__pycache__", ".trash"}
_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
_WIKILINK_RE = re.compile(r"\[\[([^\[\]|#]+)(?:#[^\[\]|]+)?(?:\|[^\[\]]+)?\]\]")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_INLINE_TAG_RE = re.compile(r"(?:^|\s)#([\w\u4e00-\u9fff\-/]+)")


def now_iso() -> str:
    """Return current local ISO-8601 timestamp."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def estimate_tokens(text: str) -> int:
    """Fast heuristic token count for mixed Chinese + English text."""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return int(cjk * 0.75 + other / 3.8) + 1


def truncate_to_tokens(text: str, max_tokens: int) -> tuple[str, bool]:
    """Truncate text cleanly to fit within max_tokens. Returns (text, truncated)."""
    if estimate_tokens(text) <= max_tokens:
        return text, False
    # Binary search on character index
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if estimate_tokens(text[:mid]) <= max(10, max_tokens - 12):
            lo = mid
        else:
            hi = mid - 1
    cut = text[:lo].rstrip()
    return f"{cut}\n...(truncated to token budget)", True


def slugify(text: str) -> str:
    """Generate a filesystem-safe slug keeping ASCII and CJK characters."""
    s = text.strip().lower()
    s = re.sub(r"[^\w\u4e00-\u9fff\-]+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s or "untitled"


def write_text_atomic(path: Path, content: str) -> None:
    """Atomically write UTF-8 text with LF line endings (Obsidian & Git friendly)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(normalized)
    os.replace(tmp, path)


def parse_frontmatter(raw_text: str) -> tuple[dict[str, Any], str]:
    """Extract YAML frontmatter dict and markdown body; gracefully tolerates invalid/missing YAML."""
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    match = _FRONTMATTER_RE.match(normalized)
    if not match:
        return {}, normalized
    fm_raw = match.group(1)
    body = normalized[match.end() :]
    try:
        parsed = yaml.safe_load(fm_raw)
        if isinstance(parsed, dict):
            return parsed, body
    except yaml.YAMLError:
        pass
    return {}, normalized


def render_markdown(frontmatter: dict[str, Any], body: str) -> str:
    """Render YAML frontmatter + Markdown body with clean LF formatting."""
    clean_fm = {k: v for k, v in frontmatter.items() if v is not None}
    fm_str = yaml.safe_dump(
        clean_fm,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    ).strip()
    body_clean = body.replace("\r\n", "\n").lstrip("\n")
    if body_clean and not body_clean.endswith("\n"):
        body_clean += "\n"
    return f"---\n{fm_str}\n---\n\n{body_clean}"


def parse_sections(body: str) -> list[SectionChunk]:
    """Split markdown body by ## / ### headings into retrievable sections."""
    lines = body.replace("\r\n", "\n").splitlines()
    chunks: list[SectionChunk] = []
    cur_title = "_intro"
    cur_level = 1
    cur_lines: list[str] = []

    for line in lines:
        m = _HEADING_RE.match(line)
        if m:
            level = len(m.group(1))
            heading = m.group(2).strip()
            if level == 1 and cur_title == "_intro" and not "".join(cur_lines).strip():
                # Skip top-level H1 title line from intro chunk
                continue
            if level >= 2:
                text = "\n".join(cur_lines).strip()
                if text:
                    chunks.append(SectionChunk(section_title=cur_title, level=cur_level, body=text))
                cur_title = heading
                cur_level = level
                cur_lines = []
                continue
        cur_lines.append(line)

    tail = "\n".join(cur_lines).strip()
    if tail:
        chunks.append(SectionChunk(section_title=cur_title, level=cur_level, body=tail))

    if not chunks and body.strip():
        chunks.append(SectionChunk(section_title="_intro", level=1, body=body.strip()))
    return chunks


def extract_wikilinks(text: str, extra_values: list[Any] | None = None) -> list[str]:
    """Extract unique Obsidian [[wikilink]] targets from body and metadata."""
    found: list[str] = []
    seen: set[str] = set()

    def _scan(blob: str) -> None:
        for m in _WIKILINK_RE.finditer(blob):
            target = m.group(1).strip()
            if target and target not in seen:
                seen.add(target)
                found.append(target)

    _scan(text)
    if extra_values:
        for item in extra_values:
            if isinstance(item, str):
                _scan(item)
            elif isinstance(item, list):
                for sub in item:
                    if isinstance(sub, str):
                        _scan(sub)
            elif isinstance(item, dict):
                for sub in item.values():
                    if isinstance(sub, str):
                        _scan(sub)
                    elif isinstance(sub, list):
                        for s2 in sub:
                            if isinstance(s2, str):
                                _scan(s2)
    return found


def infer_path_metadata(rel_path: str) -> tuple[str, str, str, str | None]:
    """Infer (category, doc_type, domain, project) from a relative vault path.

    Unspecified domain always defaults to 'all' (universal) to keep authoring simple.
    """
    parts = Path(rel_path).parts
    if parts and parts[0] == "_templates":
        return "_templates", "template", "all", None
    if parts and parts[0] == "_logs":
        log_domain = (
            parts[1]
            if len(parts) >= 3 and parts[1] in ("work", "side", "self", "family", "all")
            else "all"
        )
        return "_logs", "log", log_domain, None
    category = parts[0] if parts and parts[0] in TOP_CATEGORIES else "05_knowledge"
    doc_type = CATEGORY_DEFAULT_TYPE.get(category, "note")
    domain = "all"
    project: str | None = None

    if category == "03_projects":
        # Default flat layout: 03_projects/<proj>/_project.md; also tolerates optional user subdirs
        if len(parts) >= 3 and parts[1] in ("work", "side", "self", "life", "family", "personal"):
            project = parts[2] if len(parts) >= 4 else Path(parts[2]).stem
        elif len(parts) >= 2:
            project = parts[1] if len(parts) >= 3 else Path(parts[1]).stem

    return category, doc_type, domain, project


def _first_summary_line(body: str, max_chars: int = 120) -> str:
    for line in body.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("---"):
            continue
        s = re.sub(r"^[-*+]\s+", "", s)
        s = _WIKILINK_RE.sub(r"\1", s)
        if len(s) > max_chars:
            return s[: max_chars - 1].rstrip() + "…"
        return s
    return ""


def parse_document_file(vault_root: Path, file_path: Path) -> DocumentRecord:
    """Parse any Markdown file in vault_root into a DocumentRecord (tolerates missing frontmatter)."""
    rel_path = file_path.resolve().relative_to(vault_root.resolve()).as_posix()
    raw = file_path.read_text(encoding="utf-8", errors="replace")
    content_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    stat = file_path.stat()
    mtime = stat.st_mtime

    fm, body = parse_frontmatter(raw)
    inferred_cat, inferred_type, inferred_domain, inferred_proj = infer_path_metadata(rel_path)

    stem = file_path.stem
    # Infer title from frontmatter -> H1 heading -> filename stem
    title = str(fm.get("title") or "").strip()
    if not title:
        for line in body.splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break
    if not title:
        title = inferred_proj if (stem == "_project" and inferred_proj) else stem

    doc_id = str(fm.get("id") or "").strip()
    if not doc_id:
        base_id = rel_path[:-3] if rel_path.endswith(".md") else rel_path
        doc_id = slugify(base_id.replace("/", "-"))

    doc_type = str(fm.get("type") or inferred_type).strip()
    domain = str(fm.get("domain") or fm.get("space") or inferred_domain).strip()
    project = fm.get("project") or inferred_proj
    if project is not None:
        project = str(project).strip() or None

    status = str(fm.get("status") or "active").strip().lower()
    if status not in ("active", "superseded", "deprecated", "archived"):
        status = "active"

    try:
        version = int(fm.get("version") or 1)
    except (TypeError, ValueError):
        version = 1

    # brief defaults to True ONLY for 01_me/persona.md and 01_me/now.md when unspecified
    if "brief" in fm:
        brief = bool(fm.get("brief"))
    else:
        brief = rel_path in ("01_me/persona.md", "01_me/now.md")

    # Gather aliases (frontmatter aliases + alias + stem + project name if _project.md)
    aliases: list[str] = []
    seen_alias: set[str] = set()

    def _add_alias(val: Any) -> None:
        if not val:
            return
        s = str(val).strip()
        if s and s.lower() not in seen_alias:
            seen_alias.add(s.lower())
            aliases.append(s)

    fm_aliases = fm.get("aliases")
    if isinstance(fm_aliases, list):
        for a in fm_aliases:
            _add_alias(a)
    elif isinstance(fm_aliases, str):
        _add_alias(fm_aliases)
    _add_alias(fm.get("alias"))
    if stem != "_project":
        _add_alias(stem)
    elif project:
        _add_alias(project)
    _add_alias(title)

    # Tags from frontmatter + inline #tags
    tags: list[str] = []
    seen_tags: set[str] = set()
    fm_tags = fm.get("tags")
    if isinstance(fm_tags, list):
        for t in fm_tags:
            ts = str(t).strip().lstrip("#")
            if ts and ts not in seen_tags:
                seen_tags.add(ts)
                tags.append(ts)
    elif isinstance(fm_tags, str):
        for t in fm_tags.split(","):
            ts = t.strip().lstrip("#")
            if ts and ts not in seen_tags:
                seen_tags.add(ts)
                tags.append(ts)
    for m in _INLINE_TAG_RE.finditer(body):
        ts = m.group(1).strip()
        if ts and ts not in seen_tags:
            seen_tags.add(ts)
            tags.append(ts)

    meta = fm.get("meta") if isinstance(fm.get("meta"), dict) else {}
    # Also preserve extra custom top-level frontmatter fields inside meta for lossless lookup
    reserved_keys = {
        "id",
        "type",
        "title",
        "alias",
        "aliases",
        "domain",
        "space",
        "project",
        "status",
        "version",
        "brief",
        "supersedes",
        "superseded_by",
        "summary",
        "tags",
        "meta",
        "links",
        "updated_at",
    }
    merged_meta = dict(meta)
    for k, v in fm.items():
        if k not in reserved_keys and k not in merged_meta:
            merged_meta[k] = v

    links = extract_wikilinks(body, extra_values=[fm.get("links"), merged_meta])
    summary = str(fm.get("summary") or "").strip() or _first_summary_line(body)
    sections = parse_sections(body)
    updated_at = str(fm.get("updated_at") or "").strip()
    if not updated_at:
        updated_at = datetime.fromtimestamp(mtime, tz=UTC).astimezone().isoformat(
            timespec="seconds"
        )

    return DocumentRecord(
        id=doc_id,
        rel_path=rel_path,
        category=inferred_cat,
        doc_type=doc_type,
        domain=domain,
        project=project,
        title=title,
        aliases=aliases,
        summary=summary,
        status=status,  # type: ignore[arg-type]
        version=version,
        brief=brief,
        supersedes=str(fm["supersedes"]) if fm.get("supersedes") else None,
        superseded_by=str(fm["superseded_by"]) if fm.get("superseded_by") else None,
        tags=tags,
        meta=merged_meta,
        links=links,
        sections=sections,
        body=body,
        raw_frontmatter=fm,
        content_hash=content_hash,
        mtime=mtime,
        updated_at=updated_at,
    )


def update_or_append_section(body: str, section_title: str, new_content: str, *, append: bool = False) -> str:
    """Surgically update or append to a ## section without disturbing surrounding human formatting."""
    lines = body.replace("\r\n", "\n").splitlines()
    target_norm = section_title.strip().lower()
    start_idx: int | None = None
    end_idx: int = len(lines)
    heading_level = 2

    for i, line in enumerate(lines):
        m = _HEADING_RE.match(line)
        if not m:
            continue
        lvl = len(m.group(1))
        name = m.group(2).strip().lower()
        if start_idx is None:
            if lvl >= 2 and name == target_norm:
                start_idx = i
                heading_level = lvl
        else:
            if lvl <= heading_level:
                end_idx = i
                break

    clean_new = new_content.replace("\r\n", "\n").strip()
    if start_idx is None:
        base = body.rstrip("\n")
        prefix = f"{base}\n\n" if base else ""
        return f"{prefix}## {section_title.strip()}\n{clean_new}\n"

    heading_line = lines[start_idx]
    existing_block = "\n".join(lines[start_idx + 1 : end_idx]).strip()
    if append and existing_block:
        merged = f"{existing_block}\n{clean_new}"
    else:
        merged = clean_new

    rebuilt = lines[:start_idx] + [heading_line, merged, ""] + lines[end_idx:]
    return "\n".join(rebuilt).rstrip("\n") + "\n"


_LOG_PROJECT_LINE_RE = re.compile(r"^\s*[-*]\s+\*\*([^*]+?)\*\*\s*[:：]")


def _extract_log_project_key(line: str) -> str | None:
    """Extract normalized project key from a work-log bullet line like `- **proj**：...`."""
    m = _LOG_PROJECT_LINE_RE.match(line)
    if not m:
        return None
    return re.sub(r"\s+", " ", m.group(1).strip()).lower()


def _find_section_bounds(lines: list[str], section_title: str) -> tuple[int | None, int]:
    """Locate (start_idx, end_idx) of a markdown section heading (>= H2)."""
    target_norm = section_title.strip().lower()
    start_idx: int | None = None
    end_idx = len(lines)
    heading_level = 2

    for i, line in enumerate(lines):
        m = _HEADING_RE.match(line)
        if not m:
            continue
        lvl = len(m.group(1))
        name = m.group(2).strip().lower()
        if start_idx is None:
            if lvl >= 2 and name == target_norm:
                start_idx = i
                heading_level = lvl
        elif lvl <= heading_level:
            end_idx = i
            break
    return start_idx, end_idx


def check_log_section_dropped_keys(body: str, section_title: str, new_content: str) -> list[str]:
    """Return project keys present in an existing _logs section that would be dropped by replacing it."""
    lines = body.replace("\r\n", "\n").splitlines()
    start_idx, end_idx = _find_section_bounds(lines, section_title)
    if start_idx is None:
        return []
    existing_keys: dict[str, str] = {}
    for line in lines[start_idx + 1 : end_idx]:
        m = _LOG_PROJECT_LINE_RE.match(line)
        if m:
            raw_label = re.sub(r"\s+", " ", m.group(1).strip())
            existing_keys.setdefault(raw_label.lower(), raw_label)
    if not existing_keys:
        return []

    incoming_keys: set[str] = set()
    for line in new_content.replace("\r\n", "\n").splitlines():
        key = _extract_log_project_key(line)
        if key:
            incoming_keys.add(key)

    return [label for key, label in existing_keys.items() if key not in incoming_keys]


_LOG_DATE_SECTION_RE = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})\s*$")


def filter_duplicate_section_lines(body: str, section_title: str, new_content: str) -> str:
    """Drop incoming lines that already exist verbatim in `section_title` (preserves order)."""
    lines = body.replace("\r\n", "\n").splitlines()
    start_idx, end_idx = _find_section_bounds(lines, section_title)
    if start_idx is None:
        return new_content.strip()
    existing = {line.strip() for line in lines[start_idx + 1 : end_idx] if line.strip()}
    kept: list[str] = []
    seen_new: set[str] = set()
    for line in new_content.replace("\r\n", "\n").splitlines():
        s = line.strip()
        if not s:
            continue
        if s in existing or s in seen_new:
            continue
        seen_new.add(s)
        kept.append(line.rstrip())
    return "\n".join(kept).strip()


def find_latest_unconsolidated_log_section(
    body: str,
    *,
    before_date: str,
    consolidated_dates: set[str],
    min_entries: int = 2,
) -> tuple[str, str, int] | None:
    """Find the most recent `## YYYY-MM-DD` section earlier than `before_date` needing consolidation.

    Returns (date_str, section_body, entry_count) or None.
    """
    lines = body.replace("\r\n", "\n").splitlines()
    sections: list[tuple[str, str, int]] = []
    cur_date: str | None = None
    cur_lines: list[str] = []

    def _flush() -> None:
        if cur_date is None:
            return
        if cur_date >= before_date or cur_date in consolidated_dates:
            return
        non_empty = [ln.rstrip() for ln in cur_lines if ln.strip()]
        if len(non_empty) >= min_entries:
            sections.append((cur_date, "\n".join(non_empty), len(non_empty)))

    for ln in lines:
        m = _LOG_DATE_SECTION_RE.match(ln.strip())
        if m:
            _flush()
            cur_date = m.group(1)
            cur_lines = []
        elif ln.startswith("## "):
            _flush()
            cur_date = None
            cur_lines = []
        elif cur_date is not None:
            cur_lines.append(ln)
    _flush()

    if not sections:
        return None
    sections.sort(key=lambda item: item[0], reverse=True)
    return sections[0]


def replace_single_line(
    body: str,
    section_title: str | None,
    match: str,
    new_line: str,
) -> tuple[str, str]:
    """Surgically replace (or delete if new_line is blank) exactly one line matching `match`.

    If `section_title` is given, restricts matching to that section.
    Raises ValueError if 0 or >1 lines match so callers never silently edit the wrong line.
    Returns (updated_body, previous_line).
    """
    needle = match.strip()
    if not needle:
        raise ValueError("`match` must be a non-empty substring for replace_line.")

    lines = body.replace("\r\n", "\n").splitlines()
    if section_title:
        start_idx, end_idx = _find_section_bounds(lines, section_title)
        if start_idx is None:
            raise ValueError(f"Section '{section_title}' not found.")
        search_range = range(start_idx + 1, end_idx)
    else:
        search_range = range(len(lines))

    hit_indices = [i for i in search_range if needle in lines[i]]
    if len(hit_indices) == 0:
        raise ValueError(f"No line matched {needle!r}.")
    if len(hit_indices) > 1:
        candidates = [lines[i].strip() for i in hit_indices[:5]]
        raise ValueError(
            f"Ambiguous match {needle!r}: matched {len(hit_indices)} lines; "
            f"provide a more specific substring. Candidates: {candidates}"
        )

    idx = hit_indices[0]
    old_line = lines[idx]
    replacement = new_line.replace("\r\n", "\n").strip()
    if replacement:
        lines[idx] = replacement
    else:
        del lines[idx]

    updated = "\n".join(lines).rstrip("\n")
    return (updated + "\n") if updated else "", old_line


def iter_vault_markdown_files(vault_root: Path) -> list[Path]:
    """Return sorted list of all Markdown files in vault_root excluding system dirs."""
    if not vault_root.exists():
        return []
    files: list[Path] = []
    for root, dirs, filenames in os.walk(vault_root):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and not d.startswith("."))
        for fname in sorted(filenames):
            if fname.endswith(".md") and not fname.startswith("."):
                files.append(Path(root) / fname)
    return files


def resolve_target_rel_path(
    *,
    doc_type: str,
    title: str,
    domain: str = "all",
    project: str | None = None,
    alias: str | None = None,
    category: str | None = None,
) -> str:
    """Compute a clean canonical relative path inside the 5-folder vault."""
    file_slug = slugify(alias or title)
    if category and category in TOP_CATEGORIES:
        cat = category
    elif doc_type == "template" or category == "_templates":
        return f"_templates/{file_slug}.md"
    elif doc_type == "log" or category == "_logs":
        sub = slugify(domain) if domain and domain != "all" else "general"
        return f"_logs/{sub}/{file_slug}.md"
    elif doc_type in ("self", "now", "policy", "self_private"):
        cat = "01_me"
    elif doc_type == "person":
        cat = "02_people"
    elif doc_type == "project" or project:
        cat = "03_projects"
    elif doc_type in ("server", "repo", "service", "tool", "asset"):
        cat = "04_assets"
    else:
        cat = "05_knowledge"

    if cat == "01_me":
        return f"01_me/{file_slug}.md"
    if cat == "02_people":
        return f"02_people/{file_slug}.md"
    if cat == "03_projects":
        proj_slug = slugify(project or alias or title)
        if doc_type == "project":
            return f"03_projects/{proj_slug}/_project.md"
        return f"03_projects/{proj_slug}/{file_slug}.md"
    if cat == "04_assets":
        return f"04_assets/{file_slug}.md"
    return f"05_knowledge/{file_slug}.md"


def init_vault_structure(vault_root: Path, *, with_samples: bool = True) -> list[str]:
    """Create the canonical 5-folder MirrorBrain vault structure (idempotent)."""
    created: list[str] = []
    dirs = [
        vault_root / "01_me",
        vault_root / "02_people",
        vault_root / "03_projects",
        vault_root / "04_assets",
        vault_root / "05_knowledge",
        vault_root / "_templates",
        vault_root / ".mirrorbrain",
    ]
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)

    if not with_samples:
        return created

    ts = now_iso()
    templates: dict[str, str] = {
        "01_me/persona.md": render_markdown(
            {
                "id": "me-persona",
                "type": "self",
                "title": "个人画像、习惯与自主边界",
                "domain": "all",
                "brief": True,
                "status": "active",
                "version": 1,
                "summary": "个人身份、回复风格、默认工作习惯与 AI 自主决策红线。",
                "updated_at": ts,
            },
            "# 我是谁与规矩\n\n"
            "## 沟通与决策风格\n"
            "- 先给结论与方案对比，再展开细节。\n\n"
            "## 默认工作习惯\n"
            "- 在此补充你的常用工具链、代码/文档规范。\n\n"
            "## AI 自主边界\n"
            "- 可直接执行：检索知识、按习惯写代码与单测、整理非核心笔记。\n"
            "- 必须先问我：生产环境变更、删除重要数据、对外发承诺、修改本文件。\n",
        ),
        "01_me/now.md": render_markdown(
            {
                "id": "me-now",
                "type": "now",
                "title": "当前焦点",
                "domain": "all",
                "brief": True,
                "status": "active",
                "version": 1,
                "summary": "本周正在推进的核心主线与当前卡点（建议保持在 20 行以内）。",
                "updated_at": ts,
            },
            "# 本周焦点\n\n"
            "- [work] 在此记录当前本职工作主线\n"
            "- [side] 在此记录私活或副业项目（如有）\n"
            "- [self] 搭建并开始使用 MirrorBrain 个人镜像大脑\n",
        ),
        "01_me/todo.md": render_markdown(
            {
                "id": "me-todo",
                "type": "self",
                "aliases": ["todo", "待办事项", "待办", "TODO", "任务清单"],
                "title": "待办事项",
                "domain": "all",
                "brief": False,
                "status": "active",
                "version": 1,
                "summary": "跨项目可执行待办清单（按本职工作、私活、个人与家庭分节，支持 Obsidian 勾选）。",
                "tags": ["self", "todo"],
                "updated_at": ts,
            },
            "# 待办事项\n\n"
            "## 本职工作 (work)\n"
            "- [ ] 在此记录需要跟进的本职待办\n\n"
            "## 私活 / 副业 (side)\n"
            "- [ ] 在此记录副业或合作项目待办\n\n"
            "## 个人与家庭 (self & family)\n"
            "- [ ] 体验 MirrorBrain：在任意 AI 客户端说「查下待办」或「补充一条待办」\n",
        ),
        "_templates/card-templates.md": render_markdown(
            {
                "id": "mirror-card-templates",
                "type": "template",
                "aliases": ["卡片模板", "写入模板", "card-templates", "templates"],
                "title": "MirrorBrain 知识卡片写入模板规范",
                "domain": "all",
                "brief": False,
                "status": "active",
                "version": 1,
                "summary": "五格目录的标准 Markdown 结构与 meta 字段样例；AI 新建卡片前按对应 ## 分节读取。",
                "tags": ["template", "writing-guide"],
                "updated_at": ts,
            },
            "# 知识卡片写入模板（AI 新建卡片前按对应 `##` 节读取）\n\n"
            "通用约定：正文用 `##` 分节便于按节精读；关联其他卡片使用 `[[别名或文件名]]`；"
            "不写 `domain` 默认 `all`，需归圈再显式写 `work` / `side` / `self` / `family`；"
            "切勿未经确认写入明文密码/Token。\n\n"
            "## 01_me\n"
            "- `doc_type`: `self` / `now` / `self_private`\n"
            "- `brief`: 仅 `persona.md`/`now.md` 设为 `true`；`todo.md`、体检/财务/偏好等一律 `false`（仅标题进 `index_map.me`）\n"
            "- `meta` 示例：`{\"name\": \"...\", \"work_email\": \"...\", \"github\": \"...\"}`\n"
            "- 推荐分节：`## 核心信息`、`## 长期偏好`、`## 红线与边界`\n\n"
            "## 02_people\n"
            "- `doc_type`: `person`；`domain`: 家人写 `family`，同事写 `work`，甲方/合作方写 `side`\n"
            "- `aliases`: 务必包含中文口语称呼，如 `[\"父亲\", \"我爸\", \"老爸\"]` 或 `[\"张三\", \"支付组张三\"]`\n"
            "- `meta` 示例（家人问诊）：`{\"relation\": \"父亲\", \"allergies\": [\"青霉素\"], \"current_medications\": [\"缬沙坦 80mg\"]}`\n"
            "- `meta` 示例（同事协作）：`{\"role\": \"后端负责人\", \"org\": \"...\", \"contact\": \"...\"}`\n"
            "- 推荐分节：`## 关键档案与禁忌`、`## 近期记录`、`## 沟通与协作偏好`\n\n"
            "## 03_projects\n"
            "- `doc_type`: `project`（写入 `03_projects/<project>/_project.md`）；`project`: 英文短标识\n"
            "- `domain`: 本职 `work` / 私活 `side` / 个人 `self`；`aliases`: 中英文项目名\n"
            "- `meta` 示例：`{\"repo\": \"...\", \"home_path\": \"...\", \"tech_stack\": \"...\", \"branch_rule\": \"...\", \"override_habits\": [\"本项目专属规矩（覆盖 01_me）\"]}`\n"
            "- 推荐分节：`## 架构与核心约定`、`## 强制红线`、`## 近期进度与关键决策`（用 `[[资产]]` 关联服务器与仓库）\n\n"
            "## 04_assets\n"
            "- `doc_type`: `server` / `service` / `tool` / `asset`\n"
            "- `aliases`: 机器简称、IP、中文俗称，如 `[\"dev-box\", \"公司电脑\", \"10.0.0.10\"]`\n"
            "- `meta` 示例：`{\"ssh_command\": \"ssh dev-box\", \"ip\": \"...\", \"url\": \"...\", \"ports\": [\"8080: web\"], \"credentials_ref\": []}`\n"
            "- 推荐分节：`## 连接与环境`、`## 核心目录与服务`、`## 运维红线`\n\n"
            "## 05_knowledge\n"
            "- `doc_type`: `knowledge`；`domain`: 通用经验默认 `all`，公司专属流程写 `work`\n"
            "- `aliases`: 方便直查的问题关键词；`tags`: 技术栈/场景标签\n"
            "- 推荐分节：`## 适用场景与症状`、`## 标准步骤 / 解决方案`、`## 踩坑与避坑说明`\n",
        ),
    }

    for rel, content in templates.items():
        target = vault_root / rel
        if not target.exists():
            write_text_atomic(target, content)
            created.append(rel)

    return created
