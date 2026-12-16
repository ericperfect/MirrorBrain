"""Core data models for MirrorBrain."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

CategoryType = Literal[
    "01_me",
    "02_people",
    "03_projects",
    "04_assets",
    "05_knowledge",
]

DocStatus = Literal["active", "superseded", "deprecated", "archived"]

TOP_CATEGORIES: tuple[str, ...] = (
    "01_me",
    "02_people",
    "03_projects",
    "04_assets",
    "05_knowledge",
)

CATEGORY_DEFAULT_TYPE: dict[str, str] = {
    "01_me": "self",
    "02_people": "person",
    "03_projects": "project",
    "04_assets": "asset",
    "05_knowledge": "knowledge",
}


class SectionChunk(BaseModel):
    """A heading-delimited section inside a Markdown document."""

    section_title: str
    level: int = 2
    body: str


class DocumentRecord(BaseModel):
    """Normalized representation of a Markdown note in the MirrorBrain vault."""

    id: str
    rel_path: str
    category: str
    doc_type: str = "note"
    domain: str = "all"  # work | life | family | all
    project: str | None = None
    title: str
    aliases: list[str] = Field(default_factory=list)
    summary: str = ""
    status: DocStatus = "active"
    version: int = 1
    brief: bool = False
    supersedes: str | None = None
    superseded_by: str | None = None
    tags: list[str] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)
    links: list[str] = Field(default_factory=list)
    sections: list[SectionChunk] = Field(default_factory=list)
    body: str = ""
    raw_frontmatter: dict[str, Any] = Field(default_factory=dict)
    content_hash: str = ""
    mtime: float = 0.0
    updated_at: str = ""


class SecretFinding(BaseModel):
    """A single detected potential secret inside content."""

    rule: str
    preview: str
    line: int = 1


class TokenPolicy(BaseModel):
    """Resolved authorization context for an incoming request."""

    name: str
    allowed_domains: list[str] = Field(default_factory=lambda: ["*"])
    permissions: list[str] = Field(default_factory=lambda: ["read", "write", "admin"])

    def can_access_domain(self, domain: str | None) -> bool:
        if "*" in self.allowed_domains:
            return True
        if not domain or domain == "all":
            return True
        return domain in self.allowed_domains

    def has_permission(self, perm: str) -> bool:
        if "admin" in self.permissions:
            return True
        return perm in self.permissions


class SearchHit(BaseModel):
    """Compact retrieval hit returned by mirror_search."""

    id: str
    title: str
    doc_type: str
    category: str
    domain: str
    project: str | None = None
    status: str = "active"
    version: int = 1
    hop: int = 1
    via: str | None = None
    score: float = 0.0
    summary: str = ""
    snippet: str = ""
    sections: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    rel_path: str = ""


class HistoryEntry(BaseModel):
    """A Git revision record for a vault document."""

    commit: str
    short_commit: str
    date: str
    author: str
    message: str
