"""Site PM Snag 本地表补 Result 列

Revision ID: 0018_pm_site_snag_result
Revises: 0017_pm_site_snags
Create Date: 2026-12-28

Punchlist 每个 relationEntities 的 result 编码经规范化后存入 result 列
（如 1 → Pass (1)、2 → Fail (2)）。只加一列并保留历史行；旧行在下次
明细同步时补值，页面对该列为空时显示“—”，整列为空时自动隐藏。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0018_pm_site_snag_result"
down_revision: Union[str, None] = "0017_pm_site_snags"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("pm_site_snags", sa.Column("result", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("pm_site_snags") as batch_op:
        batch_op.drop_column("result")
