"""Site PM Snag 本地同步表与增量水位

Revision ID: 0017_pm_site_snags
Revises: 0016_alert_triage
Create Date: 2026-12-28

只新增 pm_site_snags（规范化后的 Punchlist 工单）与单行同步状态表；
不修改任何既有表。降级删除两张新表，页面需回退到只读上游版本。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0017_pm_site_snags"
down_revision: Union[str, None] = "0016_alert_triage"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "pm_site_snags",
        sa.Column("wo_id", sa.BigInteger(), nullable=False),
        sa.Column("row_key", sa.Text(), nullable=False),
        sa.Column("wo_num", sa.Text()),
        sa.Column("parent_wo_num", sa.Text()),
        sa.Column("site_name", sa.Text()),
        sa.Column("site_id", sa.Text()),
        sa.Column("county", sa.Text()),
        sa.Column("category", sa.Text()),
        sa.Column("site_matched", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_ms", sa.BigInteger()),
        sa.Column("source_modified_ms", sa.BigInteger()),
        sa.Column("pm_date", sa.Text()),
        sa.Column("plan_date", sa.Text()),
        sa.Column("status", sa.Text()),
        sa.Column("completion_status", sa.Text()),
        sa.Column("check_item_id", sa.Text()),
        sa.Column("check_item", sa.Text()),
        sa.Column("check_item_type", sa.Text()),
        sa.Column("snag_description", sa.Text()),
        sa.Column("action_taken", sa.Text()),
        sa.Column("severity", sa.Text()),
        sa.Column("auditor", sa.Text()),
        sa.Column("spare_needed", sa.Text()),
        sa.Column("assigned_to_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("processed_by_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("attachments_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("synced_at", sa.DateTime()),
        sa.PrimaryKeyConstraint("wo_id", name="pk_pm_site_snags"),
    )
    op.create_index("ix_pm_site_snags_created_ms", "pm_site_snags", ["created_ms"])
    op.create_index("ix_pm_site_snags_parent_wo", "pm_site_snags", ["parent_wo_num"])
    op.create_index("ix_pm_site_snags_modified_ms", "pm_site_snags", ["source_modified_ms"])

    op.create_table(
        "pm_site_snag_sync_state",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("watermark_ms", sa.BigInteger()),
        sa.Column("last_synced_at", sa.DateTime()),
        sa.Column("last_full_at", sa.DateTime()),
        sa.Column("last_rows_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_failed_details", sa.Integer(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("id", name="pk_pm_site_snag_sync_state"),
    )


def downgrade() -> None:
    op.drop_table("pm_site_snag_sync_state")
    op.drop_index("ix_pm_site_snags_modified_ms", table_name="pm_site_snags")
    op.drop_index("ix_pm_site_snags_parent_wo", table_name="pm_site_snags")
    op.drop_index("ix_pm_site_snags_created_ms", table_name="pm_site_snags")
    op.drop_table("pm_site_snags")
