"""Create rfctf_vms

Revision ID: 5d0c1f6f7a10
Revises:
Create Date: 2026-12-27

"""
import sqlalchemy as sa

from CTFd.plugins.migrations import get_all_tables

revision = "5d0c1f6f7a10"
down_revision = None
branch_labels = None
depends_on = None


def upgrade(op=None):
    # Another plugin's create_all() may have made it already
    if "rfctf_vms" in get_all_tables(op):
        return
    op.create_table(
        "rfctf_vms",
        sa.Column("user_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("transaction_id", sa.String(length=36), nullable=False),
        sa.Column("hostname", sa.String(length=64), nullable=False),
        sa.Column("fqdn", sa.String(length=255), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("private_key", sa.Text(), nullable=False),
        sa.Column("public_key", sa.Text(), nullable=False),
        sa.Column("requested_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("user_id"),
        sa.UniqueConstraint("transaction_id"),
    )


def downgrade(op=None):
    op.drop_table("rfctf_vms")
