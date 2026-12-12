"""jobs.kind, payload, dedupe_key, run_after (Postgres-backed queue)

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.add_column(
        "jobs",
        sa.Column("kind", sa.String(length=32), server_default="review", nullable=False),
    )
    op.add_column(
        "jobs",
        sa.Column(
            "payload",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.add_column("jobs", sa.Column("dedupe_key", sa.String(length=255), nullable=True))
    op.add_column("jobs", sa.Column("run_after", sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table("jobs") as batch:  # batch mode: SQLite unit tests run migrations
        batch.create_unique_constraint(op.f("uq_jobs_dedupe_key"), ["dedupe_key"])


def downgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint(op.f("uq_jobs_dedupe_key"), type_="unique")
    op.drop_column("jobs", "run_after")
    op.drop_column("jobs", "dedupe_key")
    op.drop_column("jobs", "payload")
    op.drop_column("jobs", "kind")
