# -*- coding: utf-8 -*-
r"""DWDM 链路光衰的「设计值」校验：用设计值判断实测 Loss dB 是否正常。

为什么要单独一份设计值
----------------------
拓扑页的 `lossDb` 是 UME 当前性能的实测衰耗（发光 − 对端收光），它只回答
「现在衰耗是多少」，不回答「这个值算不算正常」。判断需要一条**独立的基准**：
每段跨站光纤在设计阶段的预期衰耗（Design Value）。本模块把 OSS 报表
《Optical Attenuation Report_*.xlsx》的 `Design Value` 列固化成一份随仓库
分发的 JSON（`dwdm_design_values.json`），读端按链路名匹配实测值。

口径（改之前先读）
------------------
1. **判定规则：实测衰耗 ≤ 设计值 = 正常，> 设计值 = 超设计（异常）。**
   设计值是这段光纤（含接头/跳线/余量）的计划衰耗，实测超过它说明链路衰耗
   超出设计预算，需要查熔接点/接头/光纤老化 —— 与报表 Remark 列的
   `FOC repair recommended to reduce attenuation` 同一取向。反向推断行
   （`inferred: true`）也参与判定，但界面必须标出来。
   `toleranceDb` 预留在配置里（当前 0.0 dB）；要放宽时改配置，不改代码。
2. **链路身份 = UME 链路名**（`A设备-板卡-端口_B设备-板卡-端口`）。报表的
   `Link Name` 与 UME 拓扑的 `edges[].ports[]` 逐字相同，所以按名字匹配，
   不做站点对的模糊匹配 —— 同一对站点之间有并行链路（ODC↔Orange 有 40 dB
   和 32 dB 两条），按站点对合并会把两条的基准混成一个。
3. **一条链路两个方向共用设计值**。报表每个 Link Name 有两行（两个方向的
   源/宿板卡不同），两行的 Design Value 必须一致；生成配置时不一致直接报错，
   不在读端猜。
4. **没有实测值 = `noData`，不是 0 dB**。判定不了就说判定不了；摘要里的
   `abnormal = high + noData`，卡面必须把「超设计」和「无数据」分开写。
5. **匹配优先走板卡对，其次才退到站点对**。实测明细行带的是
   `(本端网元, 本端端口)` / `(对端网元, 对端端口)`，拼成板卡串
   `Kakata-EONA2520[0-2-28]` 后与报表的 Source/Sink Board 精确匹配（大小写
   不敏感）；两行都匹配不上时，只有**站点对唯一**的链路才允许退到「同一对
   站点之间的实测值」——有并行链路时退过去就是猜。

数据从哪来
----------
`python -m backend.services.ipran_topo.dwdm_design <xlsx>` 重新生成 JSON：

    # 预览（只解析、不写盘）
    python -m backend.services.ipran_topo.dwdm_design report.xlsx --dry-run

    # 生成到默认位置（随仓库分发）
    python -m backend.services.ipran_topo.dwdm_design report.xlsx

报表列：`Link Name` / `Source Board` / `Sink Board` / `Design Value`
（可选的 `Optical Attenuation (dB)` / `Remark` 原样存进方向明细，供下钻对照；
`--` 表示当时测不到，入库为 null）。重复链接名（同一 Link Name 两行）会合并成
一条链路；同一链路两个方向设计值不一致时**报错退出**，不静默取其一。

读端契约
--------
`assess()` 是纯函数：输入拓扑 `edges`（含 `opticalPorts`）与设计配置，返回
摘要 `{total, normal, high, noData, abnormal, toleranceDb, links:[...]}`。
`topo_optical.annotate_edges()` 把它挂到 `meta.optical.design`；
`/api/ipran-topo/dwdm-attenuation` 与门户的「关键服务监控 · DWDM」卡共用同一
份结果（`attenuation()` 带 15 分钟缓存，避免门户轮询反复拉 UME 拓扑）。
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import openpyxl

logger = logging.getLogger("ipran_topo")

# 配置文件与模块同目录：随仓库分发，部署时不需要额外路径参数。
CONFIG_PATH = Path(__file__).with_name("dwdm_design_values.json")
DEFAULT_TOLERANCE_DB = 0.0
# 门户每 5 分钟轮询一次，而光功率/拓扑本身是 15 分钟节拍：缓存 15 分钟足够，
# 且把「门户轮询 → 反复拉 UME 拓扑」压到每小时最多 4 次。
SUMMARY_TTL_SEC = 900

# 端口名开头的板卡：`EONA2520[0-2-28]-OTS_TTP_So:1(OUT)` → `EONA2520[0-2-28]`
_BOARD_PORT_RE = re.compile(r"^(?P<board>[^\-\[\]]+\[\d+-\d+-\d+\])-")
# 板卡串 `<站点>-<板卡>`：站点名不含连字符（实测 10 个 DWDM 站点都满足）
_SITE_BOARD_RE = re.compile(r"^(?P<site>[^\-]+)-(?P<board>[^\-\[\]]+\[\d+-\d+-\d+\])$")


def board_of(me, port) -> str | None:
    """`(Kakata, EONA2520[0-2-28]-OTS_TTP_So:1(OUT))` → `Kakata-EONA2520[0-2-28]`。"""
    m = _BOARD_PORT_RE.match(str(port or "").strip())
    site = str(me or "").strip()
    if not m or not site:
        return None
    return f"{site}-{m.group('board')}"


def site_of(board) -> str | None:
    """`Kakata-EONA2520[0-2-28]` → `Kakata`；不符合板卡串格式时返回 None。"""
    m = _SITE_BOARD_RE.match(str(board or "").strip())
    return m.group("site") if m else None


def _norm(name) -> str:
    return re.sub(r"\s+", " ", str(name or "").strip())


def _num(v) -> float | None:
    """报表单元格 → float；`--` / 空 / 非数字都当「没有值」（不是 0）。"""
    text = str(v).strip() if v is not None else ""
    if not text or text in ("--", "-", "N/A", "NA"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


# --------------------------------------------------------------------------- 配置
def _validate(cfg: dict) -> None:
    links = cfg.get("links")
    if not isinstance(links, list) or not links:
        raise ValueError("设计值配置缺少 links 数组")
    seen: set = set()
    for link in links:
        name = _norm(link.get("link"))
        if not name:
            raise ValueError("设计值配置存在空链路名")
        key = name.lower()
        if key in seen:
            raise ValueError(f"设计值配置链路名重复: {name}")
        seen.add(key)
        if _num(link.get("designDb")) is None:
            raise ValueError(f"链路 {name} 缺 designDb")
        dirs = link.get("directions") or []
        if not dirs:
            raise ValueError(f"链路 {name} 缺 directions")


_cfg_cache: dict = {"mtime": None, "config": None}


def load_config(path=CONFIG_PATH) -> dict:
    """读设计值配置（按文件 mtime 缓存；文件被替换后自动重载）。

    配置缺失/格式不对时抛异常，由调用方转成可展示的警告 —— 不能让一份坏配置
    把拓扑取数带崩，也不能静默当成「没有设计值」。
    """
    p = Path(path)
    try:
        mtime = p.stat().st_mtime
    except OSError as exc:
        raise FileNotFoundError(f"设计值配置不存在: {p}") from exc
    if _cfg_cache["config"] is not None and _cfg_cache["mtime"] == mtime:
        return _cfg_cache["config"]
    cfg = json.loads(p.read_text(encoding="utf-8"))
    _validate(cfg)
    cfg.setdefault("toleranceDb", DEFAULT_TOLERANCE_DB)
    _cfg_cache.update({"mtime": mtime, "config": cfg})
    return cfg


def build_config(rows: list[dict], *, source: str, report_date: str | None = None,
                 tolerance_db: float = DEFAULT_TOLERANCE_DB) -> dict:
    """把报表行（已解析成 dict）折叠成配置。纯函数，便于单测。

    `rows` 每项：`{link, src, dst, design, measured, remark}`。同一 `link`
    的两行（两个方向）合并；设计值不一致时报错 —— 读端只有一个基准，
    让两份设计值同时存在等于把选择权丢给页面。
    """
    links: dict = {}
    order: list = []
    for row in rows:
        link = _norm(row.get("link"))
        src = _norm(row.get("src"))
        dst = _norm(row.get("dst"))
        design = _num(row.get("design"))
        if not link or not src or not dst:
            raise ValueError(f"报表行缺 Link Name / Source Board / Sink Board: {row}")
        if design is None:
            raise ValueError(f"链路 {link} 的 Design Value 不是数字: {row.get('design')!r}")
        item = links.get(link.lower())
        if item is None:
            item = {"link": link, "designDb": design, "directions": []}
            links[link.lower()] = item
            order.append(link.lower())
        elif abs(item["designDb"] - design) > 0.01:
            raise ValueError(
                f"链路 {link} 两个方向的设计值不一致: {item['designDb']} / {design}")
        item["directions"].append({
            "src": src, "dst": dst,
            "reportDb": _num(row.get("measured")),
            "remark": _norm(row.get("remark")) or None,
        })

    out = []
    for key in order:
        item = links[key]
        dirs = item["directions"]
        sites = []
        for d in dirs:
            a, b = site_of(d["src"]), site_of(d["dst"])
            if not a or not b:
                raise ValueError(f"链路 {item['link']} 的板卡串解析不出站点: {d['src']} / {d['dst']}")
            sites.append({a.lower(), b.lower()})
        if len({frozenset(s) for s in sites}) != 1:
            raise ValueError(f"链路 {item['link']} 两个方向的站点对不一致: {sites}")
        first = dirs[0]
        out.append({
            "link": item["link"],
            "a": site_of(first["src"]), "b": site_of(first["dst"]),
            "designDb": item["designDb"],
            "directions": dirs,
        })

    return {
        "version": 1,
        "source": source,
        "reportDate": report_date,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "toleranceDb": tolerance_db,
        "links": out,
    }


def read_workbook(path, sheet: str | None = None) -> list[dict]:
    """解析 OSS《Optical Attenuation Report》xlsx → build_config 的输入行。"""
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb[sheet] if sheet else wb.worksheets[0]
    it = ws.iter_rows(values_only=True)
    try:
        header = [_norm(c) for c in next(it)]
    except StopIteration:
        return []
    idx = {h: i for i, h in enumerate(header)}
    need = ("Link Name", "Source Board", "Sink Board", "Design Value")
    missing = [h for h in need if h not in idx]
    if missing:
        raise ValueError(f"报表缺列 {missing}；实际表头={header}")
    rows: list[dict] = []
    for r in it:
        if r is None:
            continue
        link = _norm(r[idx["Link Name"]])
        src = _norm(r[idx["Source Board"]])
        dst = _norm(r[idx["Sink Board"]])
        if not (link and src and dst):
            continue
        rows.append({
            "link": link, "src": src, "dst": dst,
            "design": r[idx["Design Value"]],
            "measured": r[idx["Optical Attenuation (dB)"]] if "Optical Attenuation (dB)" in idx else None,
            "remark": r[idx["Remark"]] if "Remark" in idx else None,
        })
    return rows


# --------------------------------------------------------------------------- 判定
def _status(delta: float | None, tolerance: float) -> str:
    if delta is None:
        return "noData"
    return "high" if delta > tolerance + 1e-9 else "normal"


def _measure_rows(edges: list) -> list[dict]:
    """把所有端侧明细行摊平成「源板卡 → 宿板卡 + 实测衰耗」。"""
    out: list[dict] = []
    for edge in edges or []:
        for p in edge.get("opticalPorts") or []:
            src = board_of(p.get("me"), p.get("port"))
            dst = board_of(p.get("peerMe"), p.get("peerPort"))
            if not src or not dst:
                continue
            out.append({
                "src": src, "dst": dst,
                "siteA": site_of(src), "siteB": site_of(dst),
                "loss": p.get("lossDb"),
                "inferred": bool(p.get("inferred")),
            })
    return out


def _pick(rows: list[dict]) -> list[dict]:
    """同一方向只留一行（优先有实测值的那行，保住 lossDb 不为 None）。"""
    best: dict = {}
    for r in rows:
        key = (r["src"].lower(), r["dst"].lower())
        cur = best.get(key)
        if cur is None or (cur["loss"] is None and r["loss"] is not None):
            best[key] = r
    return list(best.values())


def assess(edges: list, config: dict) -> dict:
    """按设计值判定每条链路（纯函数，不读库、不写库）。

    - `links` 以配置为准（14 条）；实测值从 `edges[].opticalPorts` 里取。
    - 精确匹配：方向板卡对与配置一致（大小写不敏感）。
    - 站点对兜底：仅当该站点对只有这一条配置链路，且精确匹配一个实测值都没有。
    - 状态：`high`（超设计）/ `normal` / `noData`（没有实测，不是 0 dB）。
    """
    tolerance = float(config.get("toleranceDb") or DEFAULT_TOLERANCE_DB)
    links = config.get("links") or []
    rows = _measure_rows(edges)
    by_pair: dict = {}
    for r in rows:
        by_pair.setdefault((r["src"].lower(), r["dst"].lower()), []).append(r)
    site_count: dict = {}
    for link in links:
        key = tuple(sorted((str(link.get("a") or "").lower(), str(link.get("b") or "").lower())))
        site_count[key] = site_count.get(key, 0) + 1

    out: list[dict] = []
    for link in links:
        design = float(link["designDb"])
        pairs = [(str(d.get("src") or "").lower(), str(d.get("dst") or "").lower())
                 for d in (link.get("directions") or [])]
        exact = _pick([r for pair in pairs for r in by_pair.get(pair, [])])
        exact_keys = {(r["src"].lower(), r["dst"].lower()) for r in exact}
        site_key = tuple(sorted((str(link.get("a") or "").lower(),
                                 str(link.get("b") or "").lower())))
        if site_count.get(site_key, 0) > 1:
            # 并行链路：站点对不能区分是哪一条，只认板卡精确匹配（配不上就不下结论）。
            chosen = exact
        else:
            # 站点对唯一：把同一对站点之间的实测值都收进来（拓扑的反向方向是推断
            # 配对，板卡可能与报表不完全一致，但仍是同一段光纤的衰耗）。
            sites = {site_key[0], site_key[1]}
            span_rows = [r for r in rows
                         if r["siteA"] and r["siteB"] and
                         {r["siteA"].lower(), r["siteB"].lower()} == sites]
            chosen = _pick(exact + span_rows)
        dirs: list[dict] = []
        for r in chosen:
            loss = r["loss"]
            if loss is None:
                continue
            delta = round(loss - design, 2)
            dirs.append({
                "src": r["src"], "dst": r["dst"],
                "lossDb": loss, "deltaDb": delta,
                "status": _status(delta, tolerance),
                "inferred": r["inferred"],
                "match": "exact" if (r["src"].lower(), r["dst"].lower()) in exact_keys else "span",
            })
        if not dirs:
            status, worst, worst_delta = "noData", None, None
        else:
            worst_dir = max(dirs, key=lambda d: d["lossDb"])
            worst, worst_delta = worst_dir["lossDb"], worst_dir["deltaDb"]
            status = "high" if any(d["status"] == "high" for d in dirs) else "normal"
        out.append({
            "link": link["link"], "a": link.get("a"), "b": link.get("b"),
            "designDb": design, "lossDb": worst, "deltaDb": worst_delta,
            "status": status, "directions": dirs,
        })

    order = {"high": 0, "noData": 1, "normal": 2}
    out.sort(key=lambda x: (order.get(x["status"], 9),
                            -(x["deltaDb"] if x["deltaDb"] is not None else -999),
                            str(x["link"]).lower()))
    high = sum(1 for x in out if x["status"] == "high")
    no_data = sum(1 for x in out if x["status"] == "noData")
    normal = sum(1 for x in out if x["status"] == "normal")
    return {
        "total": len(out), "normal": normal, "high": high, "noData": no_data,
        "abnormal": high + no_data,
        "toleranceDb": tolerance,
        "source": config.get("source"), "reportDate": config.get("reportDate"),
        "links": out,
    }


def empty_summary(error: str, config: dict | None = None) -> dict:
    """没有可用设计值时的摘要：**不给 0 条链路**，把原因带出去。"""
    return {
        "total": 0, "normal": 0, "high": 0, "noData": 0, "abnormal": 0,
        "toleranceDb": float((config or {}).get("toleranceDb") or DEFAULT_TOLERANCE_DB),
        "source": (config or {}).get("source"),
        "reportDate": (config or {}).get("reportDate"),
        "links": [], "error": error,
    }


def attach_design_to_rows(edges: list, summary: dict) -> int:
    """把设计值贴到每条 `opticalPorts` 明细行（`designDb`），供 Link details 逐行展示。

    - 按 **UME 链路名**匹配：`row["linkName"]` 由 `topo_optical.annotate` 写入，
      推断的反向行沿用触发它的原链路名；折叠边里并行链路互不串值。
    - 设计值取自 `assess()` 摘要里的 `links[].designDb`（与右栏/门户卡同一份）；
      一条链路两个方向共用同一个设计值。
    - 设计值配置里没有的链路（站内 self-loop 等）不写 `designDb`，界面按缺值
      显示 N/A —— 不拿 0 或任何猜测值冒充。返回贴上设计值的行数。
    """
    by_link = {}
    for item in (summary or {}).get("links") or []:
        design = item.get("designDb")
        if design is not None:
            by_link[_norm(item.get("link")).lower()] = design
    if not by_link:
        return 0
    attached = 0
    for edge in edges or []:
        for row in edge.get("opticalPorts") or []:
            name = _norm(row.get("linkName")).lower()
            if name in by_link:
                row["designDb"] = by_link[name]
                attached += 1
    return attached


# --------------------------------------------------------------------------- 门户摘要
_summary_cache: dict = {"ts": 0.0, "data": None}


def _latest_sampled_at() -> str | None:
    """光功率快照里最新的采样时刻（只读库，~0.1s）。用于判断摘要缓存是否已经过期。"""
    try:
        from backend.services.ipran_topo import topo_optical
        return (topo_optical.read_snapshot("dwdm") or {}).get("sampledAt")
    except Exception:  # noqa: BLE001 - 读不到就退回纯 TTL 判定
        return None


def attenuation(force: bool = False) -> dict:
    """DWDM 光衰摘要（拓扑下钻与门户 DWDM 卡共用同一份）。

    走 `build_graph('dwdm', with_optical=True)`（120s 图缓存）；本函数再包一层
    15 分钟缓存 —— 门户 5 分钟轮询不会反复拉 UME 拓扑，而光功率本身就是
    15 分钟节拍，两份数据不会因此错位。

    **缓存以「快照时刻」为准，不只按 TTL**：cache 命中的前提是摘要里的
    `sampledAt` 仍等于库里最新的快照时刻。dwdm_optical_sync 刚写入新快照时
    （卡片轮询可能正好落在 120s 图缓存内），这里会强制重建一次，否则卡片要
    再等一整个 15 分钟缓存周期才追上页面。实测最多 4 次 UME 拓扑取数/小时。
    """
    now = time.time()
    cached = _summary_cache["data"]
    latest = _latest_sampled_at()
    fresh = cached is not None and now - _summary_cache["ts"] < SUMMARY_TTL_SEC
    if not force and fresh and (latest is None or cached.get("sampledAt") == latest):
        return cached
    from backend.services.ipran_topo import ipran_topo_service as svc

    # 快照已经前进一格 → 不能命中 120s 的图缓存（那还是上一份光功率）。
    stale_snapshot = fresh and latest is not None and cached.get("sampledAt") != latest
    graph = svc.build_graph("dwdm", force=bool(force or stale_snapshot), with_optical=True)
    meta = graph.get("meta") or {}
    optical = meta.get("optical") or {}
    design = optical.get("design")
    if not design:
        design = empty_summary("拓扑响应里没有设计值校验结果（光功率未取到或配置缺失）")
    data = dict(design)
    data.update({
        "sampledAt": optical.get("sampledAt"),
        "topologyLinks": meta.get("foldedLinks"),
        "ne": meta.get("ne"),
    })
    _summary_cache.update({"ts": now, "data": data})
    return data


def cache_clear() -> None:
    """测试/重载用：清掉摘要缓存（不动磁盘上的配置）。"""
    _summary_cache.update({"ts": 0.0, "data": None})


# --------------------------------------------------------------------------- CLI
def _report_date_from_name(path: Path) -> str | None:
    m = re.search(r"(20\d{2})(\d{2})(\d{2})", path.name)
    if not m:
        return None
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    ap = argparse.ArgumentParser(
        description="把 OSS《Optical Attenuation Report》xlsx 的 Design Value 固化成 dwdm_design_values.json")
    ap.add_argument("xlsx", help="报表路径")
    ap.add_argument("--sheet", default=None, help="工作表名（默认第一张）")
    ap.add_argument("--out", default=str(CONFIG_PATH), help="输出 JSON 路径")
    ap.add_argument("--report-date", default=None, help="报表日期 YYYY-MM-DD（默认从文件名取）")
    ap.add_argument("--tolerance-db", type=float, default=DEFAULT_TOLERANCE_DB,
                    help="判定容差 dB（默认 0：实测 > 设计值即超设计）")
    ap.add_argument("--dry-run", action="store_true", help="只解析、不写盘")
    args = ap.parse_args(argv)

    path = Path(args.xlsx)
    if not path.exists():
        print(f"[dwdm_design] 文件不存在: {path}", file=sys.stderr)
        return 2
    rows = read_workbook(path, args.sheet)
    cfg = build_config(
        rows, source=path.name,
        report_date=args.report_date or _report_date_from_name(path),
        tolerance_db=args.tolerance_db,
    )
    designs = [l["designDb"] for l in cfg["links"]]
    print(f"[dwdm_design] {path.name}: {len(rows)} 行 → {len(cfg['links'])} 条链路，"
          f"设计值 {min(designs)} ~ {max(designs)} dB，报表日期 {cfg.get('reportDate')}")
    if args.dry_run:
        print("[dwdm_design] --dry-run：未写盘")
        return 0
    out = Path(args.out)
    out.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[dwdm_design] 已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
