"""Load the three sample files on first start, so a first visit lands on a ready workspace."""

from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import select

from .config import get_settings
from .db import SessionLocal
from .facts import backfill_from_runs
from .files import ALLOWED, detect_kind, detect_technology, document_path, materialize, sha256
from .maps import propose_and_save, queue_agents
from .models import Document, Run
from .storage import extension, get_store

log = logging.getLogger(__name__)


def add_document(
    filename: str, content: bytes, enqueue_reader: bool = True, sample: bool = False
) -> tuple[Document, bool, Run | None]:
    """Store a file (deduplicated by hash). Returns (document, created, reader_run).

    A bid model also gets its map (D-016). The Auditor and the Engine are queued only when the map
    is confirmed, by the rules or by a person; a proposed map waits on the Setup screen.
    """
    digest = sha256(content)
    with SessionLocal() as s:
        ext = extension(filename)
        existing = s.scalars(select(Document).where(Document.sha256 == digest)).first()
        if existing:
            _, existing.storage_path = get_store().put(content, ext)  # heals a store wiped under a kept database
            s.commit()
            return existing, False, None
        kind = detect_kind(filename, content)
        meta: dict = {"sample": sample}
        if kind == "workbook":
            meta["technology"] = detect_technology(materialize(digest, ext, content))
        _, rel = get_store().put(content, ext)
        doc = Document(
            kind=kind, filename=filename, sha256=digest, size_bytes=len(content), storage_path=rel, meta=meta
        )
        s.add(doc)
        s.flush()
        run = None
        if enqueue_reader:
            run = Run(kind="reader", document_id=doc.id, params={})
            s.add(run)
        s.commit()
        doc_id = doc.id
    if kind == "workbook":
        m = propose_and_save(doc_id, materialize(digest, ext))
        if enqueue_reader and m.status == "confirmed":
            queue_agents(doc_id)  # audited and priced by itself; the worker runs jobs in the order queued
    with SessionLocal() as s:
        return s.get(Document, doc_id), True, run


def seed_samples() -> int:
    folder = Path(get_settings().samples_dir)
    if not folder.is_dir():
        log.warning("Samples folder %s not found, skipping seed", folder)
        return 0
    created = 0
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() in ALLOWED:
            _, was_created, _ = add_document(path.name, path.read_bytes(), sample=True)
            created += int(was_created)
    if created:
        log.info("Seeded %d sample file(s) from %s", created, folder)
        queue_first_run()
    reread_stale_tenders()
    backfill_meta()
    backfill_from_runs()
    return created


def queue_first_run() -> None:
    """On a fresh database, run the whole pipeline once so the Brief fills in with no clicks.

    Readers are already queued per file. The rival model needs the history, and the engine needs
    the rival run before it, so the order here is the order the worker will execute them in.
    """
    with SessionLocal() as s:
        history = s.scalars(select(Document).where(Document.kind == "history").limit(1)).first()
        if history is not None:
            s.add(Run(kind="rival", document_id=history.id, params={}))
        for workbook in s.scalars(select(Document).where(Document.kind == "workbook")):
            s.add(Run(kind="engine", document_id=workbook.id, params={"reason": "first start, after the rivals"}))
        s.commit()


def reread_stale_tenders() -> int:
    """Queue a fresh Reader run for a tender whose stored result predates fact extraction.

    A database that outlived an upgrade keeps the old Reader result, which has no facts. Reading
    the tender again heals it; finished runs are never edited, so this is a new row.
    """
    queued = 0
    with SessionLocal() as s:
        for doc in s.scalars(select(Document).where(Document.kind == "tender")):
            latest = s.scalars(
                select(Run)
                .where(Run.kind == "reader", Run.document_id == doc.id)
                .order_by(Run.created_at.desc())
                .limit(1)
            ).first()
            if latest is None or latest.status in ("queued", "running"):
                continue
            result = latest.result or {}
            explained = all("meaning" in c for c in result.get("unusual_clauses", []))
            if latest.status == "succeeded" and "facts" in result and explained:
                continue
            s.add(Run(kind="reader", document_id=doc.id, params={"reason": "stored result predates this version"}))
            queued += 1
        s.commit()
    if queued:
        log.info("Queued %d fresh Reader run(s) for tenders read by an older version", queued)
    return queued


def backfill_meta() -> int:
    """Older databases have documents without a plant type or a sample flag. Fill them in once.

    A document's meta is a label, not an agent result, so updating it does not break the rule
    that finished runs are never edited.
    """
    folder = Path(get_settings().samples_dir)
    sample_hashes = (
        {sha256(p.read_bytes()) for p in folder.iterdir() if p.suffix.lower() in ALLOWED} if folder.is_dir() else set()
    )
    touched = 0
    with SessionLocal() as s:
        for doc in s.scalars(select(Document)):
            meta = dict(doc.meta or {})
            if "sample" in meta and (doc.kind != "workbook" or "technology" in meta):
                continue
            meta.setdefault("sample", doc.sha256 in sample_hashes)
            if doc.kind == "workbook" and "technology" not in meta:
                meta["technology"] = detect_technology(document_path(doc))
            doc.meta = meta
            touched += 1
        s.commit()
    return touched
