# -*- coding: utf-8 -*-
"""2G（GSM）/ 3G（WCDMA）工参 Excel 导入（`app.ngi_2g_cells` / `app.ngi_3g_cells`）。

## 为什么单独一个入口

`ngi_param_coverage_sync` 每周从 `projectParamFiles?exportType=1,0` 拉
`ProjectData.zip`，里面只有 LTE / NR 两个工作簿，而且表头是 **3 行**
（中文说明 / 英文说明 / 字段名）。2G / 3G 是从规划平台**单独导出**的工作簿：

| 文件 | sheet | 表头 | 实测行数 |
| --- | --- | --- | --- |
| `ngi_2g_cells.xlsx` | `Project Parameters` | 第 1 行 | 3 608 个 GSM 小区 |
| `ngi_3g_cells.xlsx` | `WCDMA Project Parameters` | 第 1 行 | 4 908 个 WCDMA 小区 |

2G 工作簿里的 `New Sites Not On Air`（206 行规划站）**不导入**：那是未开通清单，
画到网上会被读成在网小区。`Project Parameters` 里的 `active` 统一记 `on air`；
3G 文件自带 `STATUS`，按原值保留（含 3 个 `not on air`、1 094 个空值）。

硬塞进周任务会因 ZIP 里找不到工作簿而整轮失败，所以做成可重复执行的人工导入：
周任务继续只刷新 LTE / NR，2G / 3G 由这里按需覆盖。

## 字段归一

两张表统一成与 LTE 相同的列名（`enodeb_id` / `cell_name` / `azimuth` /
`dl_center_freq` …），前端 `location/LteCellLayer.tsx` 一份画法四种制式共用。
原始整行保留在 `raw_json`（键名即 Excel 列名），没有进列的字段不会丢。

频点换算（`dl_center_freq`，MHz）：

* 2G：**按频段分组**，`P-GSM900 → 900`、`DCS1800 → 1800`。GSM 的 BCCH 有 73 个
  信道（900 频段 17~51、1800 频段 661~711），若按信道分色，图例会变成 73 行且颜色
  循环；现场关心的是「900 还是 1800」。实际 BCCH 仍完整保留在 `dl_earfcn`，
  弹窗显示成 `900 MHz · BCCH 45 · P-GSM900`。
* 3G：`DUARFCN` + `BAND`。U2100 `2112.4 + 0.2×(n-10562)`；
  U900 `925 + 0.2×(n-2937)`。用**下行**信道（`UUARFCN` 是上行，与下行相差 950）。

## 用法

```
python -m backend.services.ngi_data.ngi_legacy_import \
    --2g C:/Users/ZTEEMS/Downloads/ngi_2g_cells.xlsx \
    --3g C:/Users/ZTEEMS/Downloads/ngi_3g_cells.xlsx
```

可重复执行：按 `cell_uid` upsert，本次文件里没有的小区删除（与其他工参一致）。
2G < 2000 / 3G < 2000 行视为残片，直接判失败、不写库（不覆盖上一份好数据）。
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger("ngi_legacy_import")

# 制式 -> 工作簿版式与行数下限
SHEETS: dict[str, dict[str, Any]] = {
    "2G": {
        "sheet": "Project Parameters",
        "required": ("SiteID", "CellID", "CellName", "Latitude", "longitude",
                     "Antenna Azimuth", "BCCH", "Frequency Band"),
        "min_rows": 2000,
    },
    "3G": {
        "sheet": "WCDMA Project Parameters",
        "required": ("NodeBID", "NodeBNAME", "CellID", "CellName",
                     "NodeBLAT", "NodeBLON", "CellLAT", "CellLON",
                     "Azimuth", "DUARFCN", "BAND"),
        "min_rows": 2000,
    },
}


# ---------------------------------------------------------------- 纯函数（可单测）
def _s(v: Any) -> str | None:
    """文本列：去首尾空白，空串归一成 None。"""
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def _f(v: Any) -> float | None:
    """浮点列：容忍千分位空格 / 逗号 / 空串。"""
    s = _s(v)
    if s is None:
        return None
    try:
        return float(s.replace(" ", "").replace(",", ""))
    except ValueError:
        return None


def _i(v: Any) -> int | None:
    f = _f(v)
    return None if f is None else int(round(f))


def gsm_band_mhz(band: str | None) -> float | None:
    """GSM 频段 → 图例分组用的代表频率（MHz）。现场按 900 / 1800 分，不按 73 个 BCCH。"""
    b = (band or "").upper()
    if "DCS" in b:
        return 1800.0
    if "GSM" in b:
        return 900.0
    return None


def umts_dl_mhz(band: str | None, uarfcn: int | None) -> float | None:
    """WCDMA 下行 UARFCN → 下行中心频率（MHz）。未知频段/越界返回 None。"""
    if uarfcn is None:
        return None
    b = (band or "").upper()
    if b == "U2100" and 10562 <= uarfcn <= 10838:
        return 2112.4 + 0.2 * (uarfcn - 10562)
    if b == "U900" and 2937 <= uarfcn <= 3089:
        return 925.0 + 0.2 * (uarfcn - 2937)
    return None


def read_workbook(path: str | Path, rat: str) -> tuple[list[dict], dict]:
    """读一个单制式工作簿（表头第 1 行），返回 (数据行, 统计)。

    只跳过完全空行与缺站点/小区 ID 的行；行数由调用方对照下限判断。
    """
    spec = SHEETS[rat]
    import openpyxl  # 延迟导入：只有导入任务需要

    p = Path(path)
    if not p.is_file():
        raise RuntimeError(f"{rat} 工参文件不存在：{p}")
    wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
    if spec["sheet"] not in wb.sheetnames:
        raise RuntimeError(
            f"{p.name} 没有 sheet {spec['sheet']!r}（实际：{wb.sheetnames}）；"
            "上游可能改了导出模板，拒绝落库"
        )
    ws = wb[spec["sheet"]]
    it = ws.iter_rows(values_only=True)
    try:
        header = next(it)
    except StopIteration:
        wb.close()
        raise RuntimeError(f"{p.name}/{spec['sheet']} 是空表") from None
    header = [_s(h) or f"col{i + 1}" for i, h in enumerate(header)]

    missing = [c for c in spec["required"] if c not in header]
    if missing:
        wb.close()
        raise RuntimeError(
            f"{p.name} 缺少必需列 {missing}；现有列前 20 个：{header[:20]}。"
            "上游可能改了工参模板，拒绝落库"
        )

    rows: list[dict] = []
    blank = no_id = 0
    for raw in it:
        if raw is None or all(v is None or str(v).strip() == "" for v in raw):
            blank += 1
            continue
        row = {col: (raw[i] if i < len(raw) else None) for i, col in enumerate(header)}
        site = _s(row.get("SiteID" if rat == "2G" else "NodeBID"))
        cell = _s(row.get("CellID"))
        if not site or not cell:
            no_id += 1
            continue
        rows.append(row)
    wb.close()

    stats = {
        "file": str(p), "sheet": spec["sheet"], "header_row": 1,
        "rows": len(rows), "skipped_blank": blank, "skipped_no_id": no_id,
    }
    if not rows:
        raise RuntimeError(f"{p.name}/{spec['sheet']} 没有任何数据行")
    return rows, stats


def normalize_rows(rat: str, rows: list[dict]) -> list[dict]:
    """给原始行补上入库需要的派生字段（不改动原始列）。"""
    out: list[dict] = []
    for row in rows:
        r = dict(row)
        r["_rat"] = rat
        r["_sector_source"] = "file"
        if rat == "2G":
            band = _s(r.get("Frequency Band"))
            r["_freq"] = gsm_band_mhz(band)
            site_lat, site_lon = _f(r.get("Latitude")), _f(r.get("longitude"))
            c_lat, c_lon = _f(r.get("DirLatitude")), _f(r.get("Dirlongitude"))
            r["_cell_lat"], r["_cell_lon"] = (
                (c_lat, c_lon) if c_lat is not None and c_lon is not None else (site_lat, site_lon)
            )
            r["_active"] = "on air"
        else:
            band = _s(r.get("BAND"))
            r["_freq"] = umts_dl_mhz(band, _i(r.get("DUARFCN")))
            site_lat, site_lon = _f(r.get("NodeBLAT")), _f(r.get("NodeBLON"))
            c_lat, c_lon = _f(r.get("CellLAT")), _f(r.get("CellLON"))
            r["_cell_lat"], r["_cell_lon"] = (
                (c_lat, c_lon) if c_lat is not None and c_lon is not None else (site_lat, site_lon)
            )
            r["_active"] = _s(r.get("STATUS"))
        out.append(r)
    return out


# ---------------------------------------------------------------- 入库
def import_workbook(rat: str, path: str | Path, snapshot_date: date | None = None) -> dict:
    """读工作簿 → 校验 → 全量刷新一张表；返回摘要。"""
    from backend.services.ngi_data import ngi_store

    spec = SHEETS[rat]
    started = datetime.now(timezone.utc)
    rows, stats = read_workbook(path, rat)
    rows = normalize_rows(rat, rows)

    if len(rows) < spec["min_rows"]:
        raise RuntimeError(
            f"{rat} 工参只有 {len(rows)} 行，低于下限 {spec['min_rows']}；"
            "文件可能是残片，拒绝覆盖已有数据"
        )

    # 主键必须唯一：同一文件里出现重复 cell_uid 说明导出内容异常，不静默丢行
    from backend.services.ngi_data.ngi_param import normalize_uid

    uids = [normalize_uid(rat, r) for r in rows]
    if len(set(uids)) != len(uids):
        seen: dict[str, int] = {}
        dup: list[str] = []
        for uid in uids:
            seen[uid] = seen.get(uid, 0) + 1
            if seen[uid] == 2:
                dup.append(uid)
        raise RuntimeError(f"{rat} 工参有 {len(dup)} 个重复 cell_uid，例如 {dup[:5]}；拒绝落库")

    ngi_store.ensure_schema()
    log_id = ngi_store.open_log(kind=f"param_{rat.lower()}", started_at=started)
    try:
        fetched_at = datetime.now(timezone.utc)
        records = ngi_store.normalize_param_records(
            rat, rows, snapshot_date or fetched_at.date(), fetched_at
        )
        counts = ngi_store.persist_param(rat, records, fetched_at)
        table = counts["table"]
        missing_coord = sum(1 for r in rows if r["_cell_lat"] is None or r["_cell_lon"] is None)
        duration = int((datetime.now(timezone.utc) - started).total_seconds() * 1000)
        message = (f"{rat} 导入 {counts['rows']} 行 → {table}；"
                   f"缺坐标 {missing_coord} 行；快照 {snapshot_date or fetched_at.date()}")
        ngi_store.finish_log(
            log_id, status="success", row_count=counts["rows"], duration_ms=duration,
            message=message, detail={**stats, "table_rows": counts["table_rows"],
                                     "missing_coord": missing_coord,
                                     "freq_rows": sum(1 for r in rows if r["_freq"] is not None)},
        )
        logger.info("[NGI] %s", message)
        return {
            "rat": rat, "table": table, "rows": counts["rows"],
            "table_rows": counts["table_rows"], "missing_coord": missing_coord,
            "freq_rows": sum(1 for r in rows if r["_freq"] is not None),
            "snapshot_date": str(snapshot_date or fetched_at.date()),
            "duration_ms": duration,
        }
    except Exception as e:  # noqa: BLE001
        ngi_store.finish_log(
            log_id, status="failed", row_count=0,
            duration_ms=int((datetime.now(timezone.utc) - started).total_seconds() * 1000),
            message=f"{type(e).__name__}: {e}",
        )
        raise


def run(g2: str | None = None, g3: str | None = None,
        snapshot_date: date | None = None) -> dict:
    """导入 2G / 3G（传哪个导哪个）。任一失败抛错，已完成的部分保留。"""
    result: dict[str, Any] = {"success": True, "imported": {}, "errors": []}
    for rat, path in (("2G", g2), ("3G", g3)):
        if not path:
            continue
        try:
            result["imported"][rat] = import_workbook(rat, path, snapshot_date)
        except Exception as e:  # noqa: BLE001
            logger.exception("[NGI] %s 工参导入失败: %s", rat, e)
            result["success"] = False
            result["errors"].append(f"{rat}: {type(e).__name__}: {e}")
    if not result["imported"] and not result["errors"]:
        raise RuntimeError("没有指定要导入的文件（--2g / --3g 至少给一个）")
    if result["errors"]:
        done = ", ".join(result["imported"]) or "无"
        raise RuntimeError(f"2G/3G 工参导入失败（已完成：{done}）：{'；'.join(result['errors'])}")
    return result


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description="导入 2G / 3G 工参 Excel 到 PostgreSQL")
    ap.add_argument("--2g", dest="g2", help="ngi_2g_cells.xlsx 路径")
    ap.add_argument("--3g", dest="g3", help="ngi_3g_cells.xlsx 路径")
    ap.add_argument("--snapshot-date", type=date.fromisoformat, default=None,
                    help="工参快照日期（YYYY-MM-DD，默认今天）")
    args = ap.parse_args(argv)
    if not args.g2 and not args.g3:
        ap.error("--2g / --3g 至少给一个")
    try:
        out = run(args.g2, args.g3, args.snapshot_date)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"success": False, "error": f"{type(e).__name__}: {e}"},
                         ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
