# -*- coding: utf-8 -*-
"""main_kpi_sync 的 Excel 上传先写本机 native_db（2026-12-25 第二步）。

从 local_kpi_write 拆出：Excel 解析、指标列前缀对齐（含 PG 63 字节截断重建）、
切片键守卫、按精确键元组删除并插入。处理看板在用的 6 张 Site/Group 日表与
3 张 Cell 日表（Cell 表需由回填脚本先建好远端同构的本机表）。
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Sequence

from backend.services.db.local_kpi_write import (
    _table_columns, direct_write_enabled, remote_write_enabled, schema_for,
)

logger = logging.getLogger("local_kpi_excel")


# ============================================================================
EXCEL_SITE_SUFFIX = "_Main_Kpi_Site_Daily"
EXCEL_GROUP_SUFFIX = "_Main_Kpi_group_Daily"
EXCEL_CELL_SUFFIX = "_Main_Kpi_Cell_Daily"

# Cell 日表的切片键 = 全部维度列（指标列之前的所有列）。
# 2G 全维度唯一；3G/4G 远端历史里有**完全重复行**（全维度+指标都相同），
# 全维度已是能区分行的最大口径：历史回填保留重复行，后续 Excel 切片对
# 同批同键保末行（重复行无法再区分，与 Site/Group 的 dedupe 同语义）。
_CELL_SLICE_DIMS: Dict[str, tuple] = {
    "2G_Main_Kpi_Cell_Daily": (
        "Begin Time", "End Time", "Granularity", "Group", "SubnetWork ID",
        "SubnetWork Name", "ManagedElement ID", "Managed Element", "SITE ID",
        "SITE Name", "BTS ID", "BTS Name",
    ),
    "3G_Main_Kpi_Cell_Daily": (
        "Begin Time", "End Time", "Granularity", "Group", "SubnetWork ID",
        "SubnetWork Name", "ManagedElement ID", "RNC Managed NE", "NodeB ID",
        "NodeB Name", "Cell ID", "Cell Name",
    ),
    "4G_Main_Kpi_Cell_Daily": (
        "Begin Time", "End Time", "Granularity", "Group", "SubnetWork ID",
        "SubnetWork Name", "ManagedElement ID", "Managed\xa0Element", "eNodeB ID",
        "eNodeB Name", "E-UTRAN\xa0FDD\xa0Cell ID", "E-UTRAN\xa0FDD\xa0Cell Name",
        "eNodeBId", "cellId",
    ),
}


def _excel_cell_text(v):
    from datetime import date, datetime

    if v is None:
        return None
    if isinstance(v, float) and v != v:  # NaN
        return None
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d") + " 00:00:00"
    if isinstance(v, str):
        return v
    return str(v)


def _parse_excel_upload(file_bytes: bytes, add_group_column: bool, group_value: str):
    """读 xlsx 第一个表：表头 + 非空数据行；需要时补 Group 列。返回 (headers, rows)。"""
    import io

    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    try:
        ws = wb.active
        it = ws.iter_rows(values_only=True)
        try:
            head = next(it)
        except StopIteration:
            return [], []
        headers = [str(c).strip() if c is not None else f"col_{i}"
                   for i, c in enumerate(head)]
        n = len(headers)
        rows = []
        for r in it:
            vals = list(r) + [None] * (n - len(r))
            if all(v is None or str(v).strip() == "" for v in vals[:n]):
                continue
            rows.append([_excel_cell_text(v) for v in vals[:n]])
    finally:
        wb.close()
    if add_group_column:
        if "Group" in headers:
            gi = headers.index("Group")
            for r in rows:
                r[gi] = str(group_value)
        else:
            headers.append("Group")
            for r in rows:
                r.append(str(group_value))
    return headers, rows


_METRIC_PREFIX_RE = re.compile(r"^\s*(\d+)\s*:\s*")


def _strip_metric_prefix(name: str) -> str:
    """去掉 UME 指标列的数字 item 前缀（如 ``306004:TCH ...`` → ``TCH ...``）。"""
    return _METRIC_PREFIX_RE.sub("", str(name), count=1).strip()


def align_excel_columns(existing: Sequence[str], columns: Sequence[str]) -> List[str]:
    """Excel 表头 → 表上已有列的对齐（前缀感知，Muse 1 审核阻断 4/补充阻断 4）。

    优先级：精确 → 大小写不敏感 → 剥离 ``^\\d+:`` 指标前缀后的唯一匹配。
    剥前缀命中多个已有列视为歧义，抛 ValueError（调用方 ok=False，不写库）；
    两个表头落到同一已有列也抛错。完全匹配不上的当作新列保留原名。
    """
    from backend.services.db.pg_mirror import _ident

    def _colkey(name: str) -> str:
        # PG 列名与 Excel 表头都可能一侧是 NBSP、一侧普通空格（4G Managed Element /
        # E-UTRAN FDD Cell ID 等）；比较前统一把 NBSP 归空格并 trim。保留原始
        # 已有列名用于写库（不修改 existing 本身）。
        return _ident(str(name)).replace("\xa0", " ").strip().lower()

    lower: Dict[str, str] = {}
    for c in existing:
        lower.setdefault(_colkey(c), c)

    def _candidates(col: str) -> List[str]:
        """已有列里可能对应 Excel 表头 col 的候选（处理 PG 63 字节截断）。

        关键：带数字前缀的 DB 列被截断后，剥掉前缀只剩 63-len(prefix) 字节，
        与 Excel 完整表头截到 63 字节不相等。所以要用已有列**原始前缀文本**
        （``m.group(0)``，含冒号后空格）重建 ``原始前缀+表头`` 再按 63 字节截断比较
        （真实 3G 列就是这样对上的；丢空格会让带空格前缀的截断列再次对不上）。

        无前缀的已有列被截断（≤63 字节）时，``_ident(表头)`` 与已有列名相等，
        第一步的 base 比较已覆盖，**不再做「≥N 字节前缀 startswith」兜底**：
        PG 截断产物是 63 字节，短于 60 字节的已有列不可能是被截断的长名字，
        用前缀去凑会把新指标静默写进旧列（Issue #506）。
        """
        base = _strip_metric_prefix(col)
        base_id = _colkey(base)
        found = set()
        for e in existing:
            m = _METRIC_PREFIX_RE.match(e)
            ebase = _strip_metric_prefix(e)
            if _colkey(ebase) == base_id:
                found.add(e)
                continue
            if m and _colkey(m.group(0) + base) == _colkey(e):
                found.add(e)
                continue
        return sorted(found)

    out: List[str] = []
    used: Dict[str, str] = {}
    for col in columns:
        if col in existing:
            target = col
        elif _colkey(col) in lower:
            target = lower[_colkey(col)]
        else:
            cand = _candidates(col)
            if len(cand) == 1:
                target = cand[0]
            elif len(cand) > 1:
                raise ValueError(
                    f"列 '{col}' 剥前缀后匹配到多个已有列: {cand}")
            else:
                target = col
        if target in used:
            raise ValueError(
                f"表头 '{used[target]}' 与 '{col}' 都对齐到已有列 '{target}'")
        used[target] = col
        out.append(target)
    return out


def excel_group_guard_error(table: str, headers: Sequence[str],
                            existing: Sequence[str]) -> str:
    """Site 日表文件缺 Group 列而已有表含 Group：fail-closed，不许按天/按站退化删。"""
    if not table.endswith(EXCEL_SITE_SUFFIX):
        return ""
    if "Group" in headers:
        return ""
    if any(str(c).strip().lower() == "group" for c in (existing or [])):
        return "Site 文件缺 Group 列而已有表含 Group，拒绝退化删除"
    return ""


def slice_delete_sql(schema: str, table: str, key_targets: Sequence[str]) -> str:
    """按精确键元组删旧行的 SQL：等值 hash join 到事务内临时键表 ``_slice_keys``。

    2026-12-26 性能修复：原实现 ``USING (VALUES %s) + IS NOT DISTINCT FROM`` 在
    111 万行的 2G Cell 表 × 数千个 12 列键上被规划器退化为嵌套循环，实测 DELETE
    卡住 25 分钟以上。调用方已逐行拒绝空/NULL 切片键（见 write_excel_upload_local），
    因此对非空引用键 ``=`` 与 ``IS NOT DISTINCT FROM`` 等价；临时键表带真实统计
    （ANALYZE）后走 Hash Join，3000 键实测 DELETE 0.69s。键表由
    ``delete_excel_slices`` 在同一事务里创建（ON COMMIT DROP）并写入。
    """
    from backend.services.db.pg_mirror import _q

    cond = " AND ".join(
        f"t.{_q(key_targets[j])} = v.k{j}"
        for j in range(len(key_targets)))
    return (f"DELETE FROM {_q(schema)}.{_q(table)} AS t "
            f"USING _slice_keys AS v WHERE {cond}")


def delete_excel_slices(cur, schema: str, table: str,
                        key_targets: Sequence[str],
                        key_tuples: Sequence[Sequence[Any]]) -> None:
    """用事务内临时键表 + 等值 Hash Join 删除本轮 Excel 覆盖的旧切片行。"""
    from psycopg2.extras import execute_values

    if not key_tuples:
        return
    cols_def = ", ".join(f"k{j} text" for j in range(len(key_targets)))
    cur.execute(f"CREATE TEMP TABLE _slice_keys ({cols_def}) ON COMMIT DROP")
    execute_values(cur, "INSERT INTO _slice_keys VALUES %s", key_tuples, page_size=1000)
    cur.execute("ANALYZE _slice_keys")
    cur.execute(slice_delete_sql(schema, table, key_targets))


def _norm_header(c: str) -> str:
    """表头归一：NBSP（4G 的 ``Managed\\xa0Element``）按空格处理、去首尾空白、小写。"""
    return str(c).replace("\xa0", " ").strip().lower()


def find_site_me_col(headers: Sequence[str]) -> str:
    """Site 日表的 Managed Element 维度列（Issue #504）。

    Site 导出按 ME 分组（grouplayer 带 ``me``），同站同日同 Group 可能在不同 ME 下
    各有一行；切片键漏 ME 会在本机 dedup 压成一行、DELETE 又删两行只插一条。
    依次找：Managed Element（2G；4G 列名带 NBSP）→ RNC Managed NE（3G）→
    ManagedElement ID（三张表都有）。找不到返回 ""（旧测试数据可无 ME 列）。
    """
    norm = {_norm_header(h): h for h in headers}
    for target in ("managed element", "rnc managed ne", "managedelement id"):
        if target in norm:
            return norm[target]
    return ""


def excel_slice_cols(table: str, headers: Sequence[str]):
    """Excel 本机写入的切片键。

    Group 日表：``(Begin Time, Group)``（Group 层与 NW 层同表，必须带 Group）。
    Site 日表：``(Begin Time, Group, 站点 ID, ME 列)`` —— 同一站同一天可能出现在多个
    Group / 多个 Managed Element 的行里（Issue #504）；缺少 ME dimension 会在 dedup
    时把不同 ME 的行压掉、DELETE 误删。ME 列见 ``find_site_me_col``；找不到时退回
    不带 ME 的旧键。
    文件没有 Group 列时返回两列，由 ``excel_group_guard_error`` 对已有表 fail-closed。
    """
    if table.endswith(EXCEL_CELL_SUFFIX):
        dims = _CELL_SLICE_DIMS.get(table)
        if not dims:
            return []
        norm = {_norm_header(h): h for h in headers}
        # 全维度少一列都会让切片键变窄、误删/压行：缺任一维度就整批拒绝。
        if any(_norm_header(d) not in norm for d in dims):
            return []
        return [norm[_norm_header(d)] for d in dims]
    if table.endswith(EXCEL_GROUP_SUFFIX):
        if "Begin Time" in headers and "Group" in headers:
            return ["Begin Time", "Group"]
        return []
    if table.endswith(EXCEL_SITE_SUFFIX):
        idcol = next((c for c in ("SITE ID", "NodeB ID", "eNodeB ID") if c in headers), "")
        if "Begin Time" in headers and idcol:
            cols = ["Begin Time", "Group", idcol] if "Group" in headers else ["Begin Time", idcol]
            me = find_site_me_col(headers)
            if me and me not in cols:
                cols.append(me)
            return cols
        return []
    return []


def dedupe_rows_by_slice(rows: Sequence[Sequence[Any]],
                         key_indices: Sequence[int]) -> List[List[Any]]:
    """同批同切片键保末行；不同 ME（键不同）的行不会被合并。"""
    last: Dict[tuple, Any] = {}
    for r in rows:
        last[tuple(r[i] for i in key_indices)] = r
    return list(last.values())


def write_excel_upload_local(db: str, table: str, file_bytes: bytes,
                             add_group_column: bool = False, group_value: str = "NW") -> Dict[str, Any]:
    """main_kpi 的 Excel 上传先写本机 native_db。

    处理看板在用的 Site/Group/Cell 日表。删除按本文件出现的精确键元组做
    （Site: (Begin Time, Group, 站点 ID, ME 列)；Group/NW: (Begin Time, Group)；
    Cell: 全部维度列），不按整天删：同站同日的多 Group / 多 ME 行、以及
    Group/NW 两层同表互不覆盖。
    Cell 表必须先由回填脚本按远端同构列建好；缺表时 fail-closed，不能拿不带
    指标前缀的 Excel 表头建出一张与 bp_report/读侧不兼容的表。
    """
    if not direct_write_enabled():
        return {"ok": True, "skipped": "disabled", "rows_written": 0}
    schema = schema_for(db)
    if not schema:
        return {"ok": True, "skipped": "unmapped", "rows_written": 0, "db": db}
    is_cell = table.endswith(EXCEL_CELL_SUFFIX)
    if not (table.endswith(EXCEL_SITE_SUFFIX) or table.endswith(EXCEL_GROUP_SUFFIX) or is_cell):
        return {"ok": True, "skipped": "excel-not-local", "rows_written": 0, "schema": schema}

    conn = None
    cur = None
    locked = False
    try:
        from backend.services.db.pg_mirror import (
            MIRROR_LOCK_KEY, _connect, _ensure_schema, _ensure_table, _q, _upsert,
        )

        headers, rows = _parse_excel_upload(file_bytes, add_group_column, group_value)
        if not headers or not rows:
            return {"ok": True, "skipped": "empty", "rows_written": 0, "schema": schema}
        slice_cols = excel_slice_cols(table, headers)
        if not slice_cols:
            return {"ok": False, "error": "无法确定切片键", "rows_written": 0, "schema": schema}
        ki = [list(headers).index(sc) for sc in slice_cols]
        # 任一行切片键为空/NULL 即拒绝整批（补充阻断 5）：空 ID 多行会被 dedup 压掉，
        # NULL 键又会破坏按切片幂等替换。
        for r in rows:
            for i in ki:
                if r[i] is None or str(r[i]).strip() == "":
                    return {"ok": False, "error": "切片键为空(None/空串)，拒绝写入",
                            "rows_written": 0, "schema": schema}

        conn = _connect()
        cur = conn.cursor()
        cur.execute("SET lock_timeout = '120s'")
        cur.execute("SET statement_timeout = '300s'")
        if remote_write_enabled():
            cur.execute("SELECT pg_try_advisory_lock(%s)", (MIRROR_LOCK_KEY,))
            if not cur.fetchone()[0]:
                conn.rollback()
                return {"ok": True, "skipped": "mirror-busy", "rows_written": 0, "schema": schema}
        else:
            # 远程关闭后本机是唯一权威：等锁，不能因 mirror-busy 跳过整批。
            cur.execute("SELECT pg_advisory_lock(%s)", (MIRROR_LOCK_KEY,))
        locked = True
        _ensure_schema(cur, schema)
        existing = _table_columns(cur, schema, table)
        if is_cell and not existing:
            conn.rollback()
            return {"ok": False, "error": "Cell 本机表不存在，需先执行回填建表（拒绝按 Excel 表头建表）",
                    "rows_written": 0, "schema": schema}
        guard_err = excel_group_guard_error(table, headers, existing)
        if guard_err:
            conn.rollback()
            return {"ok": False, "error": guard_err, "rows_written": 0, "schema": schema}
        try:
            aligned = (align_excel_columns(existing, headers) if existing
                       else list(headers))
        except ValueError as exc:
            conn.rollback()
            return {"ok": False, "error": str(exc), "rows_written": 0, "schema": schema}
        # 已有表有历史重复行，不能建唯一索引；用切片替换，不依赖索引。
        _ensure_table(cur, schema, table, aligned, [])
        key_targets = []
        for sc in slice_cols:
            pos = list(headers).index(sc)
            key_targets.append(aligned[pos])
        # 同批同键保末行（Site 键含 ME，不同 ME 的同站同日同 Group 两行都会保留）
        final_rows = dedupe_rows_by_slice(rows, ki)
        # 按本文件出现的精确键元组删除旧行（键已保证非空非 NULL；临时键表等值
        # Hash Join，避免百万行 Cell 表上 IS NOT DISTINCT FROM 退化为嵌套循环）。
        key_tuples = [tuple(r[i] for i in ki) for r in final_rows]
        delete_excel_slices(cur, schema, table, key_targets, key_tuples)
        written = _upsert(cur, schema, table, aligned, [], final_rows)
        conn.commit()
        return {"ok": True, "rows_written": written, "schema": schema,
                "table": table, "mode": "excel-slice-replace"}
    except Exception as exc:
        try:
            if conn is not None:
                conn.rollback()
        except Exception:
            logger.debug("回滚失败", exc_info=True)
        logger.warning("Excel 本机写入失败 %s/%s: %s", db, table, exc)
        return {"ok": False, "error": str(exc), "rows_written": 0, "schema": schema}
    finally:
        if conn is not None:
            if locked and cur is not None:
                try:
                    cur.execute("SELECT pg_advisory_unlock(%s)", (MIRROR_LOCK_KEY,))
                except Exception:
                    logger.warning("释放镜像锁失败", exc_info=True)
            conn.close()
