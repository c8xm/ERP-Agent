"""Phase 2 schema: conversation_turns, static pgvector knowledge_documents, ops_approval_requests.

Revision ID: 20261214_0002
Revises: 20261214_0001
Create Date: 2026-12-14 16:20:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261214_0002"
down_revision: str | None = "20261214_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    json_t = _json_type()

    op.create_table(
        "conversation_turns",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("conversation_id", sa.String(128), nullable=False),
        sa.Column("external_user_id", sa.String(128), nullable=False),
        sa.Column("customer_id", sa.String(36), nullable=True),
        sa.Column("user_message", sa.Text(), nullable=False),
        sa.Column("ai_draft", sa.Text(), nullable=True),
        sa.Column("final_reply", sa.Text(), nullable=True),
        sa.Column("human_edited_reply", sa.Text(), nullable=True),
        sa.Column("is_human_takeover", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("suppressed_by_silence", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("metadata_json", json_t, nullable=False),
        sa.Column("learned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_conversation_turns_tenant_id", "conversation_turns", ["tenant_id"])
    op.create_index(
        "ix_conv_turns_tenant_conv_time",
        "conversation_turns",
        ["tenant_id", "platform", "conversation_id", "created_at"],
    )
    op.create_index(
        "ix_conv_turns_tenant_unlearned",
        "conversation_turns",
        ["tenant_id", "learned_at"],
    )

    op.create_table(
        "knowledge_documents",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("category", sa.String(64), nullable=False, server_default="faq"),
        sa.Column("source_type", sa.String(32), nullable=False, server_default="manual"),
        sa.Column("source_ref", sa.String(128), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("embedding_json", json_t, nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "content_hash", name="uq_knowledge_docs_tenant_hash"),
    )
    op.create_index("ix_knowledge_documents_tenant_id", "knowledge_documents", ["tenant_id"])
    op.create_index(
        "ix_knowledge_docs_tenant_category",
        "knowledge_documents",
        ["tenant_id", "category", "is_active"],
    )

    # Add native pgvector column + HNSW index on PostgreSQL 16
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE knowledge_documents ADD COLUMN embedding vector(256)")
        op.execute(
            """
            CREATE INDEX ix_knowledge_docs_embedding_hnsw
            ON knowledge_documents
            USING hnsw (embedding vector_cosine_ops)
            """
        )

    op.create_table(
        "ops_approval_requests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("thread_id", sa.String(64), nullable=False),
        sa.Column("action_type", sa.String(64), nullable=False),
        sa.Column("tool_name", sa.String(64), nullable=False),
        sa.Column("payload_json", json_t, nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("requested_by", sa.String(64), nullable=False, server_default="ops_agent"),
        sa.Column("decided_by", sa.String(64), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("result_json", json_t, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "thread_id", name="uq_ops_approvals_tenant_thread"),
    )
    op.create_index("ix_ops_approval_requests_tenant_id", "ops_approval_requests", ["tenant_id"])
    op.create_index(
        "ix_ops_approvals_tenant_status",
        "ops_approval_requests",
        ["tenant_id", "status"],
    )


def downgrade() -> None:
    op.drop_table("ops_approval_requests")
    op.drop_table("knowledge_documents")
    op.drop_table("conversation_turns")
