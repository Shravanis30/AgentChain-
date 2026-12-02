"""Fix B2 Multi-Tenant GitHub Installations Migration

Revision ID: 007_fix_b2_github
Revises: 006_fix_b_columns
Create Date: 2026-09-02 13:30:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = '007_fix_b2_github'
down_revision: Union[str, Sequence[str], None] = '006_fix_b_columns'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("github_installations"):
        op.create_table(
            "github_installations",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("installation_id", sa.String(100), nullable=False),
            sa.Column("account_login", sa.String(100), nullable=False),
            sa.Column("account_type", sa.String(20), server_default="User", nullable=False),
            sa.Column("github_username", sa.String(100)),
            sa.Column("access_token", sa.Text()),
            sa.Column("avatar_url", sa.Text()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("user_id", "installation_id", name="uq_user_installation"),
        )
        op.create_index("idx_github_installations_user", "github_installations", ["user_id"])
        op.create_index("ix_github_installations_installation_id", "github_installations", ["installation_id"])
    else:
        columns = {column["name"] for column in inspector.get_columns("github_installations")}
        with op.batch_alter_table("github_installations") as batch_op:
            if "account_login" not in columns:
                batch_op.add_column(sa.Column("account_login", sa.String(100), server_default="", nullable=False))
            if "account_type" not in columns:
                batch_op.add_column(sa.Column("account_type", sa.String(20), server_default="User", nullable=False))
            batch_op.alter_column("github_username", existing_type=sa.String(100), nullable=True)
            batch_op.alter_column("access_token", existing_type=sa.Text(), nullable=True)

    if not inspector.has_table("build_jobs"):
        op.create_table(
            "build_jobs",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("agent_id", sa.String(36), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("agent_version_id", sa.String(36), sa.ForeignKey("agent_versions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("owner_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("installation_id", sa.String(100)),
            sa.Column("source_repo", sa.String(255), nullable=False),
            sa.Column("source_ref", sa.String(100), server_default="main", nullable=False),
            sa.Column("status", sa.String(20), server_default="QUEUED", nullable=False),
            sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
            sa.Column("lease_worker_id", sa.String(100)),
            sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_build_jobs_status", "build_jobs", ["status"])
    elif "installation_id" not in {column["name"] for column in inspector.get_columns("build_jobs")}:
        op.add_column("build_jobs", sa.Column("installation_id", sa.String(100)))

    if not inspector.has_table("agent_builds"):
        op.create_table(
            "agent_builds",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("agent_version_id", sa.String(36), sa.ForeignKey("agent_versions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("build_job_id", sa.String(36), sa.ForeignKey("build_jobs.id", ondelete="SET NULL")),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("image_digest", sa.String(255), nullable=False),
            sa.Column("build_strategy", sa.String(50), nullable=False),
            sa.Column("build_log", sa.Text(), nullable=False),
            sa.Column("built_at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    with op.batch_alter_table('build_jobs') as batch_op:
        batch_op.drop_column('installation_id')

    with op.batch_alter_table('github_installations') as batch_op:
        batch_op.drop_column('account_type')
        batch_op.drop_column('account_login')
