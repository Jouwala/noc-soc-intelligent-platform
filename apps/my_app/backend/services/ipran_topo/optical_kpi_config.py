# -*- coding: utf-8 -*-
r"""为 IP RAN 层生成「端口光功率」KPI 查询配置（交给 `ipran_kpi_sync` 采集）。

背景
----
拓扑页「按收光功率」着色原本读人工导入的 OSS 报表（`optical_import` →
`ipran_optical_power`），**不会自动更新**。本模块把同一批数据接进既有的 UME
历史性能查询链路：`ipran_kpi_sync` 每小时按配置采集 → 写 PG →
`topo_optical.read_snapshot()` 优先读这张表，报表导入退化为离线兜底。

计数器（取自 OSS 报表附带的 `KPI(Counter)` 页，原文照抄，勿凭名字猜）
-----------------------------------------------------------------------
| 计数器 ID | 含义 |
| --- | --- |
| `C000500241` | Output Optical Power (dBm) —— 发光日均值（上色用） |
| `C000500050` | Input Optical Power(dBm) —— 收光日均值（上色用） |
| `C000500051` / `C000500052` | 收光 Max / Min（当日最差进详情） |
| `C000500032` / `C000500033` | 发光 Max / Min（随行入库备用） |

为什么用 **1 天粒度**
--------------------
- OSS 报表本身就是 `Granularity=1 day`；光功率看的是「今天这条链路收光怎么样」，
  15 分钟抖动会把整张图染红（上色口径见 `topo_optical.py`）。
- 体量：94 网元约 1200 个端口 × 6 个计数器 × 48 小时回看 ≈ 1.4 万行/轮，
  比 15 分钟流量表轻一个量级；若用 15 分钟粒度，同样条件约 350 万行/轮。

用法
----
    # 只打印条目（默认；不连 UME、不写文件）
    python -m backend.services.ipran_topo.optical_kpi_config

    # 向 UME 创建一条探针查询并立即删除，确认 6 个计数器 + 粒度被接受
    python -m backend.services.ipran_topo.optical_kpi_config --check

    # 合并进 ipran_kpi_config.json（先备份），ipran_kpi_sync 下一轮生效
    python -m backend.services.ipran_topo.optical_kpi_config \
        --merge backend/services/ipran_kpi_config.json

约束
----
- **只读 UME**：默认只读本地配置；`--check` 例外（建一条探针查询后立即删除）。
- 网元清单取 `ipran_kpi_config.json` 里 `IPRAN_ALL_PORTS` 的 `uilocations`
  （同一批 94 个 IP RAN 网元），不另拉一次 children —— 避免两处网元集合分叉。
  该条目不存在时才回落到 `port_kpi_config._fetch_nodes()`。
- `--merge` 按 key 替换/追加，不碰其它条目；写文件前先备份 `*.bak_<时间>_optical_kpi`。
- 采集量（2026-12-07 实测口径）：每轮 ~1.4 万行；UME 侧一次历史查询约
  1~3 分钟（94 网元 × 6 指标 × 48h），与 `IPRAN_ALL_PORTS` 同量级。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

from backend.services.ipran_topo import layers
from backend.services.ipran_topo import port_kpi_config as base

KEY = "IPRAN_OPTICAL"
TABLE = "IPRAN_OPTICAL_me_1day"
GR = "86400"
LOOKBACK_HOURS = 48
# 顺序与报表 / 上色口径一致：发光均值、收光均值在前，Max/Min 随行备用
ITEMS = [
    "C000500241",  # Output Optical Power (dBm)
    "C000500050",  # Input Optical Power(dBm)
    "C000500051",  # Max Value of Input Optical Power(dBm)
    "C000500052",  # Min Value of Input Optical Power(dBm)
    "C000500032",  # Max Value of Output Optical Power(dBm)
    "C000500033",  # Min Value of Output Optical Power(dBm)
]

CONFIG_PATH = Path(__file__).resolve().parent.parent / "ipran_kpi_config.json"


def _nodes_from_config(path: Path) -> list | None:
    """复用 `IPRAN_ALL_PORTS` 的 94 个网元；找不到返回 None（调用方回落到 UME）。"""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            cfg = json.load(fh)
    except Exception:  # noqa: BLE001 - 配置坏了就走 UME 兜底
        return None
    for row in cfg.get("query_configs") or []:
        if isinstance(row, dict) and str(row.get("key") or "") == "IPRAN_ALL_PORTS":
            out = []
            for u in row.get("uilocations") or []:
                if isinstance(u, dict) and u.get("id") and u.get("moc"):
                    out.append({"id": str(u["id"]), "moc": str(u["moc"])})
            return out or None
    return None


def build(gr: str = GR, table: str = TABLE) -> dict:
    """生成光功率查询条目（不连 UME、不写文件）。"""
    spec = layers.LAYERS["ipran"]
    nodes = _nodes_from_config(CONFIG_PATH)
    if not nodes:
        nodes, _ = base._fetch_nodes(spec)
    entry = base.build_entry(
        spec, nodes, table,
        key=KEY, name="IP RAN optical power (1 day)", items=ITEMS, gr=gr,
    )
    entry["lookback_hours"] = LOOKBACK_HOURS
    # 标记用途：topo_traffic.kpi_tables() 只认 kind=traffic（缺省即 traffic），
    # 否则流量叠加会把这张 1 天粒度的光功率表也当端口速率表读一遍。
    entry["kind"] = "optical"
    return entry


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成 IP RAN 端口光功率 KPI 查询配置")
    ap.add_argument("--gr", default=GR, help="粒度秒数（默认 86400 = 1 天）")
    ap.add_argument("--table", default=TABLE, help="写入表名")
    ap.add_argument("--out", help="把条目写成 JSON 文件（默认只打印）")
    ap.add_argument("--merge", help="合并进现有 ipran_kpi_config.json（先备份）")
    ap.add_argument("--check", action="store_true",
                    help="向 UME 创建一条探针查询并立即删除，确认条件被接受")
    args = ap.parse_args(argv)

    entry = build(gr=args.gr, table=args.table)
    summary = {
        "key": entry["key"],
        "nodes": len(entry["uilocations"]),
        "mocTypes": len(entry["nfctid"].split(",")),
        "items": entry["items"],
        "gr": entry["gr"],
        "lookback_hours": entry["lookback_hours"],
        "table_name": entry["table_name"],
    }

    if args.merge:
        path = args.merge
        with open(path, "r", encoding="utf-8") as fh:
            current = json.load(fh)
        backup = f"{path}.bak_{datetime.now():%Y%m%d_%H%M%S}_optical_kpi"
        shutil.copyfile(path, backup)
        merged = base.merge_entry(current, entry)
        # newline="\n"：仓库里的 json 是 LF，Windows 文本模式默认会把 \n 翻成 \r\n，
        # 一次合并就会把整份配置文件变成全文件 diff。
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(merged, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        summary["merged_into"] = path
        summary["backup"] = backup
        summary["query_configs"] = len(merged["query_configs"])

    text = json.dumps(entry, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
        summary["out"] = args.out
    else:
        print(text)

    if args.check:
        from backend.services.ipran.ipran_ume_kpi_service import HOST, PORT, UmeSessionClient
        client = UmeSessionClient(HOST, PORT)
        client.login()
        summary["check"] = base._check_against_ume(entry, client)

    print(json.dumps(summary, ensure_ascii=False, indent=2), file=sys.stderr)
    return 0 if summary.get("check", {}).get("accepted", True) else 3


if __name__ == "__main__":
    sys.exit(main())
