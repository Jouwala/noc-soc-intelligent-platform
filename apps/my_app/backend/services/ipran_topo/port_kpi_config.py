# -*- coding: utf-8 -*-
r"""为某一拓扑层生成「端口级流量」KPI 查询配置（交给 `ipran_kpi_sync` 采集）。

背景
----
拓扑边的 rxUtil / txUtil 由 `topo_traffic.py` 把 KPI 表里的
`(网元名, 端口名)` 贴到边上，所以**只有被 KPI 采集的网元端口才有流量**。
现有 `ipran_kpi_config.json` 里 IP Core 只配了 2 个网元的 SmartGroup（组级
计数器，Measure Object 是 `SmartGroup:9`），不产生端口行 —— 实测 IP Core 层
126 条折叠边只有 6 条能匹配上，其余一律 N/A。这是覆盖范围问题，不是匹配 bug。

已落地的一例（2026-12-07）
--------------------------
`IP RAN` 层用本工具生成并合并了 `IPRAN_ALL_PORTS`（94 网元、表
`IPRAN_ALL_me_15mins`、`lookback_hours: 24`）：实测 ipran 层链路流量覆盖率从
**50/144 条边** 提到 **138/144**（165/171 个端口），采样时刻与其它表同一档。
同批还修了两处「配了但看不到/取错时刻」：`IPRAN_KPI_TASKS` 由配置派生
（否则新条目永远不被调度）、`topo_traffic.read_snapshot` 改按**每个网元各自的
最新时刻**取数（否则会被一个快 8 小时的网元把覆盖率顶塌）。
回看窗口刻意取 24 小时而不是全局的 3 天：94 网元一个采样 3592 行，3 天要拉
~140 万行，首轮没有远端的表会把整个窗口一次性提交（900s 超时风险 + 内存翻 4 倍）。

做法
----
用拓扑层自己的 children 清单（`id` + `moc`）直接拼一条 UME 历史查询：
`filterlayer=me`、`uilocations=该层每个网元`、指标项仍是收发速率
（C019901990 / C019911991）。形状与已验证的 `Metro_ring` 配置一致：条目里的
`id` 就是网元 UUID，`moc` 就是 children 的 `bn.me.<型号>`，Ume 会把该网元
下所有端口（bnctp）作为 Measure Object 返回。配置进了
`ipran_kpi_config.json` 的 `query_configs` 之后，下一次 `ipran_kpi_sync` 就会
把整层端口写进新表；`topo_traffic.kpi_tables()` 的表清单来自同一份配置，
不需要在采集侧或拓扑侧另抄表名。

用法
----
    # 打印条目（默认只打印，不写任何文件）
    python -m backend.services.ipran_topo.port_kpi_config --layer ipcore

    # 写成一个片段文件（TMP 下，别入库）
    python -m backend.services.ipran_topo.port_kpi_config --layer ipcore --out TMP/_ipcore_kpi.json

    # 合并进现有配置（先备份成 *.bak_<时间>_port_kpi，再整体写回）
    python -m backend.services.ipran_topo.port_kpi_config --layer ipcore \
        --merge backend/services/ipran_kpi_config.json

约束
----
- **只读 UME**：只查 children 与网元属性，不创建查询、不写 UME（`--check` 例外，
  它会创建一条探针查询并立即删除，用来确认 UME 是否接受这组条件）。
- 默认不落盘；`--out` / `--merge` 才写文件。`--merge` 会备份，不会静默覆盖。
- 一次约 2 次上游调用；别高频跑（UME 账号有锁号风险，见 05-security-and-credentials.md）。
- **数据量**：采的是整层所有网元的**所有端口**，15 分钟粒度、每次回看 3 天。
  以 Metro 层为参照（8 个网元 → 每采样 ~1150 行），IP Core 70 个网元在稳态下
  约 9 倍；先确认 UME 查询耗时与本机 PG 增长可接受，再长期开启。

⚠ 已知边界（2026-12-05 实测 UME；2026-12-08 有更新）
------------------------------------------------
`ipran_kpi_sync` 用的是 UME 历史性能查询（`BNCTN.PMP` + 收发速率
C019901990/C019911991）。**并不是所有 NE 类型都支持这组指标**：IP Core 层的
ZXR10 交换机（5960/5950/9904S/8902E/5928E/5952G 及其型号后缀）在创建查询时被
UME 以 499 `Granularity is invalid` 拒绝（换 60/300/600/900/1800/3600/86400
粒度都一样），而 `bn.me.ZXR10.15K-M6000-8S-Plus`、`bn.me.ZXCTN.15K-9000-8EA`
可以接受。**所以 `--types` 这条路线只适合 M6000/9000 这类路由器，交换机不要往里加。**

交换机不是「UME 没有性能数据」，而是**指标挂在不同 MOC 上**（2026-12-08 实测）：
历史性能页的 `IPCORE-Switches_KPI` 模板（`Interface` MOC，`motid=ip_interface`，
`filterlayer=all`、`grouplayer=me,ip_interface`）对同型号交换机可以正常出数，
每行给 `Rx/Tx Rate(bits/s)` 与 `Rx/Tx Utilization(%)`。它已作为单独一条
`IPCORE_SWITCHES` 配进 `ipran_kpi_config.json`（回看 2 小时、15 分钟粒度），
由 `topo_traffic` 的 ifName↔端口标签映射贴到边上 —— 不要再用本工具给 ipcore 生成
`BNCTN.PMP` 条目，那条路仍然会被 499。

2026-12-29：M6000-8S-Plus 路由器侧已改用 UME 性能模板 `IPCORE-Routers_KPI_NEW`
（`templateid=1728025183899`，`IPCORE_ROUTERS` 条目），模板自带端口级 Receive/Send
Traffic Rate(Mbps) 与端口利用率计数器，4 台 M6000-8S-Plus 实测有数；同时修了
交换机 `Measure Object` 带 UME 描述后缀、以及 Leaf-03/Leaf-04 链路名 `Leaf-043`
粘连两处匹配问题，ipcore 覆盖从 114/126 提到 **123/126** 条边（只修匹配 119/126，
再加模板 123/126）。它仍走 `BNCTN.PMP`，但不需要本工具另造 `uilocations` 条目。

先用 `--check` 验证再落配置：UME 接受返回 0，被拒会把 499 原因打出来。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import Counter
from datetime import datetime

from backend.services.ipran_topo import layers

# 与其它配置一致的收发速率指标项（Receive / Send Traffic Rate, Mbps）
ITEMS = "C019901990,C019911991"
# 本模块生成条目的表名前缀；--table 可覆盖
DEFAULT_TABLE_SUFFIX = "_me_15mins"


def _fetch_nodes(spec: layers.LayerSpec, timeout: int = 60):
    """取该层 children（网元 id / moc / 名称）；只读。

    复用探层脚本的请求方式，避免再写一份 children 解析。
    """
    from backend.services.ipran.ipran_ume_kpi_service import HOST, PORT, UmeSessionClient
    from backend.services.ipran_topo import probe_layers

    client = UmeSessionClient(HOST, PORT)
    client.login()
    children_qs = (
        f"/api/res/v1/tree/children/{spec.lid}?function=topochart"
        f"&operation=operation.topo.viewlogicview&dataType=tree&expandDepth=1"
        f"&structureFlag=0&LogTracking=true&rm%3AresponseError=true&rm:aboveMe=0"
    )
    children = probe_layers._call(client, "GET", children_qs, timeout=timeout)
    if isinstance(children, dict):
        children = children.get("children") or children.get("data") or []
    if not isinstance(children, list):
        children = []
    nodes = [
        {"id": str(n["id"]), "moc": str(n.get("moc") or "")}
        for n in children
        if isinstance(n, dict) and n.get("id") and n.get("moc")
    ]
    return nodes, client


def build_entry(spec: layers.LayerSpec, nodes: list, table_name: str | None = None,
                *, key: str | None = None, name: str | None = None,
                items: list | None = None, gr: str = "900") -> dict:
    """把一层网元清单拼成 ipran_kpi_sync 可用的 query_configs 条目。

    与 `ipran_ume_kpi_service.build_ipran_kpi_payload()` 对字段的要求对齐：
    必填的是 filterlayer / grouplayer / gr / motid / nfctid / items / 位置项，
    `uilocations` 每个元素只需 id + moc + model（model 固定 wlme = 网元）。

    `key` / `name` / `items` / `gr` 默认是「整层端口流量」口径（2026-12-07 之前
    的行为）；光功率（`optical_kpi_config.py`）复用本函数、传自己的指标与粒度，
    避免两处各写一份条目字段。
    """
    if not nodes:
        raise ValueError(f"层 {spec.key} 没有可用的 children（id+moc）")
    mocs = sorted({n["moc"] for n in nodes})
    table = table_name or f"{spec.key.upper()}_ALL{DEFAULT_TABLE_SUFFIX}"
    return {
        "key": key or f"{spec.key.upper()}_ALL_PORTS",
        "favoriteconditionname": name or f"{spec.name_en} all ports",
        "filterlayer": "me",
        "grouplayer": "me,bnctp",
        "gr": str(gr),
        "displaymode": 1,
        "showtimezoneoffset": False,
        "motid": "BNCTN.PMP",
        "nfctid": ",".join(mocs),
        "items": list(items or ITEMS),
        "itemsposition": "0,0",
        "itemsposition1": "0,0",
        "containvcell": 0,
        "indexfillingtype": "zeroDenominator",
        "uilocations": [{"id": n["id"], "moc": n["moc"], "model": "wlme"} for n in nodes],
        "reslocation": [],
        "invaliditems": [],
        "table_name": table,
    }


def merge_entry(config: dict, entry: dict) -> dict:
    """按 key 替换/追加一条 query_configs；其余条目原样保留。"""
    out = dict(config or {})
    rows = [r for r in (out.get("query_configs") or []) if isinstance(r, dict)]
    rows = [r for r in rows if str(r.get("key") or "") != entry["key"]]
    rows.append(entry)
    out["query_configs"] = rows
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成「整层端口流量」KPI 查询配置（只读 UME）")
    ap.add_argument("--layer", required=True, choices=list(layers.LAYER_KEYS))
    ap.add_argument("--out", help="把条目写成 JSON 文件（默认只打印）")
    ap.add_argument("--merge", help="合并进现有 ipran_kpi_config.json（先备份）")
    ap.add_argument("--types", help="只保留这些 NE 类型（逗号分隔的完整 moc）")
    ap.add_argument("--table", help="写入表名，默认 <LAYER>_ALL_me_15mins")
    ap.add_argument("--check", action="store_true",
                    help="向 UME 创建一条探针查询并立即删除，确认条件被接受")
    ap.add_argument("--timeout", type=int, default=60, help="单次上游请求超时秒数")
    args = ap.parse_args(argv)

    spec = layers.LAYERS[args.layer]
    try:
        nodes, client = _fetch_nodes(spec, args.timeout)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": "取层 children 失败", "detail": str(exc)[:300]},
                         ensure_ascii=False, indent=2))
        return 2

    if args.types:
        allowed = {x.strip() for x in args.types.split(",") if x.strip()}
        nodes = [n for n in nodes if n["moc"] in allowed]
        if not nodes:
            print(json.dumps({"error": "按 --types 过滤后没有网元", "types": sorted(allowed)},
                             ensure_ascii=False, indent=2))
            return 2

    entry = build_entry(spec, nodes, args.table)
    summary = {
        "layer": spec.key,
        "nodes": len(nodes),
        "mocDist": dict(Counter(n["moc"] for n in nodes)),
        "table_name": entry["table_name"],
        "uilocations": len(entry["uilocations"]),
    }

    if args.merge:
        path = args.merge
        with open(path, "r", encoding="utf-8") as fh:
            current = json.load(fh)
        backup = f"{path}.bak_{datetime.now():%Y%m%d_%H%M%S}_port_kpi"
        shutil.copyfile(path, backup)
        merged = merge_entry(current, entry)
        # newline="\n"：仓库里的 json 是 LF，Windows 文本模式默认会把 \n 翻成 \r\n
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
        summary["check"] = _check_against_ume(entry, client)

    print(json.dumps(summary, ensure_ascii=False, indent=2), file=sys.stderr)
    return 0 if summary.get("check", {}).get("accepted", True) else 3


def _check_against_ume(entry: dict, client) -> dict:
    """创建一条探针查询确认条件被接受，随即删除（不等计算、不写库）。"""
    from backend.services.ipran.ipran_ume_kpi_service import (
        HISTORY_POLL_PATH, build_ipran_kpi_payload, create_history_query,
    )
    from backend.security_tls import tls_verify
    from backend.services.task.task_config_files import normalize_query_configs

    cfg = dict(entry)
    cfg["favoriteconditionname"] = f"{entry['favoriteconditionname']} (probe)"
    # 配置文件里 items / itemsposition 是逗号串，服务导入时会归一回列表；
    # 探针走同一个归一入口，否则 UME 会因为类型不对报 "Json conversion failed"。
    cfg = normalize_query_configs([cfg])[entry["key"]]
    try:
        qid = create_history_query(client, build_ipran_kpi_payload(cfg))
    except Exception as exc:  # noqa: BLE001
        return {"accepted": False, "error": str(exc)[:300]}
    try:
        client.session.delete(
            f"{client.base_url}{HISTORY_POLL_PATH}?queryid={qid}",
            headers=client.session.headers, timeout=20, verify=tls_verify("ume"))
    except Exception:  # noqa: BLE001 - 删不掉不改变「被接受」的结论
        pass
    return {"accepted": True, "queryid": qid}


if __name__ == "__main__":
    sys.exit(main())
