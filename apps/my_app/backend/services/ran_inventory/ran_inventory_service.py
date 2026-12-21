# -*- coding: utf-8 -*-
"""RAN 资产台账：聚合、缓存与对外入口。

## 口径（页面「数据口径说明」逐条对应）

1. **状态不再由后端写死**：网元表 `connectionState = 1` 记 `online`，其余记
   `disconnect`（实测只有 0/1）。台账返回全部网元，并在 `scopes` 里分别给出
   `all` / `online` / `disconnect` 三套汇总；页面工具栏第一行的状态筛选决定展示
   哪一套。`ran_inventory_device_mail` 仍固定只发 `online`。
2. **关联键**：资产表 `neuuid` ↔ 网元表 `id`（实测 100% 命中），缺 `neuuid` 用
   `neid` ↔ `nbiId` 兜底；两者都命不中的资产行不进台账。
3. **硬件分组**：按 `inventoryunittype` —— pack/RRU/antenna/subrack/shelf/rack/accessory。
4. **机龄**：该网元最早一台设备的 `dateofmanufacture` 至今（365.25 天/年）；
   投产取最早 `networkaccesstime`。均为「一台设备」口径，不是整站上线日期。
5. **软件包**：按 `pkgtype` 计数；补丁 = `patchPackage` + `hotpatchPackage`。
6. `inventorystatus` / `swstatus` / `maintainStatus` 上游未给字典，原样保留、不推断。
7. **按设备拆列**（台账下面那张表）：板卡 / 射频 / 天馈三类都按 `vendorunittypename`
   一列一个细型号（VBPe3p / R9242E M8090 / AIMM…），不按 `packfunction` 分组。
   上面的型号透视仍用 `packfunction`，不因这张表改口径。
8. **站点属性与容量列**（按设备表，2026-12-07 加）：站点 ID 右侧追加
   Site Type（`app.eflow_site.site_information`）与 2G/3G/4G/5G Capacity。
   容量按站点名归一化关联四张 NGI 小区表，按 `antenna_azimuth` 升序把每个扇区压成
   一个数（2G 求 `trxnumber`，3G/4G/5G 数 `cellname` 个数）；取不到写 `-`。
   实现在 `ran_inventory_site_capacity.py`。

取数在 `ran_inventory_client.py`，这里只做纯计算与进程内缓存。
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timezone

from backend.services.ran_inventory import ran_inventory_client as client
from backend.services.ran_inventory import ran_inventory_site_capacity as site_capacity
from backend.services.ran_inventory.ran_inventory_client import (
    INV_KINDS, HOST, PORT,
)

logger = logging.getLogger("ran_inventory_service")

# 台账是慢变量：资产表每天约 04:00 由网管刷新一次，10 分钟缓存足够
CACHE_TTL = max(0, int(os.environ.get("RAN_INV_CACHE_TTL", "600")))

# hw 的 inventoryunittype → 台账分组（key 与前端 i18n 一一对应）
UNIT_GROUPS = (
    ("pack", "板卡"),
    ("RRU", "射频单元"),
    ("antenna", "天馈"),
    ("subrack", "机箱"),
    ("shelf", "机架层"),
    ("rack", "机柜"),
    ("accessory", "配件"),
)

# 型号取哪个字段（上面的「型号透视」与汇总表的型号列都用它）：
#   · pack / RRU 取 `packfunction` —— 就是 VBP / VFC / R9242E 这类可采购的板卡与射频型号；
#     `vendorunittypename` 是它下面的细变体（VBPe3p / R9242E M8090），61 种太碎，
#     Top10 只覆盖 72.6%，不适合做「每组 N 列 + 其他」的型号透视。
#   · antenna 反过来：`packfunction` 全是 RETC（电调控制器类，1 种，没有信息量），
#     天线型号只能取 `vendorunittypename`（AIMM20M11S0v03 等，14 种，Top8 覆盖 98.6%）。
# 下面的「按设备」表换成细型号：板卡 / 射频 / 天馈三类都取 `vendorunittypename`，
# 一列一个型号、全列、不归并「其他」，也不按 packfunction 分组。
MODEL_CATEGORIES = ("pack", "RRU", "antenna")
DEVICE_CATEGORIES = MODEL_CATEGORIES


def model_of(unit_type: str, row: dict) -> str:
    """一条硬件记录的型号名。空值统一成「(未标注)」，避免页面上出现空白列。"""
    if unit_type == "antenna":
        return _s(row.get("vendorunittypename")) or "(未标注)"
    return (_s(row.get("packfunction")) or _s(row.get("vendorunittypename"))
            or "(未标注)")


def device_name(row: dict) -> str:
    """按设备表的列名：细型号 vendorunittypename（VBPe3p / R9242E M8090）。空则回退采购族。"""
    return (_s(row.get("vendorunittypename")) or _s(row.get("packfunction"))
            or "(未标注)")


def device_family(row: dict) -> str:
    """细型号所属的采购族（packfunction），只放在气泡里，不参与分组。"""
    return _s(row.get("packfunction")) or "(未标注)"


# ---------------------------------------------------------------- 工具
def _s(v):
    return "" if v is None else str(v)


def _dt(v):
    """'2023-03-14 16:17:56' / '2026-07-14T00:11:14+00:00' → 'YYYY-MM-DD'。"""
    s = _s(v)
    return s[:10] if len(s) >= 10 else ""


def _years_from(day: str, today: date) -> float | None:
    if not day:
        return None
    try:
        return round((today - date.fromisoformat(day)).days / 365.25, 1)
    except ValueError:
        return None


# ---------------------------------------------------------------- 聚合
def _aggregate(hw: list, sw: list, opt: list, ne: list,
               today: date | None = None) -> tuple[dict, dict]:
    """把四张原始表聚合成 (台账 payload, 逐网元明细)。保留全部网元，按状态分组汇总。"""
    today = today or date.today()
    ne_by_uuid = {r.get("id"): r for r in ne if r.get("id")}
    ne_by_nbi = {_s(r.get("nbiId")): r for r in ne}

    def ne_key(row: dict):
        """资产行归属的网元 uuid：neuuid 优先，neid↔nbiId 兜底，取不到返回 None。"""
        u = row.get("neuuid")
        if u in ne_by_uuid:
            return u
        n = ne_by_nbi.get(_s(row.get("neid")))
        return n["id"] if n else None

    # 资产只保留能关联到网元表的行；关联键口径不随网元状态变化
    hw_ne = [r for r in hw if ne_key(r)]
    sw_ne = [r for r in sw if ne_key(r)]
    opt_ne = [r for r in opt if ne_key(r)]

    units_by_ne: dict[str, list] = defaultdict(list)
    for r in hw_ne:
        units_by_ne[ne_key(r)].append(r)
    opt_by_ne: dict[str, list] = defaultdict(list)
    for r in opt_ne:
        opt_by_ne[ne_key(r)].append(r)
    sw_by_ne: dict[str, list] = defaultdict(list)
    for r in sw_ne:
        sw_by_ne[ne_key(r)].append(r)

    # 型号字典：全部网元（含 disconnect）按数量降序编号；字典必须覆盖所有逐网元
    # 引用，否则前端会把离线网元的型号显示成 #下标。逐网元只发 [下标, 数量] 对。
    model_counter = {g: Counter() for g in MODEL_CATEGORIES}
    for u in hw_ne:
        t = _s(u.get("inventoryunittype"))
        if t in model_counter:
            model_counter[t][model_of(t, u)] += 1
    model_index = {g: {name: i for i, (name, _) in enumerate(c.most_common())}
                   for g, c in model_counter.items()}
    model_defs = {g: [{"name": name, "n": n} for name, n in c.most_common()]
                  for g, c in model_counter.items()}

    # 细型号字典（板卡 / 射频 / 天馈）：按全网数量降序编号，逐网元只发 [下标, 数量]。
    # 同一细型号若跨了两个 packfunction（少见），family 取数量多的那个族，仅用于气泡。
    device_counter = {c: Counter() for c in DEVICE_CATEGORIES}
    device_family_tally = {c: defaultdict(Counter) for c in DEVICE_CATEGORIES}
    for u in hw_ne:
        t = _s(u.get("inventoryunittype"))
        if t not in device_counter:
            continue
        name = device_name(u)
        device_counter[t][name] += 1
        device_family_tally[t][name][device_family(u)] += 1
    device_defs = []
    device_index = {}
    for cat in DEVICE_CATEGORIES:
        for name, n in device_counter[cat].most_common():
            device_index[(cat, name)] = len(device_defs)
            device_defs.append({
                "cat": cat,
                "name": name,
                "family": device_family_tally[cat][name].most_common(1)[0][0],
                "n": n,
            })

    ledger = []
    for n in ne:
        uid = n["id"]
        units = units_by_ne.get(uid, [])
        cnt = Counter(_s(u.get("inventoryunittype")) for u in units)
        opts = opt_by_ne.get(uid, [])
        pkgs = sw_by_ne.get(uid, [])
        # 按型号计数（只对 pack / RRU / antenna 三类有意义的型号）
        mc: dict[str, list] = {}
        for g in MODEL_CATEGORIES:
            tally = Counter(model_of(g, u) for u in units
                            if _s(u.get("inventoryunittype")) == g)
            mc[g] = [[model_index[g][name], n] for name, n in tally.most_common()]
        dc = []
        for cat in DEVICE_CATEGORIES:
            dtally = Counter(device_name(u) for u in units
                             if _s(u.get("inventoryunittype")) == cat)
            dc.extend([device_index[(cat, name)], n] for name, n in dtally.most_common())
        launch = min((_dt(u.get("networkaccesstime")) for u in units
                      if _dt(u.get("networkaccesstime"))), default="")
        oldest = min((_dt(u.get("dateofmanufacture")) for u in units
                      if _dt(u.get("dateofmanufacture"))), default="")
        ledger.append({
            "id": uid,
            "state": ("online" if _s(n.get("connectionState")) == "1"
                      else "disconnect"),
            "site": _s(n.get("name")) or _s(n.get("displayName")),
            "display": _s(n.get("displayName")),
            "nbi": _s(n.get("nbiId")),
            "moc": _s(n.get("moc")),
            "sub": _s(n.get("subType")),
            "ip": _s(n.get("ipAddress")),
            "proto": _s(n.get("protocol")),
            "ver": _s(n.get("version")),
            "maint": _s(n.get("maintainStatus")),
            "hw": len(units),
            "u": {g: cnt.get(g, 0) for g, _ in UNIT_GROUPS},
            "mc": mc,
            "dc": dc,
            "opt": len(opts),
            "sw": len(pkgs),
            "patch": sum(1 for p in pkgs
                         if _s(p.get("pkgtype")) in ("patchPackage", "hotpatchPackage")),
            "launch": launch,
            "oldest": oldest,
            "age": _years_from(oldest, today),
            "hw_bad": sum(1 for u in units if _s(u.get("inventorystatus")) == "2"),
            "opt_bad": sum(1 for o in opts if _s(o.get("inventorystatus")) == "2"),
        })

    online_rows = [r for r in ledger if r["state"] == "online"]
    disconnect_rows = [r for r in ledger if r["state"] == "disconnect"]
    scopes = {
        "all": _scope_stats(ledger, units_by_ne, opt_by_ne),
        "online": _scope_stats(online_rows, units_by_ne, opt_by_ne),
        "disconnect": _scope_stats(disconnect_rows, units_by_ne, opt_by_ne),
    }

    times = [_s(r.get("updatetime")) for r in hw_ne if r.get("updatetime")]
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "snapshot": max(times) if times else "",
        "source": {"host": f"{HOST}:{PORT}", "kinds": list(INV_KINDS)},
        "counts": {
            "ne_total": len(ne),
            "ne_online": len(online_rows),
            "ne_offline": len(ne) - len(online_rows),
        },
        "scopes": scopes,
        "model_defs": model_defs,
        "device_defs": device_defs,
        "ne": ledger,
    }

    detail = {"hw": {}, "opt": {}, "sw": {}}
    for r in hw_ne:
        detail["hw"].setdefault(ne_key(r), []).append({
            "t": _s(r.get("inventoryunittype")),
            "m": _s(r.get("packfunction")),
            "mt": _s(r.get("vendorunittypename")),
            "sn": _s(r.get("serialnumber")),
            "p": _s(r.get("unitposition")),
            "d": _dt(r.get("dateofmanufacture")),
            "st": _s(r.get("inventorystatus")),
        })
    for r in opt_ne:
        detail["opt"].setdefault(ne_key(r), []).append({
            "v": _s(r.get("vendorname")),
            "pn": _s(r.get("vendorpn")),
            "sn": _s(r.get("vendorsn")),
            "p": _s(r.get("unitposition")),
            "d": _dt(r.get("datecode")),
            "st": _s(r.get("inventorystatus")),
        })
    for r in sw_ne:
        detail["sw"].setdefault(ne_key(r), []).append({
            "t": _s(r.get("pkgtype")),
            "v": _s(r.get("pkgver")),
            "m": _s(r.get("mainpkgver")),
            "st": _s(r.get("swstatus")),
            "a": _dt(r.get("timeofactivation")),
        })
    return payload, detail


def _scope_stats(rows: list[dict], units_by_ne: dict[str, list],
                 opt_by_ne: dict[str, list]) -> dict:
    """给定状态范围（全部 / online / disconnect）的卡片与图表汇总。

    这些数字以前只在线上范围内算一次；现在按状态各算一份，前端切换筛选时
    只换展示哪一份，不在浏览器里重算口径（避免与后端口径漂移）。
    """
    unit_totals = Counter()
    for row in rows:
        for g, _ in UNIT_GROUPS:
            unit_totals[g] += row["u"].get(g, 0)

    hw_by_type = Counter()
    moc_counter = Counter()
    for r in rows:
        moc_counter[r["moc"]] += 1
        hw_by_type[r["moc"]] += r["hw"]
    by_type = [{
        "moc": moc, "ne": n, "hw": hw_by_type[moc],
        "opt": sum(r["opt"] for r in rows if r["moc"] == moc),
    } for moc, n in moc_counter.most_common()]

    year_hist = Counter()
    vendor = Counter()
    pack_models = Counter()
    rru_models = Counter()
    ant_models = Counter()
    for r in rows:
        uid = r["id"]
        for u in units_by_ne.get(uid, []):
            y = _dt(u.get("dateofmanufacture"))[:4]
            if y:
                year_hist[y] += 1
            t = _s(u.get("inventoryunittype"))
            if t == "pack":
                pack_models[_s(u.get("packfunction"))] += 1
            elif t == "RRU":
                rru_models[_s(u.get("packfunction"))] += 1
            elif t == "antenna":
                ant_models[_s(u.get("vendorunittypename"))] += 1
        for o in opt_by_ne.get(uid, []):
            vendor[_s(o.get("vendorname")) or "(未标注)"] += 1

    vendors = [{"name": k, "n": v} for k, v in vendor.most_common(7)]
    if len(vendor) > 7:
        vendors.append({"name": "其他", "n": sum(list(vendor.values())[7:])})

    ages = [r["age"] for r in rows if r["age"] is not None]
    counts = {
        "ne": len(rows),
        "sites": len({r["site"] for r in rows}),
        "hw": sum(r["hw"] for r in rows),
        "sw": sum(r["sw"] for r in rows),
        "opt": sum(r["opt"] for r in rows),
        "hw_bad": sum(r["hw_bad"] for r in rows),
        "opt_bad": sum(r["opt_bad"] for r in rows),
        "patch_total": sum(r["patch"] for r in rows),
        "patch_ne": sum(1 for r in rows if r["patch"] > 0),
        "avg_age": round(sum(ages) / len(ages), 1) if ages else None,
        "old_ne": sum(1 for r in rows if r["age"] is not None and r["age"] >= 8),
    }
    return {
        "counts": counts,
        "unit_totals": [{"key": g, "label": label, "n": unit_totals[g]}
                        for g, label in UNIT_GROUPS],
        "by_type": by_type,
        "years": [{"year": y, "n": year_hist[y]} for y in sorted(year_hist)],
        "opt_vendors": vendors,
        "pack_models": [{"name": k, "n": v} for k, v in pack_models.most_common(10)],
        "rru_models": [{"name": k, "n": v} for k, v in rru_models.most_common(8)],
        "ant_models": [{"name": k, "n": v} for k, v in ant_models.most_common(6)],
    }


# ---------------------------------------------------------------- 取数入口
def collect() -> tuple[dict, dict]:
    """取一次全量并聚合。异常向上抛，由路由层转成 error payload。"""
    sess = client.Session().acquire()
    try:
        inv = {k: client.fetch_inventory(sess, k) for k in INV_KINDS}
        ne = client.fetch_network_elements(sess)
    except client.AuthExpired:
        logger.warning("[RAN-INV] 取数遇到 401/403，强制重登后重试一次")
        sess = client.Session().acquire(force_refresh=True)
        inv = {k: client.fetch_inventory(sess, k) for k in INV_KINDS}
        ne = client.fetch_network_elements(sess)

    for k in INV_KINDS:
        rows, total = inv[k]
        if total and len(rows) < total:
            raise RuntimeError(
                f"{k} 资产只有 {len(rows)} 行，低于上游声明总数 {total}，"
                "判定为分页残片，拒绝生成台账"
            )
        if len(rows) < 100:
            raise RuntimeError(
                f"{k} 资产只有 {len(rows)} 行，低于安全阈值 100，拒绝生成台账")

    payload, detail = _aggregate(inv["hw"][0], inv["sw"][0], inv["opt"][0], ne)
    payload["auth_source"] = sess.source
    # 站点属性（Site Type）与 2G/3G/4G/5G 容量来自本机 PG，与上游取数互不影响：
    # 拿不到就写 '-'，不阻断台账。
    site_capacity.enrich(payload)
    return payload, detail


# ---------------------------------------------------------------- 进程内缓存
_CACHE: dict = {"at": 0.0, "payload": None, "detail": None}
_LOCK = threading.Lock()


def ledger_payload(force: bool = False) -> dict:
    """台账汇总（含全部网元清单与按状态分组的 scopes）。命中缓存则不打上游。"""
    now = time.time()
    with _LOCK:
        cached = _CACHE["payload"]
        fresh = cached is not None and (now - _CACHE["at"]) < CACHE_TTL and not force
        if fresh:
            out = dict(cached)
            out["from_cache"] = True
            out["cache_age_sec"] = int(now - _CACHE["at"])
            return out
    payload, detail = collect()
    with _LOCK:
        _CACHE.update({"at": time.time(), "payload": payload, "detail": detail})
    out = dict(payload)
    out["from_cache"] = False
    out["cache_age_sec"] = 0
    return out


def ne_detail(ne_id: str) -> dict:
    """单网元的硬件/光模块/软件包明细，从缓存里的明细取，不二次抓上游。"""
    with _LOCK:
        detail = _CACHE["detail"]
        fresh = detail is not None and (time.time() - _CACHE["at"]) < CACHE_TTL
    if not fresh:
        ledger_payload()  # 触发一次取数，填满缓存
        with _LOCK:
            detail = _CACHE["detail"]
    if not detail:
        return {"ne_id": ne_id, "hw": [], "opt": [], "sw": []}
    return {
        "ne_id": ne_id,
        "hw": detail["hw"].get(ne_id, []),
        "opt": detail["opt"].get(ne_id, []),
        "sw": detail["sw"].get(ne_id, []),
    }


def cache_info() -> dict:
    with _LOCK:
        return {
            "cached": _CACHE["payload"] is not None,
            "age_sec": int(time.time() - _CACHE["at"]) if _CACHE["at"] else None,
            "ttl_sec": CACHE_TTL,
        }
