"""Require authenticated ownership for GitHub installations."""

import sqlalchemy as sa
from alembic import op

revision = "008_verify_github_installations"
down_revision = "007_fix_b2_github"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("github_installations", sa.Column("verified_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("github_installations", "verified_at")
