# -*- coding: utf-8 -*-
"""把 eflow_cr 里已写成的类别编码回填成显示名。

用法（在 apps/my_app 目录）：
    python -m backend.services.eflow.eflow_cr_category_backfill            # 试运行
    python -m backend.services.eflow.eflow_cr_category_backfill --apply    # 实际写库

只改 change_category / sub_category 两列，不改 _sync_time、其它列或行数。
映射与后续同步共用 eflow_cr_options，避免回填与增量各用一套字典。
"""
from __future__ import annotations

import argparse
from collections import Counter

from backend.database import get_raw_connection
from backend.services.eflow.eflow_cr_options import (
    cr_option_display, load_cr_option_maps,
)
from backend.services.eflow.eflow_data_mapper import CR_REFERER


def plan_updates(rows, option_maps):
    """返回需要更新的 (category, sub_category, change_request_id) 与统计。"""
    updates = []
    stats = Counter()
    for change_request_id, category, sub_category in rows:
        new_category = cr_option_display("changeCategory", category, option_maps)
        new_sub_category = cr_option_display("subCategory", sub_category, option_maps)
        if new_category != (category or ""):
            stats["category"] += 1
        if new_sub_category != (sub_category or ""):
            stats["sub_category"] += 1
        if new_category != category or new_sub_category != sub_category:
            updates.append((new_category, new_sub_category, change_request_id))
    return updates, stats


def run(apply: bool = False) -> dict:
    maps = load_cr_option_maps(CR_REFERER)
    conn = get_raw_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT change_request_id, change_category, sub_category FROM eflow_cr"
        )
        rows = cur.fetchall()
        updates, stats = plan_updates(rows, maps)
        if apply and updates:
            cur.executemany(
                "UPDATE eflow_cr SET change_category = ?, sub_category = ? "
                "WHERE change_request_id = ?",
                updates,
            )
            conn.commit()
    finally:
        conn.close()
    return {
        "total": len(rows),
        "changed": len(updates),
        "category_changed": stats["category"],
        "sub_category_changed": stats["sub_category"],
        "applied": bool(apply),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="实际写库；默认只统计")
    args = parser.parse_args()
    result = run(apply=args.apply)
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
