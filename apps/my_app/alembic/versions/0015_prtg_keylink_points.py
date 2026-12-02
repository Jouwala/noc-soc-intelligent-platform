"""Key Link 两天曲线本地表

Revision ID: 0015_prtg_keylink_points
Revises: 0014_prtg_logs_incidents
Create Date: 2026-12-02

只新增 prtg_keylink_points。页面「2 天」读这张表，不再在请求里向 PRTG
拉 24 条两天历史。downgrade 删表，不影响实时 2 小时图。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0015_prtg_keylink_points"
down_revision: Union[str, None] = "0014_prtg_logs_incidents"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "prtg_keylink_points",
        sa.Column("sensor_objid", sa.Integer(), nullable=False),
        sa.Column("sample_time", sa.DateTime(), nullable=False),
        sa.Column("in_kbit", sa.Float()),
        sa.Column("out_kbit", sa.Float()),
        sa.PrimaryKeyConstraint("sensor_objid", "sample_time", name="pk_prtg_keylink_point"),
    )
    op.create_index("ix_prtg_keylink_time", "prtg_keylink_points", ["sample_time"])


def downgrade() -> None:
    op.drop_index("ix_prtg_keylink_time", table_name="prtg_keylink_points")
    op.drop_table("prtg_keylink_points")
