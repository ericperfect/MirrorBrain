"""Git-backed physical version control for the MirrorBrain vault."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from mirrorbrain.models import HistoryEntry


class GitVersionManager:
    """Manages an isolated Git repository rooted at the user's vault directory."""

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

    def is_repo(self) -> bool:
        return (self.vault_root / ".git").exists()

    def ensure_repo(self) -> bool:
        """Initialize a Git repository inside vault_root if needed."""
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

    def commit_paths(self, rel_paths: list[str] | None, message: str) -> str | None:
        """Stage given relative paths (or all changes) and create a commit. Returns commit hash or None."""
        if not self.auto_commit:
            return None
        self.ensure_repo()
        if rel_paths:
            self._run_git(["add", "--", *rel_paths])
        else:
            self._run_git(["add", "-A"])

        # Check if anything is staged
        diff_check = self._run_git(["diff", "--cached", "--quiet"], check=False)
        if diff_check.returncode == 0:
            return None

        self._run_git(["commit", "-m", message])
        rev = self._run_git(["rev-parse", "--short", "HEAD"])
        return rev.stdout.strip()

    def file_log(self, rel_path: str, limit: int = 10) -> list[HistoryEntry]:
        """Return Git commit history for a relative vault file."""
        if not self.is_repo():
            return []
        fmt = "%H%x1f%h%x1f%ai%x1f%an%x1f%s"
        proc = self._run_git(
            ["log", f"-n{max(1, limit)}", f"--pretty=format:{fmt}", "--", rel_path],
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
        if not self.is_repo():
            return ""
        if target_commit:
            args = ["diff", target_commit, compare_to, "--", rel_path]
        else:
            # Show diff of latest commit affecting this file
            log = self.file_log(rel_path, limit=2)
            if not log:
                return ""
            if len(log) == 1:
                proc = self._run_git(["show", log[0].commit, "--", rel_path], check=False)
                return proc.stdout
            args = ["diff", log[1].commit, log[0].commit, "--", rel_path]
        proc = self._run_git(args, check=False)
        return proc.stdout

    def show_file_at(self, rel_path: str, commit_ref: str) -> str | None:
        """Read a file's exact UTF-8 content at a specific commit."""
        if not self.is_repo():
            return None
        posix_rel = rel_path.replace("\\", "/")
        proc = self._run_git(["show", f"{commit_ref}:{posix_rel}"], check=False)
        if proc.returncode != 0:
            return None
        return proc.stdout
