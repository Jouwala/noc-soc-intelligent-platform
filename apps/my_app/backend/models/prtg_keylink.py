# -*- coding: utf-8 -*-
"""Key Link 页签的本地 2 天曲线（5 分钟一格）。

地图实时图仍直接问 PRTG。这里只留「2 天」开关要用的采样，
避免每次打开页面都向 PRTG 拉 24 条两天历史。
"""
from sqlalchemy import Column, DateTime, Float, Index, Integer, PrimaryKeyConstraint

from backend.database import Base


class PrtgKeylinkPoint(Base):
    """一张地图流量图的 5 分钟 In/Out，单位 kbit/s。保留约 2 天。"""

    __tablename__ = "prtg_keylink_points"
    __table_args__ = (
        PrimaryKeyConstraint("sensor_objid", "sample_time", name="pk_prtg_keylink_point"),
        Index("ix_prtg_keylink_time", "sample_time"),
    )

    sensor_objid = Column(Integer, primary_key=True)
    # 与 Key Link 其它时间一样：PRTG 时钟的 naive UTC，接口再加 Z。
    sample_time = Column(DateTime, primary_key=True)
    in_kbit = Column(Float)
    out_kbit = Column(Float)
