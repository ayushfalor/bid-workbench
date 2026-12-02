"""Three working tables plus one for settings. Agent-specific outputs live in JSONB, so no table per agent.

documents  every uploaded or seeded file: name, hash, size and its path in the
           file store (a shared volume, D-014); the bytes are not in the row
runs       every agent execution: it is the job queue, the progress feed and the
           audit log. A finished run is never modified, which is what makes the
           rival snapshot "frozen once computed"
scenarios  named what-ifs (input overrides) created from the UI or the chat
settings   one row per app-level setting; today only the Anthropic key saved
           from the Setup screen (D-012)
tender_facts  one row per fact per Reader run on a tender: field, value, clause,
           page, quote, verified, source (D-015); the run's JSON stays as the log
model_maps how a bid model is read: one row per extraction or confirmation, with
           every role's cell, evidence, confidence and alternatives (D-016)
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(32), index=True)  # workbook | tender | history
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    size_bytes: Mapped[int] = mapped_column(Integer)
    storage_path: Mapped[str | None] = mapped_column(String(300), nullable=True)  # relative to the file store
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (Index("ix_runs_queue", "status", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(32), index=True)  # reader | auditor | scout | rival | engine | copilot
    # queued | running | succeeded | failed
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=True, index=True
    )
    params: Mapped[dict] = mapped_column(JSONB, default=dict)
    result: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Scenario(Base):
    __tablename__ = "scenarios"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200))
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"))
    rival_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("runs.id"), nullable=True)
    overrides: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"Inputs!C21": 9.75, ...}
    source: Mapped[str] = mapped_column(String(16), default="ui")  # ui | chat
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class TenderFactRow(Base):
    __tablename__ = "tender_facts"
    __table_args__ = (
        UniqueConstraint("run_id", "field", "unusual", name="uq_tender_facts_run_field"),
        Index("ix_tender_facts_document_field", "document_id", "field"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    field: Mapped[str] = mapped_column(String(64))
    value: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # number, text, flag or band
    unit: Mapped[str] = mapped_column(String(64), default="")
    clause: Mapped[str] = mapped_column(String(32), default="")
    pdf_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    printed_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote: Mapped[str] = mapped_column(Text, default="")
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(16), default="rule")  # rule | llm | cache
    unusual: Mapped[bool] = mapped_column(Boolean, default=False)  # a clause a vanilla tender does not have
    meaning: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # what an unusual clause means for the bid
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)  # a person signed this fact off (D-017)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ModelMapRow(Base):
    __tablename__ = "model_maps"
    __table_args__ = (Index("ix_model_maps_document_id_id", "document_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    rules_version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))  # confirmed | proposed | refused
    confirmed_by: Mapped[str | None] = mapped_column(String(16), nullable=True)  # rules | user
    source: Mapped[str] = mapped_column(String(16), default="rules")  # rules | rules+llm | user
    roles: Mapped[list] = mapped_column(JSONB, default=list)  # [{role, cell, confidence, evidence, alternatives, ...}]
    missing_required: Mapped[list] = mapped_column(JSONB, default=list)
    probe: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # what moving the inputs did to equity IRR (D-018)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
