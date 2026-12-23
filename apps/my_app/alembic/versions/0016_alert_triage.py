"""实时告警 V2 人工处置状态表

Revision ID: 0016_alert_triage
Revises: 0015_prtg_keylink_points
Create Date: 2026-12-22

只新增 alert_triage。实时告警表 realtime_alarm 由上游同步整表重建，不能直接
写入 ACK / 已解决状态；本表按告警 ID 保存 V2 页面的人工处置结果。
downgrade 只删本表，不影响上游告警快照。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0016_alert_triage"
down_revision: Union[str, None] = "0015_prtg_keylink_points"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "alert_triage",
        sa.Column("alert_id", sa.String(length=96), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("updated_by", sa.String(length=160), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            "status IN ('ACKED', 'RESOLVED')",
            name="ck_alert_triage_status",
        ),
        sa.PrimaryKeyConstraint("alert_id", name="pk_alert_triage"),
    )
    op.create_index("ix_alert_triage_status", "alert_triage", ["status"])


def downgrade() -> None:
    op.drop_index("ix_alert_triage_status", table_name="alert_triage")
    op.drop_table("alert_triage")
