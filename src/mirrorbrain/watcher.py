"""Hot file watcher: watchdog (300ms debounce) + periodic mtime fallback for Windows/Docker."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from mirrorbrain.indexer import VaultIndexer
from mirrorbrain.vault import IGNORED_DIRS

logger = logging.getLogger("mirrorbrain.watcher")


def _is_ignored(vault_root: Path, raw_path: str) -> bool:
    try:
        rel = Path(raw_path).resolve().relative_to(vault_root)
    except ValueError:
        return True
    for part in rel.parts:
        if part in IGNORED_DIRS or part.startswith("."):
            return True
    return not raw_path.lower().endswith(".md")


class _DebouncedVaultHandler(FileSystemEventHandler):
    def __init__(self, vault_root: Path, queue: dict[str, tuple[str, float]], lock: threading.Lock) -> None:
        self.vault_root = vault_root
        self.queue = queue
        self.lock = lock

    def _schedule(self, kind: str, path: str) -> None:
        if _is_ignored(self.vault_root, path):
            return
        with self.lock:
            self.queue[str(Path(path).resolve())] = (kind, time.monotonic())

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule("upsert", str(event.src_path))

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule("upsert", str(event.src_path))

    def on_deleted(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule("delete", str(event.src_path))

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule("delete", str(event.src_path))
            self._schedule("upsert", str(event.dest_path))


class VaultWatcher:
    """Watches the Obsidian vault and incrementally updates SQLite within ~300ms."""

    def __init__(
        self,
        indexer: VaultIndexer,
        *,
        debounce_seconds: float = 0.3,
        poll_seconds: float = 30.0,
    ) -> None:
        self.indexer = indexer
        self.vault_root = indexer.vault_root
        self.debounce_seconds = debounce_seconds
        self.poll_seconds = poll_seconds
        self._queue: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._observer: Observer | None = None
        self._worker: threading.Thread | None = None

    def start(self) -> None:
        if self._observer is not None:
            return
        self._stop.clear()
        handler = _DebouncedVaultHandler(self.vault_root, self._queue, self._lock)
        observer = Observer()
        observer.schedule(handler, str(self.vault_root), recursive=True)
        observer.daemon = True
        observer.start()
        self._observer = observer

        worker = threading.Thread(target=self._run_loop, name="mirrorbrain-watcher", daemon=True)
        worker.start()
        self._worker = worker
        logger.info("VaultWatcher started on %s (poll fallback=%ss)", self.vault_root, self.poll_seconds)

    def stop(self) -> None:
        self._stop.set()
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=3.0)
            self._observer = None
        if self._worker is not None:
            self._worker.join(timeout=3.0)
            self._worker = None

    def _flush_pending(self) -> None:
        now = time.monotonic()
        ready: list[tuple[str, str]] = []
        with self._lock:
            for path_str, (kind, ts) in list(self._queue.items()):
                if now - ts >= self.debounce_seconds:
                    ready.append((path_str, kind))
                    del self._queue[path_str]

        for path_str, kind in ready:
            p = Path(path_str)
            try:
                rel = p.relative_to(self.vault_root).as_posix()
            except ValueError:
                continue
            try:
                if kind == "delete" or not p.exists():
                    self.indexer.remove_rel_path(rel)
                else:
                    self.indexer.index_file(p)
            except Exception as exc:
                logger.warning("Watcher failed to process %s (%s): %s", rel, kind, exc)

    def _run_loop(self) -> None:
        last_poll = time.monotonic()
        while not self._stop.is_set():
            self._flush_pending()
            now = time.monotonic()
            if self.poll_seconds > 0 and (now - last_poll) >= self.poll_seconds:
                last_poll = now
                try:
                    self.indexer.sync_diff()
                except Exception as exc:
                    logger.warning("Watcher periodic sync_diff failed: %s", exc)
            self._stop.wait(0.15)
