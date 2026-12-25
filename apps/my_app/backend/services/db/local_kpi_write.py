# -*- coding: utf-8 -*-
"""采集直写本机 PG。

2026-12-25 起，原先只 POST 到 192.168.100.19:8765 的写入，先在本机对应
schema 落一份，远程写入仍保留，用来对上一轮。对上之后把 KPI_REMOTE_WRITE
设为 0 即停止远程写入，不必再改调用方。

schema 与看板读侧一致（pg_mirror.MIRROR_DBS），不要用 database._resolve_pg_schema：
那个函数把 ran_kpi_daily.sqlite3 映到 ran_ume，而 15 分钟 / RNC / OLIB 看板读的是
ran_kpi。Orange 库 ran_kpi_daily_202606 才是 ran_ume。

没有唯一索引、调用方也没给主键的表不插入，避免把无主键日表写成重复行。
full_replace 会先清空再写入，只用于调用方明确要求整表替换的快照。
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger("local_kpi_write")

# 逻辑库名（DbWriter 的 db 参数）→ 本机 PG schema。
SCHEMA_BY_DB = {
    "db_ps_cs_cn.sqlite3": "cn_kpi",
    "ran_kpi_daily.sqlite3": "ran_kpi",
    "db.sqlite3": "native_db",
    "fw_db.sqlite": "fw",
    "fw_db.sqlite3": "fw",
    "ipran_ume_kpi.sqlite3": "ipran_ume",
    "ran_kpi_daily_202606.sqlite3": "ran_ume",
    "lbr_ms_sla_kpi.sqlite3": "ms_sla",
}

_FALSE = ("0", "false", "no", "off")

# 这两张表由 cm_data_export._write_app_db 无条件直写本机 app schema（与远程成败无关），
# 不再复制一份到 native_db，避免同一份小区明细存两遍。
LOCAL_HANDLED_ELSEWHERE = {("db.sqlite3", "cm_cell_data"), ("db.sqlite3", "cm_site_summary")}


def direct_write_enabled() -> bool:
    """本机直写。默认开。LOCAL_KPI_DIRECT_WRITE=0 可关，远程行为不变。"""
    return os.environ.get("LOCAL_KPI_DIRECT_WRITE", "1").strip().lower() not in _FALSE


def remote_write_enabled() -> bool:
    """远程写入。默认开，对账完成前不要关。KPI_REMOTE_WRITE=0 后只写本机。"""
    return os.environ.get("KPI_REMOTE_WRITE", "1").strip().lower() not in _FALSE


def schema_for(db: str) -> Optional[str]:
    return SCHEMA_BY_DB.get((db or "").strip())


def align_columns(existing: Sequence[str], columns: Sequence[str]) -> List[str]:
    """把调用方列名对齐到表上已有的列（大小写、63 字节截断）。新列保留原名。"""
    from backend.services.db.pg_mirror import _ident

    lookup = {_ident(c).lower(): c for c in existing}
    out = []
    for col in columns:
        out.append(lookup.get(_ident(col).lower(), col))
    return out


def _unique_indexes(cur, schema: str, table: str) -> List[List[str]]:
    cur.execute(
        """
        SELECT array_agg(a.attname ORDER BY u.ord)
        FROM pg_index ix
        JOIN pg_class t ON t.oid = ix.indrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        JOIN LATERAL unnest(ix.indkey) WITH ORDINALITY AS u(attnum, ord) ON true
        JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = u.attnum
        WHERE n.nspname = %s AND t.relname = %s
          AND ix.indisunique AND ix.indisvalid AND ix.indpred IS NULL
          AND ix.indexprs IS NULL
        GROUP BY ix.indexrelid
        """,
        (schema, table),
    )
    return [list(r[0]) for r in cur.fetchall() if r and r[0]]


def _same_cols(left: Sequence[str], right: Sequence[str]) -> bool:
    from backend.services.db.pg_mirror import _ident

    return [_ident(c).lower() for c in left] == [_ident(c).lower() for c in right]


def _pick_conflict(indexes: Sequence[Sequence[str]], pk: Sequence[str],
                   columns: Sequence[str]) -> List[str]:
    """选出 ON CONFLICT 能用的列。优先调用方主键，其次已有且列都在本次数据里的唯一索引。"""
    from backend.services.db.pg_mirror import _ident

    present = {_ident(c).lower() for c in columns}
    if pk and all(_ident(c).lower() in present for c in pk):
        for idx in indexes:
            if _same_cols(idx, pk):
                return list(idx)
        if not indexes:
            return list(pk)
    for idx in indexes:
        if all(_ident(c).lower() in present for c in idx):
            return list(idx)
    return []


def _table_columns(cur, schema: str, table: str) -> List[str]:
    cur.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position",
        (schema, table),
    )
    return [r[0] for r in cur.fetchall()]


def _normalize_rows(columns: Sequence[str], pk: Sequence[str],
                    rows: Sequence[Sequence[Any]]) -> List[List[Any]]:
    from backend.services.db.pg_mirror import _ident

    pk_set = {_ident(c).lower() for c in pk}
    width = len(columns)
    out = []
    for row in rows:
        vals = list(row[:width])
        if len(vals) < width:
            vals.extend([None] * (width - len(vals)))
        for i, col in enumerate(columns):
            if vals[i] is None and _ident(col).lower() in pk_set:
                vals[i] = ""
        out.append(vals)
    return out


def dedupe_by_conflict(columns: Sequence[str], pk: Sequence[str],
                       rows: Sequence[Sequence[Any]]) -> List[Sequence[Any]]:
    """同批里冲突键重复时只保留最后一行（Muse 1 复审阻断 3）。

    否则 execute_values 一次插入两条同键行，PG 的
    ``ON CONFLICT DO UPDATE command cannot affect row a second time`` 会整批失败。
    """
    if not pk:
        return list(rows)
    idx = [list(columns).index(c) for c in pk]
    last: Dict[tuple, Sequence[Any]] = {}
    for row in rows:
        key = tuple(row[i] if i < len(row) else None for i in idx)
        last[key] = row  # 首次出现的顺序不变，值用后面的覆盖 → 保末行
    return list(last.values())


def write_rows(db: str, table: str, columns: Sequence[str], rows: Sequence[Sequence[Any]],
               pk_columns: Optional[Sequence[str]] = None,
               mode: str = "upsert") -> Dict[str, Any]:
    """把一批行写入本机 PG。不抛给调用方的远程路径；失败放在返回值里。

    返回 ok=True 且 skipped 有值表示这次有意没写（开关关、库未映射、无主键）。
    """
    if not direct_write_enabled():
        return {"ok": True, "skipped": "disabled", "rows_written": 0}
    schema = schema_for(db)
    if not schema:
        return {"ok": True, "skipped": "unmapped", "rows_written": 0, "db": db}
    if not table or not columns:
        return {"ok": False, "error": "缺少表名或列", "rows_written": 0}
    if ((db or "").strip(), table) in LOCAL_HANDLED_ELSEWHERE:
        # 调用方已在本机别处写了这批行，报实际行数（Muse 1 复审阻断 1）。
        return {"ok": True, "skipped": "handled-elsewhere", "rows_written": len(rows), "schema": schema}
    # 空的 full_replace 会把已有表清空。调用方没带行就不动表。
    if not rows:
        return {"ok": True, "skipped": "empty", "rows_written": 0, "schema": schema}

    # 整段包进 try：import / 取连接失败也只能让本机这次没写成，不能拖死远程写入。
    conn = None
    cur = None
    locked = False
    try:
        from backend.services.db.pg_mirror import (
            MIRROR_LOCK_KEY, _connect, _ensure_schema, _ensure_table, _q, _upsert,
        )

        pk = list(pk_columns or [])
        conn = _connect()
        cur = conn.cursor()
        cur.execute("SET lock_timeout = '120s'")
        cur.execute("SET statement_timeout = '300s'")
        # 不阻塞等镜像锁：拿不到就让这一轮跳过（Muse 1 复审阻断 2），别把采集卡在锁上。
        cur.execute("SELECT pg_try_advisory_lock(%s)", (MIRROR_LOCK_KEY,))
        got_lock = cur.fetchone()[0]
        if not got_lock:
            conn.rollback()
            return {"ok": True, "skipped": "mirror-busy", "rows_written": 0, "schema": schema}
        locked = True
        _ensure_schema(cur, schema)
        existing = _table_columns(cur, schema, table)
        indexes = _unique_indexes(cur, schema, table) if existing else []
        aligned = align_columns(existing, columns) if existing else list(columns)
        conflict = [] if mode == "full_replace" else _pick_conflict(indexes, pk, aligned)
        if mode != "full_replace" and not conflict:
            conn.rollback()
            return {
                "ok": True, "skipped": "no-unique-key", "rows_written": 0,
                "schema": schema, "table": table,
            }
        # 已有同列唯一索引时不要再 CREATE INDEX：IP RAN 单表上千万行，重建索引会锁很久。
        index_pk = [] if indexes else conflict
        if mode == "full_replace":
            if existing:
                cur.execute(f"DELETE FROM {_q(schema)}.{_q(table)}")
            _ensure_table(cur, schema, table, aligned, pk)
            written = _upsert(cur, schema, table, aligned, [], _normalize_rows(aligned, [], rows))
        else:
            _ensure_table(cur, schema, table, aligned, index_pk)
            normalized = _normalize_rows(aligned, conflict, rows)
            written = _upsert(
                cur, schema, table, aligned, conflict,
                dedupe_by_conflict(aligned, conflict, normalized),
            )
        conn.commit()
        return {
            "ok": True, "rows_written": written, "schema": schema,
            "table": table, "mode": mode,
        }
    except Exception as exc:
        try:
            if conn is not None:
                conn.rollback()
        except Exception:
            logger.debug("回滚失败", exc_info=True)
        logger.warning("本机写入失败 %s/%s: %s", db, table, exc)
        return {"ok": False, "error": str(exc), "rows_written": 0, "schema": schema}
    finally:
        if conn is not None:
            if locked and cur is not None:
                try:
                    cur.execute("SELECT pg_advisory_unlock(%s)", (MIRROR_LOCK_KEY,))
                except Exception:
                    logger.warning("释放镜像锁失败", exc_info=True)
            conn.close()


# ============================================================================
# main_kpi_sync 的 Excel 上传（2026-12-25，第二步）
# ============================================================================
EXCEL_SITE_SUFFIX = "_Main_Kpi_Site_Daily"
EXCEL_GROUP_SUFFIX = "_Main_Kpi_group_Daily"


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


_METRIC_PREFIX_RE = re.compile(r"^\s*\d+\s*:\s*")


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

    lower = {_ident(c).lower(): c for c in existing}
    stripped: Dict[str, List[str]] = {}
    for c in existing:
        stripped.setdefault(_ident(_strip_metric_prefix(c)).lower(), []).append(c)
    out: List[str] = []
    used: Dict[str, str] = {}
    for col in columns:
        if col in existing:
            target = col
        elif _ident(col).lower() in lower:
            target = lower[_ident(col).lower()]
        else:
            cand = stripped.get(_ident(_strip_metric_prefix(col)).lower(), [])
            # 同一候选列重复出现（完全同名）去重后仍按多个处理；保持顺序
            cand = sorted(set(cand))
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
    """按精确键元组删旧行的 SQL（``%s`` 由 execute_values 展开为 VALUES 列表）。"""
    from backend.services.db.pg_mirror import _q

    alias = ", ".join(f"k{j}" for j in range(len(key_targets)))
    cond = " AND ".join(
        f"t.{_q(key_targets[j])} IS NOT DISTINCT FROM v.k{j}"
        for j in range(len(key_targets)))
    return (f"DELETE FROM {_q(schema)}.{_q(table)} AS t "
            f"USING (VALUES %s) AS v({alias}) WHERE {cond}")


def excel_slice_cols(table: str, headers: Sequence[str]):
    """Excel 本机写入的切片键。

    Group 日表：``(Begin Time, Group)``（Group 层与 NW 层同表，必须带 Group）。
    Site 日表：``(Begin Time, Group, 站点 ID)`` —— 同一站同一天可能出现在多个 Group
    的行里，不能只按 (Begin Time, 站点 ID) 去重/删除，否则会把其它 Group 的行压掉。
    文件没有 Group 列时返回两列，由 ``excel_group_guard_error`` 对已有表 fail-closed。
    """
    if table.endswith(EXCEL_GROUP_SUFFIX):
        if "Begin Time" in headers and "Group" in headers:
            return ["Begin Time", "Group"]
        return []
    if table.endswith(EXCEL_SITE_SUFFIX):
        idcol = next((c for c in ("SITE ID", "NodeB ID", "eNodeB ID") if c in headers), "")
        if "Begin Time" in headers and idcol:
            if "Group" in headers:
                return ["Begin Time", "Group", idcol]
            return ["Begin Time", idcol]
        return []
    return []


def write_excel_upload_local(db: str, table: str, file_bytes: bytes,
                             add_group_column: bool = False, group_value: str = "NW") -> Dict[str, Any]:
    """main_kpi 的 Excel 上传先写本机 native_db。

    只处理看板在用的 6 张 Site/Group 日表；Cell 日表本机没有宿主表，返回
    skipped=cell-table-not-local（仍由远程接收）。删除按本文件出现的精确键元组做
    （Site: (Begin Time, Group, 站点 ID)；Group/NW: (Begin Time, Group)），
    不按整天删：同站同日的多 Group 行、以及 Group/NW 两层同表互不覆盖。
    """
    if not direct_write_enabled():
        return {"ok": True, "skipped": "disabled", "rows_written": 0}
    schema = schema_for(db)
    if not schema:
        return {"ok": True, "skipped": "unmapped", "rows_written": 0, "db": db}
    if table.endswith("_Main_Kpi_Cell_Daily"):
        return {"ok": True, "skipped": "cell-table-not-local", "rows_written": 0, "schema": schema}
    if not (table.endswith(EXCEL_SITE_SUFFIX) or table.endswith(EXCEL_GROUP_SUFFIX)):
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
        cur.execute("SELECT pg_try_advisory_lock(%s)", (MIRROR_LOCK_KEY,))
        if not cur.fetchone()[0]:
            conn.rollback()
            return {"ok": True, "skipped": "mirror-busy", "rows_written": 0, "schema": schema}
        locked = True
        _ensure_schema(cur, schema)
        existing = _table_columns(cur, schema, table)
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
        # 同批同键保末行
        dedup: Dict[tuple, list] = {}
        for r in rows:
            dedup[tuple(r[i] for i in ki)] = r
        final_rows = list(dedup.values())
        # 按本文件出现的精确键元组删除旧行（2 或 3 列，一条 DELETE USING VALUES）。
        from psycopg2.extras import execute_values

        key_tuples = [tuple(r[i] for i in ki) for r in final_rows]
        # IS NOT DISTINCT FROM：NULL 键也能匹配旧行（补充阻断/新阻断 1）
        del_sql = slice_delete_sql(schema, table, key_targets)
        execute_values(cur, del_sql, key_tuples,
                       page_size=max(1, min(len(key_tuples), 1000)))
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
