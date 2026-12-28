# -*- coding: utf-8 -*-
"""Site PM Snag 本地同步表（迁移 0017_pm_site_snags）。

- pm_site_snags：一张 Punchlist 工单一行，只存已脱敏的规范化结果；
  附件 JSON 仅在后端内部保留 `_ftp_path`，API 输出前统一去掉下划线字段。
- pm_site_snag_sync_state：单行增量水位与上次同步结果，供定时任务续跑、
  全量对账和页面告警使用。
"""
from sqlalchemy import BigInteger, Boolean, Column, DateTime, Integer, Text

from backend.database import Base


class PmSiteSnag(Base):
    __tablename__ = "pm_site_snags"

    wo_id = Column(BigInteger, primary_key=True, autoincrement=False)
    row_key = Column(Text, nullable=False)
    wo_num = Column(Text)
    parent_wo_num = Column(Text)
    site_name = Column(Text)
    site_id = Column(Text)
    county = Column(Text)
    category = Column(Text)
    site_matched = Column(Boolean, nullable=False, default=False)
    created_ms = Column(BigInteger)
    source_modified_ms = Column(BigInteger)
    pm_date = Column(Text)
    plan_date = Column(Text)
    status = Column(Text)
    completion_status = Column(Text)
    check_item_id = Column(Text)
    check_item = Column(Text)
    check_item_type = Column(Text)
    snag_description = Column(Text)
    result = Column(Text)
    action_taken = Column(Text)
    severity = Column(Text)
    auditor = Column(Text)
    spare_needed = Column(Text)
    assigned_to_json = Column(Text, nullable=False, default="[]")
    processed_by_json = Column(Text, nullable=False, default="[]")
    attachments_json = Column(Text, nullable=False, default="[]")
    synced_at = Column(DateTime)


class PmSiteSnagSyncState(Base):
    __tablename__ = "pm_site_snag_sync_state"

    id = Column(Integer, primary_key=True)
    watermark_ms = Column(BigInteger)
    last_synced_at = Column(DateTime)
    last_full_at = Column(DateTime)
    last_rows_total = Column(Integer, nullable=False, default=0)
    last_failed_details = Column(Integer, nullable=False, default=0)
