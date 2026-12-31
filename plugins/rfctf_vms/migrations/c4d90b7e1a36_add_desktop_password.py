"""Add desktop_password to rfctf_vms

Revision ID: c4d90b7e1a36
Revises: 8e41c2b7d905
Create Date: 2026-12-29

"""
import sqlalchemy as sa

from CTFd.plugins.migrations import get_columns_for_table

revision = "c4d90b7e1a36"
down_revision = "8e41c2b7d905"
branch_labels = None
depends_on = None


def upgrade(op=None):
    if "desktop_password" in get_columns_for_table(op, "rfctf_vms", names_only=True):
        return
    op.add_column("rfctf_vms", sa.Column("desktop_password", sa.String(64), nullable=True))


def downgrade(op=None):
    op.drop_column("rfctf_vms", "desktop_password")
