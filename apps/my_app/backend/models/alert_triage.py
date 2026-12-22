"""实时告警 V2 的人工处置状态（与上游 clearstate 解耦）。

realtime_alarm 由同步任务周期性整表重建，不能把 ACK / 解决结果写回原表；
这里只记录操作员在 V2 页面做出的处置动作，按告警 ID 持久化，供列表回填状态。
"""

from sqlalchemy import BigInteger, CheckConstraint, Column, Index, String

from backend.database import Base


class AlertTriage(Base):
    __tablename__ = "alert_triage"
    __table_args__ = (
        CheckConstraint("status IN ('ACKED', 'RESOLVED')", name="ck_alert_triage_status"),
        Index("ix_alert_triage_status", "status"),
    )

    alert_id = Column(String(96), primary_key=True)
    status = Column(String(16), nullable=False)
    updated_by = Column(String(160), nullable=False)
    updated_at = Column(BigInteger, nullable=False)
