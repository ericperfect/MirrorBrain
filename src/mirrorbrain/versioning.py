"""Git-backed physical version control for the MirrorBrain vault."""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

from mirrorbrain.models import HistoryEntry


class GitVersionManager:
    """Manages an isolated, thread-safe Git repository rooted at the user's vault directory."""

    def __init__(
        self,
        vault_root: Path,
        *,
        auto_commit: bool = True,
        author_name: str = "MirrorBrain",
        author_email: str = "mirrorbrain@local",
    ) -> None:
        self.vault_root = vault_root.resolve()
        self.auto_commit = auto_commit
        self.author_name = author_name
        self.author_email = author_email
        self._lock = threading.RLock()

    @staticmethod
    def _norm_rel(rel_path: str) -> str:
        return rel_path.replace("\\", "/").lstrip("/")

    def _run_git(self, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["GIT_AUTHOR_NAME"] = self.author_name
        env["GIT_AUTHOR_EMAIL"] = self.author_email
        env["GIT_COMMITTER_NAME"] = self.author_name
        env["GIT_COMMITTER_EMAIL"] = self.author_email
        # Ensure UTF-8 paths and output on Windows
        cmd = ["git", "-c", "core.quotepath=false", "-c", "i18n.logOutputEncoding=utf-8", *args]
        return subprocess.run(
            cmd,
            cwd=str(self.vault_root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=check,
        )

    def _has_head(self) -> bool:
        proc = self._run_git(["rev-parse", "--verify", "HEAD"], check=False)
        return proc.returncode == 0

    def is_repo(self) -> bool:
        return (self.vault_root / ".git").exists()

    def ensure_repo(self) -> bool:
        """Initialize a Git repository inside vault_root if needed."""
        with self._lock:
            self.vault_root.mkdir(parents=True, exist_ok=True)
            gitignore = self.vault_root / ".gitignore"
            if not gitignore.exists():
                gitignore.write_text(
                    "# MirrorBrain derived cache & Obsidian workspace noise\n"
                    ".mirrorbrain/\n"
                    ".obsidian/workspace*.json\n"
                    ".obsidian/cache\n"
                    ".DS_Store\n"
                    "Thumbs.db\n",
                    encoding="utf-8",
                    newline="\n",
                )
            if not self.is_repo():
                self._run_git(["init"])
                self._run_git(["config", "user.name", self.author_name])
                self._run_git(["config", "user.email", self.author_email])
                return True
            return False

    def dirty_paths(self, rel_paths: list[str]) -> list[str]:
        """Return subset of rel_paths that currently have uncommitted worktree/index changes."""
        if not rel_paths:
            return []
        normed = list(dict.fromkeys(self._norm_rel(p) for p in rel_paths if p))
        if not normed:
            return []
        with self._lock:
            if not self.is_repo():
                return []
            proc = self._run_git(["status", "--porcelain", "-uall", "--", *normed], check=False)
            if proc.returncode != 0 or not proc.stdout.strip():
                return []
            dirty_set: set[str] = set()
            for raw_line in proc.stdout.splitlines():
                if len(raw_line) < 4:
                    continue
                path_part = raw_line[3:].strip()
                # Handle rename lines ("old -> new") and quoted paths
                if " -> " in path_part:
                    old_p, new_p = path_part.split(" -> ", 1)
                    dirty_set.add(self._norm_rel(old_p.strip('"')))
                    dirty_set.add(self._norm_rel(new_p.strip('"')))
                else:
                    dirty_set.add(self._norm_rel(path_part.strip('"')))
            return [p for p in normed if p in dirty_set]

    def has_uncommitted_changes(self, rel_path: str) -> bool:
        """Return True if a single vault file has uncommitted manual modifications."""
        return bool(self.dirty_paths([rel_path]))

    def commit_paths(self, rel_paths: list[str] | None, message: str) -> str | None:
        """Stage given relative paths (or all changes) and create a commit. Returns commit hash or None."""
        if not self.auto_commit:
            return None
        with self._lock:
            self.ensure_repo()
            normed: list[str] = []
            if rel_paths:
                normed = list(dict.fromkeys(self._norm_rel(p) for p in rel_paths if p))
                self._run_git(["add", "-A", "--", *normed])
                diff_check = self._run_git(
                    ["diff", "--cached", "--quiet", "--", *normed], check=False
                )
            else:
                self._run_git(["add", "-A"])
                diff_check = self._run_git(["diff", "--cached", "--quiet"], check=False)

            if diff_check.returncode == 0:
                return None

            if normed and self._has_head():
                # Commit only the requested paths so unrelated manually staged files are never swept in
                self._run_git(["commit", "--only", "-m", message, "--", *normed])
            else:
                self._run_git(["commit", "-m", message])

            rev = self._run_git(["rev-parse", "--short", "HEAD"])
            return rev.stdout.strip()

    def snapshot_if_dirty(self, rel_path: str, reason: str) -> str | None:
        """Preserve uncommitted manual edits on rel_path before AI modifies or reverts it."""
        if not self.auto_commit:
            return None
        normed = self._norm_rel(rel_path)
        with self._lock:
            if not self.is_repo() or not self.has_uncommitted_changes(normed):
                return None
            return self.commit_paths([normed], f"manual: snapshot ({reason}) {normed}")

    def snapshot_paths_if_dirty(
        self, rel_paths: list[str], message: str | None = None
    ) -> str | None:
        """Commit any still-dirty paths from rel_paths without touching their file contents."""
        if not self.auto_commit or not rel_paths:
            return None
        with self._lock:
            if not self.is_repo():
                return None
            dirty = self.dirty_paths(rel_paths)
            if not dirty:
                return None
            if message:
                commit_msg = message
            elif len(dirty) == 1:
                commit_msg = f"manual: edit {dirty[0]}"
            else:
                preview = ", ".join(dirty[:3])
                if len(dirty) > 3:
                    preview += f" +{len(dirty) - 3} more"
                commit_msg = f"manual: edit {len(dirty)} notes ({preview})"
            return self.commit_paths(dirty, commit_msg)

    def file_log(self, rel_path: str, limit: int = 10) -> list[HistoryEntry]:
        """Return Git commit history for a relative vault file."""
        with self._lock:
            if not self.is_repo():
                return []
            fmt = "%H%x1f%h%x1f%ai%x1f%an%x1f%s"
            proc = self._run_git(
                ["log", f"-n{max(1, limit)}", f"--pretty=format:{fmt}", "--", self._norm_rel(rel_path)],
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return []
            entries: list[HistoryEntry] = []
            for line in proc.stdout.splitlines():
                parts = line.split("\x1f")
                if len(parts) != 5:
                    continue
                entries.append(
                    HistoryEntry(
                        commit=parts[0],
                        short_commit=parts[1],
                        date=parts[2],
                        author=parts[3],
                        message=parts[4],
                    )
                )
            return entries

    def file_diff(
        self, rel_path: str, target_commit: str | None = None, compare_to: str = "HEAD"
    ) -> str:
        """Return unified diff for a file."""
        normed = self._norm_rel(rel_path)
        with self._lock:
            if not self.is_repo():
                return ""
            if target_commit:
                args = ["diff", target_commit, compare_to, "--", normed]
            else:
                # Show diff of latest commit affecting this file
                log = self.file_log(normed, limit=2)
                if not log:
                    return ""
                if len(log) == 1:
                    proc = self._run_git(["show", log[0].commit, "--", normed], check=False)
                    return proc.stdout
                args = ["diff", log[1].commit, log[0].commit, "--", normed]
            proc = self._run_git(args, check=False)
            return proc.stdout

    def show_file_at(self, rel_path: str, commit_ref: str) -> str | None:
        """Read a file's exact UTF-8 content at a specific commit."""
        with self._lock:
            if not self.is_repo():
                return None
            posix_rel = self._norm_rel(rel_path)
            proc = self._run_git(["show", f"{commit_ref}:{posix_rel}"], check=False)
            if proc.returncode != 0:
                return None
            return proc.stdout
