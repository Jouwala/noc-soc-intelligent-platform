"""数据表浏览 API"""
import io
import logging
import json
import re
import os
import time
import threading
import uuid
import sqlite3
from urllib.parse import quote
from fastapi import APIRouter, Query, HTTPException, UploadFile, File, Form, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from backend.database import get_raw_connection, list_tables, DB_PATH
from backend.security import require_protected
from backend.dialect_helpers import table_columns, write_df, ensure_table_indexes
from backend.routers.upload import clean_column_name, UPLOAD_DIR
from backend.services.profiler import DataProfiler
import pandas as pd

router = APIRouter(prefix="/api/tables", tags=["tables"])
logger = logging.getLogger(__name__)

# ---------------- 列显示模板（持久化，跟随 DB_MODE 双模） ----------------
# 表名以 _ 开头：get_tables 列表接口会跳过下划线前缀表，Table Browser 不可见
TEMPLATE_TABLE = "_table_view_templates"


class ViewTemplateIn(BaseModel):
    table_name: str
    name: str
    columns: list


def _ensure_template_table(conn):
    """双模建表（sqlite/PG 语法一致），已存在则跳过。"""
    conn.execute(
        f'CREATE TABLE IF NOT EXISTS "{TEMPLATE_TABLE}" ('
        ' table_name TEXT NOT NULL,'
        ' name TEXT NOT NULL,'
        ' columns TEXT NOT NULL,'
        ' created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,'
        ' updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,'
        ' PRIMARY KEY (table_name, name))'
    )
    conn.commit()


@router.get("/view-templates")
def list_view_templates(table_name: str = Query(...)):
    """列出某表已保存的列显示模板"""
    with get_raw_connection() as conn:
        _ensure_template_table(conn)
        rows = conn.execute(
            f'SELECT table_name, name, columns, created_at, updated_at '
            f'FROM "{TEMPLATE_TABLE}" WHERE table_name = ? ORDER BY updated_at DESC',
            (table_name,)).fetchall()
        conn.close()
    result = []
    for r in rows:
        try:
            cols = json.loads(r[2])
            if not isinstance(cols, list):
                cols = []
        except Exception:
            cols = []
        result.append({
            "table_name": r[0], "name": r[1], "columns": cols,
            "created_at": str(r[3]), "updated_at": str(r[4]),
        })
    return {"templates": result}


@router.post("/view-templates")
def save_view_template(body: ViewTemplateIn):
    """保存列显示模板（同表同名覆盖）"""
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="模板名称不能为空")
    if not body.columns:
        raise HTTPException(status_code=400, detail="列清单不能为空")
    cols = [str(c).strip() for c in body.columns if str(c).strip()][:200]
    if not cols:
        raise HTTPException(status_code=400, detail="列清单不能为空")
    with get_raw_connection() as conn:
        if body.table_name not in list_tables():
            conn.close()
            raise HTTPException(status_code=404, detail=f"表 {body.table_name} 不存在")
        _ensure_template_table(conn)
        # 双模 upsert（sqlite 3.24+ 与 PG 均支持 ON CONFLICT DO UPDATE）
        conn.execute(
            f'INSERT INTO "{TEMPLATE_TABLE}" (table_name, name, columns, updated_at) '
            'VALUES (?, ?, ?, CURRENT_TIMESTAMP) '
            'ON CONFLICT(table_name, name) DO UPDATE SET '
            'columns = excluded.columns, updated_at = CURRENT_TIMESTAMP',
            (body.table_name, name, json.dumps(cols, ensure_ascii=False)))
        conn.commit()
        conn.close()
    logging.getLogger(__name__).info(
        "[TEMPLATE] 保存列模板: %s / %s (%d 列)", body.table_name, name, len(cols))
    return {"ok": True, "name": name, "columns": cols}


@router.delete("/view-templates")
def delete_view_template(table_name: str = Query(...), name: str = Query(...)):
    """删除列显示模板"""
    with get_raw_connection() as conn:
        _ensure_template_table(conn)
        conn.execute(
            f'DELETE FROM "{TEMPLATE_TABLE}" WHERE table_name = ? AND name = ?',
            (table_name, name))
        conn.commit()
        conn.close()
    return {"ok": True}


def _column_metadata(conn, table_name):
    """返回 [{name, type, notnull, pk}]，双模兼容。

    sqlite 用表值函数 pragma_table_info（等价于 PRAGMA table_info，
    但不在 PG 分支出现 sqlite 方言字面量）；PG 用 information_schema.columns。
    """
    if isinstance(conn, sqlite3.Connection):
        # ⚠️ SQLite 3.49 起 `notnull` 在表值函数里被当成保留字，裸写会报
        #    `near "notnull": syntax error`，必须加引号（双模下 PG 分支不受影响）。
        rows = conn.execute(
            'SELECT name, type, "notnull", pk FROM pragma_table_info(?)', (table_name,)
        ).fetchall()
        return [
            {"name": r[0], "type": r[1], "notnull": r[2], "pk": r[3]}
            for r in rows
        ]
    # 注意：多个 schema 可能都有同名表（如 app.eflow_tt 与 eflow.eflow_tt），
    # 若用 ANY(current_schemas(false)) 会把所有 schema 的列混合返回（如同时含
    # "Title" 与 "title"），生成的 WHERE "Title" LIKE ? 在 PG 上因大小写报
    # "字段 Title 不存在"。必须把列元数据限定到 search_path 中第一个包含该表的
    # schema —— 即 FROM "table" 实际解析到的那个 schema。
    rows = conn.execute(
        "SELECT column_name, data_type, is_nullable "
        "FROM information_schema.columns "
        "WHERE table_name = ? "
        "  AND table_schema = ("
        "      SELECT table_schema FROM information_schema.tables "
        "      WHERE table_name = ? AND table_schema = ANY(current_schemas(false)) "
        "      ORDER BY array_position(current_schemas(false), table_schema) "
        "      LIMIT 1"
        "  ) "
        "ORDER BY ordinal_position", (table_name, table_name)
    ).fetchall()
    return [
        {"name": r[0], "type": r[1], "notnull": 1 if r[2] == "NO" else 0, "pk": 0}
        for r in rows
    ]


def _is_text_type(type_str):
    """判断列是否适合做 LIKE 文本搜索（双模）。"""
    t = (type_str or "").lower()
    return t in ("", "text") or "char" in t or "clob" in t

# 仅允许纯标识符作为列名/排序字段，杜绝 SQL 注入（原 sort_by/column 直接拼接到 SQL）
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _safe_ident(name: str) -> bool:
    return isinstance(name, str) and bool(_IDENT_RE.match(name))


def _qi(name: str) -> str:
    """列 / 表标识符加双引号并转义内部双引号（sqlite / PG 通用）。"""
    return '"' + str(name).replace('"', '""') + '"'


# LIKE 的转义字符：用 `!` 而不是反斜杠 —— 反斜杠在 PG 的字符串字面量里
# 受 standard_conforming_strings 开关影响，`ESCAPE '!'` 双模行为完全一致。
_LIKE_ESCAPE_SQL = "ESCAPE '!'"


def _escape_like(s: str) -> str:
    """把用户输入里的 LIKE 通配符当**字面量**处理。

    旧实现直接拼 `%{search}%`，用户输入 `100%` / `a_b` 会被当成通配符，
    匹配出表里所有行。转义后搜索词里的 %、_ 只代表它们自己。
    """
    return str(s).replace("!", "!!").replace("%", "!%").replace("_", "!_")


def _like_lhs(col_name: str, type_str: str) -> str:
    """大小写不敏感的 LIKE 左值（关键修复）。

    PG 的 LIKE **大小写敏感**、SQLite 的 LIKE 默认只对 ASCII 不敏感，
    两边行为不一致正是「搜 Totota 有结果、搜 totota 没有结果」的根因
    （生产 DB_MODE=pg）。统一先转文本再 LOWER，参数也一并 lower，
    双模行为一致。SQLite 的 LOWER 只折叠 ASCII，但中文没有大小写概念、
    本项目搜索词以英文/数字为主，不受影响。
    """
    qi = _qi(col_name)
    if _is_text_type(type_str):
        return f"LOWER({qi})"
    # bigint / timestamp / numeric 等非文本列必须 CAST 后才能 LOWER / LIKE
    return f"LOWER(CAST({qi} AS TEXT))"


# 搜索框默认扫全列（最多 _SEARCH_MAX_COLS）。个别宽表用户只按身份找：
# master_site_db 的电话 / 地址 / 备注被全列 LIKE 命中后，站点库页会带出无关行。
# 值必须是真实列名；缺列就跳过该列。白名单一列都不在时返回恒假，
# **禁止**退回全列搜索（那正是这条白名单要挡住的行为）。
_SEARCH_COLUMNS = {
    "master_site_db": ("site_id", "site_name"),
}
_SEARCH_MAX_COLS = 200


def _columns_for_search(col_info, table_name):
    """返回参与搜索框 LIKE 的列元数据。

    None 表示该表配了白名单但一列都不存在：调用方必须当成「无匹配」，
    不能改扫全表。
    """
    allow = _SEARCH_COLUMNS.get(table_name)
    if not allow:
        return col_info[:_SEARCH_MAX_COLS]
    by_name = {c["name"]: c for c in col_info}
    picked = [by_name[name] for name in allow if name in by_name]
    missing = [name for name in allow if name not in by_name]
    if missing:
        logger.warning("[TABLES] %s 搜索白名单缺列: %s", table_name, ",".join(missing))
    if not picked:
        logger.warning("[TABLES] %s 搜索白名单列都不存在，拒绝退回全列搜索", table_name)
        return None
    return picked


def _build_search_clause(conn, table_name, search):
    """构建关键字搜索的**条件表达式**（不含 WHERE，带括号）与参数。

    默认扫全列。`_SEARCH_COLUMNS` 里的表只扫列出的列（站点库只搜
    site_id / site_name）。带括号是必须的：列头筛选会以 AND 叠加，若写成
    `WHERE a LIKE ? OR b LIKE ? AND c = ?`，OR/AND 优先级会让全局搜索
    绕过列筛选。上限 200 列防止极端宽表导致 OR 链过长。
    返回 (condition_sql, params)；无搜索时 ('', [])。
    """
    if not search or not str(search).strip():
        return "", []
    col_info = _column_metadata(conn, table_name)
    if not col_info:
        return "", []

    picked = _columns_for_search(col_info, table_name)
    if picked is None:
        return "(1 = 0)", []
    conditions = [
        f"{_like_lhs(c['name'], c['type'])} LIKE ? {_LIKE_ESCAPE_SQL}"
        for c in picked
    ]
    if not conditions:
        return "", []

    like_val = f"%{_escape_like(str(search).strip().lower())}%"
    return "(" + " OR ".join(conditions) + ")", [like_val] * len(conditions)


def _parse_col_filters(raw):
    """解析前端的 col_filters（JSON 字符串）→ dict。非法 JSON 报 400。"""
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="col_filters 必须是合法 JSON")
    if not isinstance(obj, dict):
        raise HTTPException(status_code=400, detail="col_filters 必须是 {列名: 条件} 对象")
    return obj


def _build_column_filter_clause(conn, table_name, col_filters):
    """列头筛选 → (AND 条件列表, 参数列表)，data / export 共用。

    结构：``{列名: {op, value|values}}``，op 白名单：
      contains  该列包含文本（大小写不敏感，LIKE 通配符已转义）
      equals    该列等于文本（大小写不敏感）
      in        该列等于任一所选候选值（CAST AS TEXT 精确 IN）
      empty     该列为 NULL 或空字符串

    安全性：**列名必须出现在表结构元数据里**（不是靠正则过滤），因此
    带空格 / 中文 / 括号的列名也能筛，同时杜绝拼进 SQL 的注入；所有
    值一律走 `?` 参数化。未知 op 与不存在的列直接忽略，保证旧前端或
    手工拼的请求不会把整页打挂。最多 20 列、in 最多 200 个值。
    """
    if not col_filters:
        return [], []
    valid = {c["name"] for c in _column_metadata(conn, table_name)}
    conditions, params = [], []
    for col, spec in list(col_filters.items())[:20]:
        if col not in valid or not isinstance(spec, dict):
            continue
        op = spec.get("op")
        qi = _qi(col)
        cast = f"CAST({qi} AS TEXT)"
        ci = f"LOWER({cast})"
        if op == "contains":
            v = str(spec.get("value") or "").strip().lower()
            if not v:
                continue
            conditions.append(f"{ci} LIKE ? {_LIKE_ESCAPE_SQL}")
            params.append(f"%{_escape_like(v)}%")
        elif op == "equals":
            v = str(spec.get("value") or "").strip().lower()
            if not v:
                continue
            conditions.append(f"{ci} = ?")
            params.append(v)
        elif op == "in":
            vals = [str(x) for x in (spec.get("values") or [])
                    if x is not None and str(x) != ""][:200]
            if not vals:
                continue
            conditions.append(f"{cast} IN ({', '.join(['?'] * len(vals))})")
            params.extend(vals)
        elif op == "empty":
            conditions.append(f"({qi} IS NULL OR {cast} = '')")
    return conditions, params


def _build_where(conn, table_name, search, col_filters_raw):
    """组装完整 WHERE：搜索框条件（默认全列，白名单表只搜指定列），AND 叠加各列筛选。"""
    parts, params = [], []
    cond, ps = _build_search_clause(conn, table_name, search)
    if cond:
        parts.append(cond)
        params.extend(ps)
    conds, ps = _build_column_filter_clause(conn, table_name, _parse_col_filters(col_filters_raw))
    parts.extend(conds)
    params.extend(ps)
    return (" WHERE " + " AND ".join(parts) if parts else ""), params


# ---------------- 表清单 /api/tables 提速（2026-11-24） ----------------
# 背景：nginx access.log 实测 2026-11-23~24 `GET /api/tables` p50≈13s、最慢 40s，
#       而同页的 `/api/tables/{t}/data` 只要 0.06~1s —— 表格页首屏慢几乎全卡在这一个请求上。
# 根因：旧实现对每张表各跑一次 `COUNT(*)` + 一次 information_schema 子查询（N+1），
#       PG 冷缓存时大表 COUNT 要整表扫描，表越多越慢；同屏多个 iframe 时还会互相排队。
# 现做法（三件事，互相独立，任一可单独回退）：
#   ① PG 下列元数据改成**一条** information_schema 查询批量取，schema 选择规则与
#      `_column_metadata` 完全一致（search_path 里第一个含该表的 schema）。
#   ② PG 下行数先读 pg_class.reltuples（统计估算，毫秒级）：估算 < _EXACT_COUNT_MAX_ROWS
#      或从未 ANALYZE（-1）的表仍跑精确 COUNT(*)；只有大表用估算值，并在响应里标
#      `row_count_estimated: true`，前端显示「≈」—— 估算就说是估算，不冒充精确数
#      （AGENTS.md 三.6「取不到 ≠ 0」的同一精神）。大表的精确条数在选中后由
#      `/{t}/data` 的 total 给出，那个请求本来就快。
#   ③ 整个结果进程内缓存 _TABLES_CACHE_TTL 秒，同一时刻只有一个请求在算（其余等结果），
#      本文件的导入接口写完表后立即失效缓存；其他路由建表最多晚 TTL 秒出现在清单里，
#      或带 `?refresh=1` 强制重算。
# SQLite 模式（DB_MODE=sqlite 熔断回退）逻辑保持旧实现不变，只享受 ③ 的缓存。
# 移除条件：若改成后台定时刷新表清单快照，可删掉 ③；①② 无副作用，建议保留。
_TABLES_CACHE_TTL = 60.0
_EXACT_COUNT_MAX_ROWS = 200_000
_tables_cache = {"ts": 0.0, "data": None, "gen": 0}
_tables_cache_lock = threading.Lock()


def invalidate_tables_cache():
    """表结构/行数有变化时调用（导入、建表、删表后），下一次 /api/tables 重新计算。"""
    _tables_cache["gen"] += 1
    _tables_cache["data"] = None
    _tables_cache["ts"] = 0.0


def _pg_batch_column_metadata(conn, names):
    """PG：一次查询取回所有表的列元数据 → {table: [{name,type,notnull,pk}]}。

    与 `_column_metadata` 同一口径：同名表存在于多个 schema 时，只取
    search_path（current_schemas）里排在最前的那个 schema 的列，避免列混合。
    """
    rows = conn.execute(
        "SELECT c.table_name::text, c.column_name::text, c.data_type::text, c.is_nullable::text, "
        "       array_position(current_schemas(false), c.table_schema::name) AS sp "
        "FROM information_schema.columns c "
        "WHERE c.table_name::text = ANY(?) "
        "  AND c.table_schema::name = ANY(current_schemas(false)) "
        "ORDER BY c.table_name, sp, c.ordinal_position",
        (list(names),),
    ).fetchall()
    best_sp, meta = {}, {}
    for tname, cname, dtype, nullable, sp in rows:
        if tname not in best_sp:
            best_sp[tname] = sp
            meta[tname] = []
        if sp != best_sp[tname]:
            continue  # 排在后面的同名表，忽略
        meta[tname].append({"name": cname, "type": dtype,
                            "notnull": 1 if nullable == "NO" else 0, "pk": 0})
    return meta


def _pg_batch_row_estimates(conn, names):
    """PG：一次查询取回各表 pg_class.reltuples（统计估算）→ {table: float}。

    -1 表示从未 VACUUM/ANALYZE（PG14+），调用方据此回落到精确 COUNT。
    schema 选择规则同上，与 `FROM "表名"` 实际解析到的那张表一致。
    """
    rows = conn.execute(
        "SELECT c.relname::text, c.reltuples::float8, "
        "       array_position(current_schemas(false), n.nspname) AS sp "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') "
        "  AND c.relname::text = ANY(?) "
        "  AND n.nspname = ANY(current_schemas(false)) "
        "ORDER BY c.relname, sp",
        (list(names),),
    ).fetchall()
    est = {}
    for tname, reltuples, _sp in rows:
        est.setdefault(tname, reltuples)   # ORDER BY sp：第一条即解析到的那张
    return est


def _build_tables_payload():
    tables = [t for t in list_tables() if not t.startswith('_')]
    result = []
    with get_raw_connection() as conn:
        is_pg = not isinstance(conn, sqlite3.Connection)
        meta, est = {}, {}
        if is_pg and tables:
            try:
                meta = _pg_batch_column_metadata(conn, tables)
                est = _pg_batch_row_estimates(conn, tables)
            except Exception:
                logger.warning("[TABLES] 批量元数据查询失败，回落逐表查询", exc_info=True)
                try:
                    conn.rollback()
                except Exception:  # noqa: BLE001
                    pass
                meta, est = {}, {}

        for table_name in tables:
            try:
                estimated = False
                guess = est.get(table_name)
                if guess is not None and guess >= _EXACT_COUNT_MAX_ROWS:
                    row_count = int(guess)
                    estimated = True
                else:
                    row_count = conn.execute(f'SELECT COUNT(*) FROM "{table_name}"').fetchone()[0]
                col_info = meta.get(table_name)
                if col_info is None:
                    col_info = _column_metadata(conn, table_name)
                columns = [{"name": c["name"], "type": c["type"], "notnull": c["notnull"], "pk": c["pk"]} for c in col_info]
                result.append({
                    "name": table_name,
                    "row_count": row_count,
                    "row_count_estimated": estimated,
                    "col_count": len(columns),
                    "columns": columns,
                })
            except Exception:
                logger.warning("[SILENT-EXCEPT] get_tables: exception swallowed (%s)", table_name, exc_info=True)
                # PG：一条语句失败会让整个事务进入 aborted 状态，不回滚的话后面所有表都会跟着失败
                try:
                    conn.rollback()
                except Exception:  # noqa: BLE001
                    pass
                continue

        conn.close()
    return {"tables": result, "total": len(result)}


@router.get("")
def get_tables(refresh: bool = Query(False, description="跳过缓存强制重算")):
    """列出所有表和元信息（结果缓存 _TABLES_CACHE_TTL 秒，见上方说明）"""
    data = _tables_cache["data"]
    if not refresh and data is not None and time.monotonic() - _tables_cache["ts"] < _TABLES_CACHE_TTL:
        return data
    with _tables_cache_lock:
        data = _tables_cache["data"]
        if not refresh and data is not None and time.monotonic() - _tables_cache["ts"] < _TABLES_CACHE_TTL:
            return data   # 排队期间别人已经算好了
        gen = _tables_cache["gen"]
        t0 = time.monotonic()
        data = _build_tables_payload()
        if gen == _tables_cache["gen"]:   # 计算期间被导入失效过，就不缓存这份旧结果
            _tables_cache.update(ts=time.monotonic(), data=data)
        logger.info("[TABLES] 表清单重算 %d 张，用时 %.2fs", data["total"], time.monotonic() - t0)
        return data


@router.get("/{table_name}/data")
def get_table_data(
    table_name: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    sort_by: str = Query(None),
    sort_order: str = Query("asc"),
    search: str = Query(None),
    col_filters: str = Query(None),
):
    """分页读取表数据。

    col_filters: 列头筛选的 JSON 字符串，结构见 _build_column_filter_clause。
    """
    with get_raw_connection() as conn:

        # 验证表名存在
        tables = list_tables()
        if table_name not in tables:
            conn.close()
            raise HTTPException(status_code=404, detail=f"表 {table_name} 不存在")

        # 构建查询（全局搜索 AND 列头筛选，分页与导出走同一套条件）
        where_clause, params = _build_where(conn, table_name, search, col_filters)

        order_clause = ""
        if sort_by:
            if not _safe_ident(sort_by):
                conn.close()
                raise HTTPException(status_code=400, detail=f"非法排序列名: {sort_by}")
            direction = "ASC" if sort_order == "asc" else "DESC"
            order_clause = f' ORDER BY "{sort_by}" {direction}'

        offset = (page - 1) * page_size
        count_sql = f'SELECT COUNT(*) FROM "{table_name}"{where_clause}'
        total = conn.execute(count_sql, params).fetchone()[0]

        data_sql = f'SELECT * FROM "{table_name}"{where_clause}{order_clause} LIMIT {page_size} OFFSET {offset}'
        cursor = conn.execute(data_sql, params)
        columns = [desc[0] for desc in cursor.description]
        rows = [dict(zip(columns, row)) for row in cursor.fetchall()]

        conn.close()

        return {
            "data": rows,
            "columns": columns,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": (total + page_size - 1) // page_size,
        }


@router.get("/{table_name}/export")
def export_table_data(
    table_name: str,
    format: str = Query("xlsx"),
    search: str = Query(None),
    columns: str = Query(None),
    limit: int = Query(200000, ge=1, le=500000),
    col_filters: str = Query(None),
    sort_by: str = Query(None),
    sort_order: str = Query("asc"),
):
    """导出整表为文件（xlsx/csv），支持与分页浏览相同的 search + 列筛选 + 排序。

    columns: 逗号分隔列名，仅导出所选列（缺省全部列）。
    col_filters / sort_by: 与 data 端点同款 —— 导出必须与表格当前所见一致。
    服务端生成，大表不压前端内存；limit 默认 20 万行防内存溢出。
    """
    if format not in ("xlsx", "csv"):
        raise HTTPException(status_code=400, detail="format 必须为 xlsx 或 csv")
    with get_raw_connection() as conn:
        tables = list_tables()
        if table_name not in tables:
            conn.close()
            raise HTTPException(status_code=404, detail=f"表 {table_name} 不存在")
        # 选列导出：仅允许表中真实存在的标识符列名，杜绝 SQL 注入
        select_clause = "*"
        if columns:
            wanted = [c.strip() for c in columns.split(",") if c.strip()]
            bad = [c for c in wanted if not _safe_ident(c)]
            if bad:
                conn.close()
                raise HTTPException(status_code=400, detail=f"非法列名: {bad}")
            valid = {c["name"] for c in _column_metadata(conn, table_name)}
            sel = [c for c in wanted if c in valid]
            if not sel:
                conn.close()
                raise HTTPException(status_code=400, detail="所选列在表中均不存在")
            select_clause = ", ".join(_qi(c) for c in sel)
        where_clause, params = _build_where(conn, table_name, search, col_filters)
        # 排序与 /data 端点同口径（列名白名单 + 方向白名单），导出顺序跟随表格所见
        order_clause = ""
        if sort_by:
            if not _safe_ident(sort_by):
                conn.close()
                raise HTTPException(status_code=400, detail=f"非法排序列名: {sort_by}")
            direction = "ASC" if sort_order == "asc" else "DESC"
            order_clause = f' ORDER BY "{sort_by}" {direction}'
        # 向量化整表读取（与 profile 接口同款 read_sql_query，双模兼容）
        df = pd.read_sql_query(
            f'SELECT {select_clause} FROM "{table_name}"{where_clause}{order_clause} LIMIT {limit}',
            conn, params=params)
        conn.close()
    if df.empty:
        raise HTTPException(status_code=400, detail="表为空，无数据可导出")
    buf = io.BytesIO()
    if format == "xlsx":
        df.to_excel(buf, index=False, engine="openpyxl")
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        filename = f"{table_name}.xlsx"
    else:
        # utf-8-sig 带 BOM，Excel 直接打开中文不乱码
        buf.write(df.to_csv(index=False).encode("utf-8-sig"))
        media_type = "text/csv"
        filename = f"{table_name}.csv"
    buf.seek(0)
    logging.getLogger(__name__).info(
        "[EXPORT] %s -> %s (%d 行)", table_name, format, len(df))
    return StreamingResponse(
        buf,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/{table_name}/column-values")
def get_column_values(
    table_name: str,
    column: str = Query(...),
    limit: int = Query(200, ge=1, le=500),
):
    """列头「选择值」筛选的候选值：全表去重，按出现次数降序，最多 limit 个。

    ⚠️ 候选值来自**全表**，不受页内关键字搜索 / 其它列筛选影响（面板里已
       如实注明）；勾选后由 col_filters 的 op=in 做精确匹配。
       空值不进候选（NULL / 空串请用「仅空值」模式），因为 IN 匹配不到 NULL。
    列名同样走「必须存在于表结构元数据」的白名单，杜绝 SQL 注入。
    """
    with get_raw_connection() as conn:
        tables = list_tables()
        if table_name not in tables:
            conn.close()
            raise HTTPException(status_code=404, detail=f"表 {table_name} 不存在")
        valid = {c["name"] for c in _column_metadata(conn, table_name)}
        if column not in valid:
            conn.close()
            raise HTTPException(status_code=400, detail=f"非法列名: {column}")
        qi = _qi(column)
        cast = f"CAST({qi} AS TEXT)"
        sql = (
            f"SELECT {cast} AS v, COUNT(*) AS n FROM {_qi(table_name)} "
            f"WHERE {qi} IS NOT NULL AND {cast} <> '' "
            f"GROUP BY {cast} ORDER BY n DESC, v ASC LIMIT ?"
        )
        rows = conn.execute(sql, (limit,)).fetchall()
        conn.close()
    return {
        "column": column,
        "values": [{"value": str(r[0]), "count": int(r[1])} for r in rows],
        "limit": limit,
    }


# ---------------- 自定义导入：Excel/CSV → 用户命名的新表（写入当前数据库） ----------------
# 导入记账列：与 backend/scripts/init_db.py:113-115 完全同源（同名义列、同取值语义），
# 保证「表浏览器导入」与「系统初始化导入」产出的表结构一致，可互相替换。
IMPORT_META_COLS = ("_source_file", "_source_sheet", "_import_time")


def _attach_import_meta(df, source_file, source_sheet):
    """给待入库的 DataFrame 追加 3 个记账列（就地返回，不修改调用方对象）。

    - _source_file：原始上传文件名（非落盘的 uuid 临时名）
    - _source_sheet：来源工作表名（CSV 为 Sheet1）
    - _import_time：导入时刻 ISO 字符串

    列名以 ``_`` 开头：clean_column_name 会剥掉源表列名的前导下划线，
    因此这两个命名空间不会与用户表头冲突。
    """
    if any(c in df.columns for c in IMPORT_META_COLS):
        # 极端情况：源表头被清洗后恰好撞上记账列名，记账列让位（保留用户数据）
        df = df.drop(columns=[c for c in IMPORT_META_COLS if c in df.columns])
    df = df.copy()
    df["_source_file"] = source_file
    df["_source_sheet"] = source_sheet
    df["_import_time"] = pd.Timestamp.now().isoformat()
    return df


@router.post("/import", dependencies=[Depends(require_protected)])
async def import_excel_to_table(
    file: UploadFile = File(...),
    table_name: str = Form(...),
    overwrite: bool = Form(False),
    sheet: str = Form(""),
):
    """将 Excel/CSV 导入为一张（或多张）用户命名的新表，写入当前数据库。

    - table_name：目标表名，必须是合法标识符；拒绝以 _ 开头（内部表命名空间）与已存在表（除非 overwrite=True）。
    - sheet：可选。留空或 __all__ 表示全部 sheet；指定某个 sheet 名时只导入该 sheet，表名即 table_name。
    - 单 Sheet：直接用 table_name 建表；多 Sheet（未指定 sheet）：table_name_<sheet> 各建一张。
    - 列名自动清洗（clean_column_name），与 /api/upload 同源逻辑。
    """
    if not file.filename or not file.filename.endswith(('.xlsx', '.xls', '.csv')):
        raise HTTPException(status_code=400, detail="仅支持 .xlsx, .xls, .csv 文件")

    name = (table_name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="表名不能为空")
    if name.startswith('_'):
        raise HTTPException(status_code=400, detail="表名不能以 _ 开头（_ 为内部表保留命名空间）")
    if not _safe_ident(name):
        raise HTTPException(
            status_code=400,
            detail=f"非法表名: {name}（只能含字母、数字、下划线，且以字母或下划线开头）",
        )

    # 防御路径穿越：文件名仅保留安全字符，强制落在 UPLOAD_DIR 内
    raw_name = file.filename or "upload.xlsx"
    _base = re.sub(r'[\/\\]', '_', raw_name).split('\x00')[0]
    _base = re.sub(r'[^\w.\-]', '_', _base) or "upload.xlsx"
    safe_name = f"{uuid.uuid4().hex[:8]}_{_base}"
    file_path = (UPLOAD_DIR / safe_name).resolve()
    if not str(file_path).startswith(str(UPLOAD_DIR.resolve()) + os.sep):
        raise HTTPException(status_code=400, detail="非法文件名")
    with open(file_path, "wb") as f:
        content = await file.read()
        f.write(content)

    start_time = time.time()
    raw_sheet = sheet or ""
    want_sheet = raw_sheet.strip()
    if want_sheet.lower() in ("__all__", "all", "*"):
        want_sheet = ""
        raw_sheet = ""
    try:
        if raw_name.lower().endswith('.csv'):
            if want_sheet:
                raise HTTPException(status_code=400, detail="CSV 文件没有工作表，无需指定 sheet")
            xls_sheets = {"Sheet1": pd.read_csv(str(file_path))}
        else:
            xls = pd.ExcelFile(str(file_path), engine='openpyxl')
            all_sheets = list(xls.sheet_names)
            if want_sheet:
                # Excel 的 sheet 名允许首尾空格（如 "Master Site Database  "），
                # 前端传回的值可能被中间环节 strip 掉，故先精确匹配，再按去空格唯一匹配。
                if raw_sheet in all_sheets:
                    picked = [raw_sheet]
                else:
                    cands = [s for s in all_sheets if s.strip() == want_sheet]
                    if len(cands) == 1:
                        picked = cands
                    else:
                        hint = ", ".join(f'"{s}"' for s in all_sheets)
                        if not cands:
                            raise HTTPException(
                                status_code=400,
                                detail=f"工作表不存在: {want_sheet}（可用: {hint}）",
                            )
                        raise HTTPException(
                            status_code=400,
                            detail=f"工作表名不唯一（仅首尾空格不同）: {want_sheet}（可用: {hint}）",
                        )
            else:
                picked = all_sheets
            xls_sheets = {s: pd.read_excel(xls, sheet_name=s) for s in picked}
            xls.close()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"文件解析失败: {str(e)}")
    finally:
        try:
            os.remove(file_path)
        except Exception:
            pass

    sheet_names = list(xls_sheets.keys())

    # 目标表名：单 sheet 用原名；多 sheet 追加 _<clean(sheet)>
    if len(sheet_names) == 1:
        target_names = [name]
    else:
        seen = {}
        target_names = []
        for s in sheet_names:
            cand = f"{name}_{clean_column_name(s)}"
            if cand in seen:
                seen[cand] += 1
                cand = f"{cand}_{seen[cand]}"
            else:
                seen[cand] = 0
            target_names.append(cand)

    # 冲突检测（已存在且未勾选覆盖则 409）
    existing = set(list_tables())
    collide = [t for t in target_names if t in existing]
    if collide and not overwrite:
        raise HTTPException(
            status_code=409,
            detail=f"表已存在: {', '.join(collide)}（勾选「覆盖已存在表」可替换）",
        )

    # 清洗各 sheet（列名标准化 + 去重列名 + 丢弃全空列）
    cleaned = []
    for tname, sheet_name in zip(target_names, sheet_names):
        df = xls_sheets[sheet_name]
        if df.empty:
            if len(xls_sheets) == 1:
                raise HTTPException(status_code=400, detail="文件内容为空，无可导入数据")
            continue
        df.columns = [clean_column_name(c) for c in df.columns]
        seen_c = {}
        new_cols = []
        for c in df.columns:
            if c in seen_c:
                seen_c[c] += 1
                new_cols.append(f"{c}_{seen_c[c]}")
            else:
                seen_c[c] = 0
                new_cols.append(c)
        df.columns = new_cols
        df = df.dropna(axis=1, how='all')
        cleaned.append((tname, sheet_name, df))

    created = []
    with get_raw_connection() as conn:
        for tname, sheet_name, df in cleaned:
            # 记账列：与 backend/scripts/init_db.py 的导入约定保持一致，
            # 任何来源的表都能追溯「哪个文件、哪个 sheet、什么时候导入的」。
            df = _attach_import_meta(df, raw_name, sheet_name)
            write_df(df, tname, if_exists="replace" if overwrite else "append")
            # 索引：与 init_db 初始化导入共用同一份约定（含 site_name / alarm_occur_time
            # 复合索引等），失败会记 warning 而非静默跳过。
            idx_names = ensure_table_indexes(conn, tname, df.columns, logger=logger)
            conn.commit()
            created.append({
                "table_name": tname,
                "sheet_name": sheet_name,
                "row_count": int(len(df)),
                "col_count": int(len(df.columns)),
                "indexes": idx_names,
            })
        conn.close()

    invalidate_tables_cache()   # 新表/新行数要立刻出现在 /api/tables（前端导入后会马上重拉清单）
    logging.getLogger(__name__).info(
        "[IMPORT] 自定义导入: %s -> %d 张表 (%s)", raw_name,
        len(created), ", ".join(c["table_name"] for c in created))
    return {
        "ok": True,
        "filename": raw_name,
        "tables": created,
        "elapsed_seconds": round(time.time() - start_time, 2),
    }


@router.get("/{table_name}/profile")
def get_table_profile(table_name: str):
    """字段画像（空值率、唯一值、分布、异常值）"""
    with get_raw_connection() as conn:
        tables = list_tables()

        if table_name not in tables:
            conn.close()
            raise HTTPException(status_code=404, detail=f"表 {table_name} 不存在")

        # 读取数据进行分析（限制最大行数以保证性能）
        df = pd.read_sql_query(f'SELECT * FROM "{table_name}" LIMIT 10000', conn)
        conn.close()

        if df.empty:
            raise HTTPException(status_code=400, detail="表为空，无法分析")

        profile = DataProfiler.profile_table(df)
        conclusions = DataProfiler.generate_conclusions(profile)

        return {
            "table_name": table_name,
            "profile": profile,
            "conclusions": conclusions,
        }


@router.get("/{table_name}/stats/{column}")
def get_column_stats(table_name: str, column: str):
    """单列详细统计"""
    with get_raw_connection() as conn:
        tables = list_tables()

        if table_name not in tables:
            conn.close()
            raise HTTPException(status_code=404, detail=f"表 {table_name} 不存在")

        if not _safe_ident(column):
            conn.close()
            raise HTTPException(status_code=400, detail=f"非法列名: {column}")

        df = pd.read_sql_query(f'SELECT "{column}" FROM "{table_name}" LIMIT 50000', conn)
        conn.close()

        series = df[column]
        stats = {
            "column": column,
            "total": len(series),
            "non_null": int(series.notna().sum()),
            "null_count": int(series.isna().sum()),
            "unique": int(series.nunique()),
        }

        if pd.api.types.is_numeric_dtype(series):
            stats.update({
                "mean": float(series.mean()) if series.notna().any() else None,
                "median": float(series.median()) if series.notna().any() else None,
                "std": float(series.std()) if series.notna().any() else None,
                "min": float(series.min()) if series.notna().any() else None,
                "max": float(series.max()) if series.notna().any() else None,
                "distribution": DataProfiler._get_distribution(series),
            })
        else:
            value_counts = series.value_counts().head(20)
            stats["value_counts"] = {str(k): int(v) for k, v in value_counts.items()}

        return stats


def _get_distribution(series: pd.Series) -> dict:
    """获取数值分布直方图数据"""
    import numpy as np
    clean = series.dropna()
    if len(clean) == 0:
        return {}
    counts, bins = np.histogram(clean, bins=20)
    return {
        "bins": [round(float(b), 2) for b in bins],
        "counts": [int(c) for c in counts],
    }

# 添加静态方法到DataProfiler
DataProfiler._get_distribution = staticmethod(_get_distribution)
