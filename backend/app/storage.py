"""Where uploaded files live: a content-addressed store on disk, shared by the api and the worker (D-014).

A file is written once under its SHA-256 (files/ab/abcd....xlsx) and never changed. The documents
row keeps the name, the hash, the size and that relative path; the bytes stay out of the database,
so a dump is small, a listing never drags a PDF along, and the store can move to object storage by
changing this module alone. In Docker the root is a named volume mounted into both containers.

A database from before this change still has the bytes in the row. On start they are copied out
once, the row gets its path, and the column is dropped.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Connection

from .config import get_settings

log = logging.getLogger(__name__)


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


class FileStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def relative(self, sha: str, ext: str) -> str:
        return f"{sha[:2]}/{sha}{ext}"

    def path(self, sha: str, ext: str) -> Path:
        return self.root / self.relative(sha, ext)

    def exists(self, sha: str, ext: str) -> bool:
        return self.path(sha, ext).is_file()

    def put(self, content: bytes, ext: str) -> tuple[str, str]:
        """Write once, atomically. Returns (sha, relative path). A second put of the same bytes is a no-op."""
        sha = sha256(content)
        path = self.path(sha, ext)
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".part")
            tmp.write_bytes(content)
            tmp.replace(path)
        return sha, self.relative(sha, ext)

    def get(self, sha: str, ext: str) -> bytes:
        return self.path(sha, ext).read_bytes()


def get_store() -> FileStore:
    root = Path(get_settings().files_dir)
    root.mkdir(parents=True, exist_ok=True)
    return FileStore(root)


def extension(filename: str) -> str:
    return "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def migrate_rows_to_store(conn: Connection) -> int:
    """Move file bytes out of documents.content into the store, once, on an older database.

    Runs inside init_db's lock. A fresh database never has the column, so this is a no-op there.
    """
    conn.execute(text("ALTER TABLE documents ADD COLUMN IF NOT EXISTS storage_path VARCHAR(300)"))
    has_content = conn.execute(
        text("SELECT 1 FROM information_schema.columns WHERE table_name = 'documents' AND column_name = 'content'")
    ).first()
    if has_content is None:
        return 0
    store = get_store()
    moved = 0
    rows = conn.execute(text("SELECT id, filename, content FROM documents WHERE content IS NOT NULL")).all()
    for doc_id, filename, content in rows:
        _, rel = store.put(bytes(content), extension(filename))
        conn.execute(text("UPDATE documents SET storage_path = :p WHERE id = :id"), {"p": rel, "id": doc_id})
        moved += 1
    conn.execute(text("ALTER TABLE documents DROP COLUMN content"))
    log.info("Moved %d file(s) out of the database into %s", moved, store.root)
    return moved
