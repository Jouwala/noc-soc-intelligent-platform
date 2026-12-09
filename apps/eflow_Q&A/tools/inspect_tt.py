#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
核查一张 TT 工单的派单依据 —— 回答「这张单是不是派错了？」

用法:
    python tools/inspect_tt.py TT202608220047
    python tools/inspect_tt.py TT202608220047 --json
    python tools/inspect_tt.py TT202608220047 --db <app.db路径>

输出:
    1. 工单基本信息（站点 / 时间 / 告警 / 根因 / 派单组）
    2. 告警时刻 → 派单时刻 的时间差（延迟派单会导致站点状态变化）
    3. 结论提示

说明:
    本工具输出在终端、不落盘，因此不做脱敏（运维排查需要看真实处理人）。
    若要粘贴到文档/群里，请自行隐去人员字段。

    数据库：默认连**应用当前的数据层**（`backend.database.get_raw_connection`，
    由 `backend/.env` 的 `MY_APP_DB_MODE` 决定 —— 生产是 PostgreSQL），所以
    CLI 与页面 `?page=eflow_qa` 读到的是同一份工单/告警；只有显式
    `--db <文件>` 或环境变量 `EFLOW_QA_APP_DB` 时才只读那个 SQLite 文件。
    （2026-12-09 修复：此前一律连 `db/app.db`，而告警写在 PG，导致告警块
    常年显示「未找到」。）

    核心分析逻辑在 analyze_tt()，返回结构化 dict —— my_app 的
    /api/eflow-qa/inspect-tt 端点与页面「TT 分析」组件复用同一份实现，
    改这里两边同时生效。
"""

import os
import sys
import sqlite3
import argparse
import logging
from datetime import datetime, timezone

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
_MY_APP = os.path.join(os.path.dirname(os.path.dirname(_TOOLS_DIR)), "my_app")
DEFAULT_DB = os.environ.get("EFLOW_QA_APP_DB") or os.path.join(_MY_APP, "db", "app.db")

_LOG = logging.getLogger("inspect_tt")


def _import_app_db():
    """取应用数据层的 `get_raw_connection`；CLI 场景先把 apps/my_app 放进 sys.path。

    生产是 PG（`MY_APP_DB_MODE=pg`），而本模块从 CLI 跑时 sys.path 只有 tools/，
    直接 `import backend` 会失败 —— 补一次路径。仍失败就由调用方退回 SQLite。
    """
    try:
        from backend.database import get_raw_connection
    except ImportError:
        if _MY_APP not in sys.path:
            sys.path.insert(0, _MY_APP)
        from backend.database import get_raw_connection
    return get_raw_connection


def _is_default_db(db_path) -> bool:
    """是否走「默认库」路径（默认路径才允许换成应用数据层的 PG）。

    显式 `--db <文件>` 或环境变量 `EFLOW_QA_APP_DB` 视为「只看这个 SQLite 文件」，
    不替换 —— 迁移核对、离线排查都依赖这个语义。
    """
    if os.environ.get("EFLOW_QA_APP_DB"):
        return False
    try:
        return (os.path.normcase(os.path.abspath(str(db_path)))
                == os.path.normcase(os.path.abspath(DEFAULT_DB)))
    except Exception:  # noqa: BLE001
        return False


def _open_sqlite(db_path):
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"数据库不存在: {db_path}")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn, "sqlite"


def _open_db(db_path=DEFAULT_DB):
    """打开工单/告警库，返回 `(conn, dialect)`，dialect ∈ {"sqlite", "pg"}。

    2026-12-09 修复「TT 快速分析告警块常年显示未找到」：此前这里无条件
    `sqlite3.connect(db_path)`，而生产的工单与告警写在 PostgreSQL ——
    SQLite 的 `realtime_alarm` 只有 26 行且停在数小时前，`find_alarm_row`
    必然 miss，页面就永远显示「未找到告警」。

    现在默认路径优先复用应用数据层 `backend.database.get_raw_connection()`
    （它自己读 `backend/.env` 决定 sqlite/pg，不引入第二套配置），只有
    「显式指定别的 db 文件」或「backend 不可导入」时才退回 sqlite3。
    """
    if not _is_default_db(db_path):
        return _open_sqlite(db_path)
    try:
        conn = _import_app_db()()
        dialect = "sqlite" if isinstance(conn, sqlite3.Connection) else "pg"
        return conn, dialect
    except Exception:  # noqa: BLE001
        _LOG.debug("应用数据层不可用，退回 SQLite: %s", db_path, exc_info=True)
        return _open_sqlite(db_path)


def _table_names(conn, dialect):
    if dialect == "sqlite":
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    else:
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = ANY (current_schemas(false))").fetchall()
    return [r[0] for r in rows]


def _table_columns(conn, table, dialect):
    if dialect == "sqlite":
        rows = conn.execute(f"PRAGMA table_info('{table}')").fetchall()
        return [r[1] for r in rows]
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name=? AND table_schema = ANY (current_schemas(false)) "
        "ORDER BY ordinal_position", (table,)).fetchall()
    return [r[0] for r in rows]


def _row_dict(cursor):
    """取一行并转成 dict（sqlite3.Row 与 psycopg2 tuple 都支持）；空行返回 None。"""
    row = cursor.fetchone()
    if row is None:
        return None
    if isinstance(row, sqlite3.Row):
        return {k: row[k] for k in row.keys()}
    cols = [d[0] for d in (cursor.description or [])]
    return dict(zip(cols, row))

# 报告要展示的关键字段（按业务阅读顺序）
FIELDS = [
    ("站点", ["site_name", "site_id", "ne_name", "ne_id", "region_level1"]),
    ("时间", ["alarm_occur_time", "created_time", "last_modified_time",
              "alarm_clear_time", "sla_deadline", "fault_duration_time"]),
    ("告警", ["alarm_id", "aid", "alarm_severity", "alarm_type", "alarm_code",
              "alarm_reason_type", "sub_alarm_name", "impacted_service",
              "site_outage"]),
    ("制式掉站", ["col_2g_down_site_count", "col_3g_down_site_count",
                  "col_4g_down_site_count", "col_5g_down_site_count",
                  "down_site_count", "down_site_list"]),
    ("根因", ["root_cause", "sub_root_cause", "root_cause_description",
              "specific_problem"]),
    ("派单", ["last_processer_group", "last_processer", "last_process_time",
              "organization_id", "vendor"]),
    ("状态", ["status", "ticket_severity", "suspended", "sla_status",
              "fault_resolved", "operation_type"]),
]


def parse_dt(s):
    if not s:
        return None
    s = str(s).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f",
                "%Y/%m/%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def fmt_dt(s):
    return str(s) if s else "—"


def clean(v, maxlen=150):
    if v is None:
        return "—"
    s = str(v).replace("\n", " / ").replace("\r", "").strip()
    if not s:
        return "—"
    return s if len(s) <= maxlen else s[:maxlen] + "…"


def ms_to_str(v):
    """eFlow 毫秒时间戳 → UTC 可读串（非时间戳原样返回）。"""
    s = str(v)
    if s.replace(".0", "").isdigit() and len(s.replace(".0", "")) >= 13:
        try:
            return datetime.fromtimestamp(int(float(s)) / 1000,
                                          timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        except (OverflowError, OSError, ValueError):
            return s
    return s


# 告警库记录里要展示的主信息列
ALARM_DISPLAY_COLS = [
    "alarmcode", "codename", "alarm_title", "restypename", "networktype",
    "site_name", "site_id", "site_attribute", "auxiliarycount", "clearstate",
    "alarmraisedtime", "alarmclearedtime", "site_status", "site_vip_level",
    "ran_site_type",
]


def num_tail(v):
    """去掉 eFlow 数值的 '.0' 尾巴（'1764204783913.0' → '1764204783913'）。"""
    s = str(v).strip()
    return s[:-2] if s.endswith(".0") and s[:-2].isdigit() else s


def blank(v):
    """eFlow 用 '--' 占位空值，与真正的空串同等对待。"""
    return v is None or str(v).strip() in ("", "--", "—")


def find_alarm_row(conn, alarm_id):
    """按 alarm_id 查实时告警（48h 滚存）→ 历史告警，返回 (dict|None, 表名)。

    返回 dict 而不是驱动原生行：调用方 `_build_report` 要做 `dict(alarm_row)`，
    SQLite 的 Row 能这么用、psycopg2 的 tuple 不能（2026-12-09 改）。
    """
    if not alarm_id:
        return None, ""
    aid = num_tail(alarm_id)
    if not aid.isdigit():
        return None, ""
    for table in ("realtime_alarm", "history_alarm"):
        try:
            row = _row_dict(conn.execute(
                f"SELECT * FROM {table} WHERE CAST(id AS TEXT)=? LIMIT 1",
                (aid,)))
        except Exception:  # noqa: BLE001  sqlite3.Error / psycopg2.Error
            _LOG.debug("查 %s 失败（忽略）", table, exc_info=True)
            continue
        if row:
            return row, table
    return None, ""


def build_skill_prompt(tt, alarm):
    """拼技能「TT单分析」的入参：告警表为主，eflow_tt 补充。

    vipSite←eflow_tt.vip_site(Yes=1)，alarmCode←alarmcode，
    assetType←site_type，siteSubType←site_attribute(空则 ran_site_type)，
    downSiteCount←auxiliarycount，status←clearstate(0=ACTIVE)。
    """
    def s(v):
        return "" if blank(v) else str(v).strip()

    def num(v):
        x = s(v)
        return x[:-2] if x.endswith(".0") and x[:-2].isdigit() else x

    vip = s(tt.get("vip_site")).lower()
    vip_val = "1" if vip == "yes" else ("0" if vip in ("no", "") else vip)

    if alarm is not None:
        code = num(alarm.get("alarmcode")) or num(tt.get("alarm_code"))
        # site_attribute 常为 eFlow 占位 '--'，ran_site_type 同域（ERA/REGULAR）且有值
        sub_type = s(alarm.get("site_attribute")) or s(alarm.get("ran_site_type"))
        down = num(alarm.get("auxiliarycount")) or s(tt.get("down_site_count"))
        clear = num(alarm.get("clearstate"))
        status = "ACTIVE" if clear == "0" else ("CLEARED" if clear == "1" else clear)
    else:
        code = num(tt.get("alarm_code"))
        sub_type, down, status = "", num(tt.get("down_site_count")), ""

    asset = s(tt.get("site_type"))

    parts = [f"vipSite={vip_val}", f"alarmCode={code}"]
    if asset:
        parts.append(f"assetType={asset}")
    if sub_type:
        parts.append(f"siteSubType={sub_type}")
    if down:
        parts.append(f"downSiteCount={down}")
    if status:
        parts.append(f"status={status}")
    return "请分析以下TT工单：" + " ".join(parts) \
        + "\n请严格按照TT单分析知识库中的规则判断"


def build_alarm_block(alarm_dict, source):
    """告警行（本地库 / eFlow 活查归一化后）→ {found, source, items, meta} 展示块。

    meta（2026-12-09 新增）保留不用于展示、但决定「这条告警该去哪台网管查」的
    标识字段，供 `tt-ume-suggestion` 按告警键前缀分流：

      alarmkey    —— 源网管的告警键，前缀区分域（zte-ume-ran… / zte-r22-iprand…）
      restype     —— 资源类型，`/api/fm-active/v1/suggestions` 的必填入参
      networktype —— 网络类型（RAN / TRM_OTHER …）
      mocname     —— 管理对象类名，人工判断域归属时最直观

    items 仍只放展示列，meta 不影响 CLI 与人读输出。
    """
    if not alarm_dict:
        return {"found": False, "source": "", "items": [], "meta": {}}
    items = []
    for k in ALARM_DISPLAY_COLS:
        if k not in alarm_dict:
            continue
        v = alarm_dict[k]
        if blank(v):
            continue
        if k in ("alarmraisedtime", "alarmclearedtime"):
            v = ms_to_str(v)
        else:
            v = num_tail(v)  # 本地库存 float：5.0 → 5
        items.append({"key": k, "value": clean(v)})
    meta = {}
    for k in ("alarmkey", "restype", "restypename", "networktype", "mocname",
              "site_id", "site_name", "mename", "positionname"):
        v = alarm_dict.get(k)
        if not blank(v):
            meta[k] = clean(num_tail(v))
    return {"found": True, "source": source, "items": items, "meta": meta}


def analyze_tt(tt_no, db_path=DEFAULT_DB):
    """分析一张 TT 工单，返回结构化 dict（CLI 与 my_app API 共用）。

    返回：
      未找到: {"found": False, "tt_no":..., "error":..., "suggestions": [...]}
      找到:   {"found": True, "tt_no":..., "fields":[{section,items:[{key,value}]}],
               "timing":{...}, "root_cause":..., "sub_root_cause":...,
               "assigned_group":..., "site_name":...}
    """
    try:
        conn, dialect = _open_db(db_path)
    except FileNotFoundError as e:
        return {"found": False, "tt_no": tt_no, "error": str(e), "suggestions": []}
    except Exception as e:  # noqa: BLE001
        return {"found": False, "tt_no": tt_no,
                "error": f"打开数据库失败: {e}", "suggestions": []}

    try:
        tabs = _table_names(conn, dialect)
        if "eflow_tt" not in tabs:
            return {"found": False, "tt_no": tt_no, "error": "数据库里没有 eflow_tt 表", "suggestions": []}

        cols = _table_columns(conn, "eflow_tt", dialect)
        key_col = "tt_no" if "tt_no" in cols else None
        if not key_col:
            return {"found": False, "tt_no": tt_no, "error": "eflow_tt 表里找不到 tt_no 列", "suggestions": []}

        d = _row_dict(conn.execute(
            f"SELECT * FROM eflow_tt WHERE {key_col}=?", (tt_no,)))
        if not d:
            like = conn.execute(
                f"SELECT {key_col} FROM eflow_tt WHERE {key_col} LIKE ? LIMIT 5",
                (f"%{tt_no}%",)).fetchall()
            return {"found": False, "tt_no": tt_no,
                    "error": f"未找到工单 {tt_no}",
                    "suggestions": [r[0] for r in like]}

        return _build_report(conn, tt_no, d)
    finally:
        conn.close()


def _build_report(conn, tt_no, d):
    """由工单行字段 dict 构建分析报告（本地库查询与实时 eFlow 回退共用，只读不写库）。

    d：eflow_tt 列名 → 值的字典。
    """
    # 按 alarm_id 查实时告警（48h 滚存）→ 历史告警，拿主信息 + 拼技能入参
    # conn 为 None 表示本地库不可用（analyze_tt_remote 在取不到库时的降级），
    # 此时仍用实时工单行构建报告，只是告警块留空。
    alarm_row, alarm_src = (find_alarm_row(conn, d.get("alarm_id"))
                            if conn is not None else (None, ""))
    alarm_dict = dict(alarm_row) if alarm_row else None
    # 告警行的 AID 列（RAN UME 侧告警 ID）：注入「告警」字段段 + 报告级 aid 字段
    aid_val = num_tail(str((alarm_dict or {}).get("aid") or "").strip())
    if aid_val in ("--", "—", "None"):
        aid_val = ""
    if aid_val:
        d["aid"] = aid_val
    alarm_block = build_alarm_block(alarm_dict, alarm_src)
    skill_prompt = build_skill_prompt(d, alarm_dict)

    # 时间差
    occur = parse_dt(d.get("alarm_occur_time"))
    created = parse_dt(d.get("created_time"))
    lag = None
    lag_txt = "—（时间字段缺失或格式无法解析）"
    if occur and created:
        lag = created - occur
        lag_s = lag.total_seconds()
        lag_txt = f"{int(lag_s // 3600)} 小时 {int((lag_s % 3600) // 60)} 分 " \
                  f"{int(lag_s % 60)} 秒  ({lag_s / 3600:.2f} h)"

    fields = []
    for section, keys in FIELDS:
        items = [(k, d.get(k)) for k in keys if k in d]
        items = [(k, v) for k, v in items
                 if v is not None and str(v).strip() != ""]
        if items:
            fields.append({
                "section": section,
                "items": [{"key": k, "value": clean(v)} for k, v in items],
            })

    return {
        "found": True,
        "tt_no": tt_no,
        "fields": fields,
        "alarm": alarm_block,
        "skill_prompt": skill_prompt,
        "alarm_id": num_tail(str(d.get("alarm_id") or "").strip()),
        "aid": aid_val,
        "tt_prompt_fields": {k: d.get(k) for k in
                             ("vip_site", "site_type", "alarm_code",
                              "down_site_count")},
        "timing": {
            "alarm_occur_time": fmt_dt(d.get("alarm_occur_time")),
            "created_time": fmt_dt(d.get("created_time")),
            "lag_hours": round(lag.total_seconds() / 3600, 2) if lag else None,
            "lag_text": lag_txt,
            "delayed_over_1h": bool(lag and lag.total_seconds() > 3600),
        },
        "root_cause": clean(d.get("root_cause"), 80),
        "sub_root_cause": clean(d.get("sub_root_cause"), 80),
        "assigned_group": clean(d.get("last_processer_group"), 60),
        "site_name": clean(d.get("site_name"), 60),
        # 站点 ID / 网元名：UME 的 positionname 常常只有 ID（如 ENBCUCPFunction=618-07_4792），
        # 是「按站点名查不到」时唯一还能命中的键（2026-12-09 新增）
        "site_id": clean(d.get("site_id"), 40),
        "ne_name": clean(d.get("ne_name"), 80),
    }


def analyze_tt_remote(tt_no, row_dict, db_path=DEFAULT_DB):
    """用实时 eFlow 拉到的工单行字段构建报告（纯内存，不落库）。

    当本地 eflow_tt 未命中时，由上游调用 fetch_tt_live 拿到 row_dict（eflow_tt 列名
    归一化后的 dict），再据此产出与 analyze_tt 同构的报告。
    """
    try:
        conn, _dialect = _open_db(db_path)
    except Exception:  # noqa: BLE001
        # 本地库不可用（文件缺失 / PG 连不上）时仍可用实时行构建报告，
        # 只是告警块留空（_build_report 已按 conn=None 降级）。
        conn = None
    try:
        return _build_report(conn, tt_no, dict(row_dict or {}))
    finally:
        if conn is not None:
            conn.close()


def main():
    ap = argparse.ArgumentParser(description="核查 TT 工单派单依据")
    ap.add_argument("tt_no", help="TT 单号，如 TT202608220047")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--json", action="store_true", help="输出 JSON（analyze_tt 原始结构）")
    args = ap.parse_args()

    if args.json:
        import json
        print(json.dumps(analyze_tt(args.tt_no, args.db),
                         ensure_ascii=False, indent=2))
        return 0

    rep = analyze_tt(args.tt_no, args.db)
    if not rep.get("found"):
        print(f"✗ {rep.get('error')}")
        if rep.get("suggestions"):
            print("  是否想找：")
            for s in rep["suggestions"]:
                print(f"    {s}")
        return 1

    d_rep = rep
    W = 78
    print("=" * W)
    print(f"TT 工单派单依据核查：{args.tt_no}")
    print("=" * W)

    for sec in d_rep["fields"]:
        print(f"\n【{sec['section']}】")
        for it in sec["items"]:
            print(f"  {it['key']:34s} {it['value']}")

    al = d_rep.get("alarm") or {}
    if al.get("found"):
        print(f"\n【告警库记录（{al['source']}，按 alarm_id 匹配）】")
        for it in al["items"]:
            print(f"  {it['key']:34s} {it['value']}")
    else:
        print("\n【告警库记录】realtime_alarm / history_alarm 中未找到该 alarm_id"
              "（可能未被同步或已滚出），技能入参已用 eflow_tt 字段兜底")
    print(f"\n【技能「TT单分析」入参】")
    print(d_rep["skill_prompt"])

    t = d_rep["timing"]
    print(f"\n【时间差（告警 → 派单）】")
    print(f"  {'alarm_occur_time':34s} {t['alarm_occur_time']}")
    print(f"  {'created_time':34s} {t['created_time']}")
    print(f"  {'间隔':34s} {t['lag_text']}")
    if t["delayed_over_1h"]:
        print("  ⚠️ 延迟派单超过 1 小时：派单时刻的站点状态可能已与告警时刻不同，")
        print("     但派单判定以【告警发生时刻】为准，延迟不改变判定结果。")

    print("\n" + "=" * W)
    print("结论要点（人工判断，工具只提供数据）")
    print("=" * W)
    print(f"  1. 根因：{d_rep['root_cause']} / {d_rep['sub_root_cause']}"
          f" —— 派单归属主要看这个")
    print(f"  2. 派往：{d_rep['assigned_group']}")
    print(f"  3. 延迟：{t['lag_text']}")
    print()
    print("  详细规则见：00_操作篇_Operations/02_告警与故障_Alarm/")
    print("              掉站工单派单归属判定规则.md")
    print("=" * W)
    return 0


if __name__ == "__main__":
    sys.exit(main())
