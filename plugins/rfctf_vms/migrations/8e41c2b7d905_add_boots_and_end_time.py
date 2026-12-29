"""Add boots and expires_at to rfctf_vms

Revision ID: 8e41c2b7d905
Revises: 5d0c1f6f7a10
Create Date: 2026-12-28

"""
import sqlalchemy as sa

from CTFd.plugins.migrations import get_columns_for_table

revision = "8e41c2b7d905"
down_revision = "5d0c1f6f7a10"
branch_labels = None
depends_on = None


def upgrade(op=None):
    if "boots" in get_columns_for_table(op, "rfctf_vms", names_only=True):
        return
    op.add_column("rfctf_vms", sa.Column("expires_at", sa.DateTime(), nullable=True))
    op.add_column(
        "rfctf_vms",
        sa.Column("boots", sa.Integer(), nullable=False, server_default="0"),
    )
    # A VM with an address has reported in at least once
    op.execute("UPDATE rfctf_vms SET boots = 1 WHERE fqdn IS NOT NULL")


def downgrade(op=None):
    op.drop_column("rfctf_vms", "expires_at")
    op.drop_column("rfctf_vms", "boots")
