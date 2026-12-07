# -*- coding: utf-8 -*-
r"""把 OSS 导出的端口光功率 xlsx 导入 `ipran_optical_power`（**离线兜底表**）。

> 2026-12-07 起光功率主链路是 UME 自动采集：`ipran_kpi_sync` 按
> `ipran_kpi_config.json` 的 `IPRAN_OPTICAL` 条目（1 天粒度、回看 48h）写
> `IPRAN_OPTICAL_me_1day`，`topo_optical.read_snapshot()` **优先读它**。
> 本工具写的 `ipran_optical_power` 只在自动采集表为空/不可用时被读，
> 用途是首轮回填、离线排障、以及给暂未接采集的层（如将来的 DWDM）兜底。

报表来源
--------
OSS「Performance Management-History Query」按模板导出的
`Performance Management-History Query-DWDM weekly Report v.2-*.xlsx`。
文件里是一张 EAV 表（8 列，原样入库）：

| 列 | 说明 |
| --- | --- |
| Begin Time / End Time | 采样区间；本工具按 `Begin Time` 区分快照 |
| Granularity | 粒度，如 `1 day` |
| ME / ME IP | 网元名与 IP（与 UME displayName 同名，叠加层按名字匹配） |
| Measure Object | 端口名，如 `RPN-08GE-H-VIRTUAL[0-0-11-0]-GE:1` |
| Counter | 计数器名，见下 |
| Counter Value | 数值；导出里带前导 `\t`，入库前转 float |

计数器共 6 个：Output / Input Optical Power 的均值，以及两者的 Max/Min。
**叠加层只上色均值**（见 `topo_optical.py` 口径第 3 条），Max/Min 一并入库备用。

为什么单独一张表
----------------
不写进既有 15 分钟 KPI 表：`topo_traffic.read_snapshot` 按**每个网元各自最新
的 Begin Time** 取流量，光功率（单日快照）混进去会把流量整层顶没（见该函数
docstring 里 2026-12-07 的实测）。

用法
----
    # 预览（只解析、不写库）
    python -m backend.services.ipran_topo.optical_import <xlsx> --dry-run

    # 导入（幂等：同一 (Begin Time, ME, Measure Object, Counter) 覆盖写）
    python -m backend.services.ipran_topo.optical_import <xlsx>

    # 先删掉这份文件所涉 Begin Time 的旧行再写（重导同一天时用）
    python -m backend.services.ipran_topo.optical_import <xlsx> --replace

- 默认读第一个工作表（`Sheet0`），可用 `--sheet` 指定。
- 表与列名取自 `topo_optical`（唯一契约），本文件不另抄一份。
- 只写本机配置的库（`MY_APP_DB_MODE`：pg → schema `ipran_ume`；sqlite →
  `data/ipran_ume/ipran_ume_kpi.sqlite3`），不需要额外参数。
- 导入完成后不必重启后端：拓扑接口按 120s 缓存，点「重新取数」或等缓存过期即可看到。
- **注意优先级**：自动采集表（`IPRAN_OPTICAL_me_1day`）有数据时页面只用它；
  导入的这张表要等自动采集表为空/不可用才会被读到，此时页底会常驻提示
  「当前用的是人工导入的光功率报表」。要验证导入是否生效，可用
  `python -m backend.services.ipran_topo.optical_import <xlsx> --dry-run` 之外，
  再查 `meta.optical.source`（`import` = 读的是本表，`ume` = 读的是自动采集）。
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

import openpyxl

from backend.database import get_raw_connection
from backend.dialect_helpers import upsert
from backend.services.ipran_topo import topo_optical as opt
from backend.services.ipran_topo.topo_traffic import DB_PATH

# 报表列 -> 表列；缺失的可选列写空串
_REQUIRED = (opt.COL_BEGIN, opt.COL_ME, opt.COL_PORT, opt.COL_COUNTER, opt.COL_VALUE)
_OPTIONAL = ("End Time", "Granularity", "ME IP")


def _create_table(conn) -> None:
    """建表 + 唯一索引（幂等）。列名带空格/括号，统一双引号。"""
    q = opt._q
    conn.execute(
        f'CREATE TABLE IF NOT EXISTS {q(opt.TABLE)} ('
        f'{q(opt.COL_BEGIN)} TEXT, {q("End Time")} TEXT, {q("Granularity")} TEXT, '
        f'{q(opt.COL_ME)} TEXT, {q("ME IP")} TEXT, {q(opt.COL_PORT)} TEXT, '
        f'{q(opt.COL_COUNTER)} TEXT, {q(opt.COL_VALUE)} REAL, {q("Imported At")} TEXT)'
    )
    conn.execute(
        f'CREATE UNIQUE INDEX IF NOT EXISTS "u_{opt.TABLE}" ON {q(opt.TABLE)} '
        f'({q(opt.COL_BEGIN)}, {q(opt.COL_ME)}, {q(opt.COL_PORT)}, {q(opt.COL_COUNTER)})'
    )
    conn.commit()


def _norm(v) -> str:
    return str(v or "").strip()


def read_rows(path: Path, sheet: str | None = None) -> list[dict]:
    """解析 xlsx → 待入库行（纯解析，不碰数据库）。"""
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb[sheet] if sheet else wb.worksheets[0]
    rows = ws.iter_rows(values_only=True)
    try:
        header = [_norm(c) for c in next(rows)]
    except StopIteration:
        return []
    idx = {h: i for i, h in enumerate(header)}
    missing = [c for c in _REQUIRED if c not in idx]
    if missing:
        raise ValueError(f"报表缺列 {missing}；实际表头={header}")
    imported_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    out: list[dict] = []
    bad_value = 0
    for r in rows:
        if r is None:
            continue
        begin = _norm(r[idx[opt.COL_BEGIN]])
        me = _norm(r[idx[opt.COL_ME]])
        port = _norm(r[idx[opt.COL_PORT]])
        counter = _norm(r[idx[opt.COL_COUNTER]])
        if not (begin and me and port and counter):
            continue
        raw = r[idx[opt.COL_VALUE]]
        try:
            # 导出值是带前导制表符的字符串（`\t-5.6910`），float() 前必须 strip
            value = float(str(raw).strip())
        except (TypeError, ValueError):
            bad_value += 1
            continue
        row = {
            opt.COL_BEGIN: begin,
            opt.COL_ME: me,
            opt.COL_PORT: port,
            opt.COL_COUNTER: counter,
            opt.COL_VALUE: value,
            "Imported At": imported_at,
        }
        for col in _OPTIONAL:
            row[col] = _norm(r[idx[col]]) if col in idx else ""
        out.append(row)
    if bad_value:
        print(f"[optical_import] 跳过 {bad_value} 行：Counter Value 无法转成数字")
    return out


def summarize(rows: list[dict]) -> str:
    """给操作者看的摘要：时间、网元数、端口数、各计数器行数。"""
    if not rows:
        return "没有可导入的行"
    begins = sorted({r[opt.COL_BEGIN] for r in rows})
    mes = {r[opt.COL_ME] for r in rows}
    ports = {(r[opt.COL_ME], r[opt.COL_PORT]) for r in rows}
    by_counter: dict[str, int] = {}
    for r in rows:
        k = r[opt.COL_COUNTER]
        by_counter[k] = by_counter.get(k, 0) + 1
    lines = [
        f"行数 {len(rows)} · 网元 {len(mes)} · (网元,端口) {len(ports)}",
        f"Begin Time {begins[0]} ~ {begins[-1]}（{len(begins)} 个快照）",
    ]
    for k in sorted(by_counter):
        lines.append(f"  {k}: {by_counter[k]}")
    return "\n".join(lines)


def import_rows(rows: list[dict], replace: bool = False) -> int:
    """建表 + （可选）按 Begin Time 清旧行 + 幂等 upsert。返回写入行数。"""
    if not rows:
        return 0
    conn = get_raw_connection(str(DB_PATH), logical_name="ipran_ume", timeout=30)
    try:
        _create_table(conn)
        if replace:
            begins = sorted({r[opt.COL_BEGIN] for r in rows})
            holds = ",".join("?" * len(begins))
            conn.execute(
                f'DELETE FROM {opt._q(opt.TABLE)} WHERE {opt._q(opt.COL_BEGIN)} IN ({holds})',
                begins,
            )
            conn.commit()
        total = 0
        # 分批 upsert：一次 500 行，失败时能定位到批，不把 7000 行塞进一个事务
        for i in range(0, len(rows), 500):
            total += upsert(conn, opt.TABLE, rows[i:i + 500],
                            conflict_cols=[opt.COL_BEGIN, opt.COL_ME, opt.COL_PORT, opt.COL_COUNTER])
        return total
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="把 OSS 光功率 xlsx 导入 ipran_optical_power 表")
    ap.add_argument("xlsx", help="OSS 导出的 xlsx 路径")
    ap.add_argument("--sheet", default=None, help="工作表名（默认第一个）")
    ap.add_argument("--dry-run", action="store_true", help="只解析与打印摘要，不写库")
    ap.add_argument("--replace", action="store_true",
                    help="先删除这份文件涉及 Begin Time 的旧行，再写入")
    args = ap.parse_args(argv)

    path = Path(args.xlsx)
    if not path.is_file():
        print(f"[optical_import] 文件不存在: {path}", file=sys.stderr)
        return 2
    rows = read_rows(path, args.sheet)
    print(f"[optical_import] {path.name}")
    print(summarize(rows))
    if args.dry_run:
        print("[optical_import] --dry-run：未写库")
        return 0
    if not rows:
        print("[optical_import] 没有可导入的行，未写库", file=sys.stderr)
        return 1
    n = import_rows(rows, replace=args.replace)
    print(f"[optical_import] 已写入 {opt.TABLE}: {n} 行"
          f"{'（先按 Begin Time 清了旧行）' if args.replace else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
