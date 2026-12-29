# -*- coding: utf-8 -*-
r"""拓扑链路流量利用率（Weathermap 口径）：把 iPRAN KPI 端口速率贴到拓扑边上。

为什么单独成文件
----------------
拓扑取数（UME 8 次调用）与端口性能取数（`ipran_kpi_sync` 写库的 15 分钟表）是
**两条独立的链路**，谁也不知道对方存在。本模块只做「把两边对齐」这一件事：
按 `(网元名, 端口名)` 把 KPI 表里最新一个采样时刻的收发速率换算成利用率，填进
`ipran_topo_service._aggregate()` 组装出来的 `edges`。

数据源（只读）
--------------
`data/ipran_ume/ipran_ume_kpi.sqlite3`（便携/回退）或本机 PG schema `ipran_ume`
（生产），表名取 `ipran_ume_kpi_service.IPRAN_KPI_QUERY_CONFIGS[*].table_name`
——**不在这里另抄一份表清单**，采集侧改表名时这里自动跟着走。

同一批数据在库里实测有**三种表结构**，都要认：

| 结构 | 判定 | 取数 |
| --- | --- | --- |
| 宽表 | 有 `Receive Traffic Rate(Mbps)` / `Send Traffic Rate(Mbps)` 两列 | 直接取两列 |
| EAV | 有 `Counter` / `Counter Value` 两列 | `Counter` 字段存的就是上面两个指标名，按名字筛 |
| 交换机 PM | 有 `Rx Rate(bits/s)` / `Tx Rate(bits/s)` 两列 | 速率 /1e6 转 Mbps；有 `Rx/Tx Utilization(%)` 时直接用 UME 的百分比（`Measure Object` 是 ifName，见下） |

只取**每个网元各自最新的一个 `Begin Time`**（`GROUP BY "ME"` 取各自 MAX，再按
时刻取行；为什么不能用全表 MAX 见 `read_snapshot` 的 docstring），实测 9 张表合计
~2.4s，不扫历史。原来写的是「每张表最新的一个 Begin Time」，2026-12-07 因为网元
之间时钟快慢不一（差 8 小时）把覆盖率塌掉才发现，已改。

口径（与 Weathermap 语义对齐，改之前先读）
----------------------------------------
1. **链路名前缀确定方向**：UME 链路名形如 `A设备-端口_B设备-端口`，设备名自己带
   `_` 和 `-`，所以**不能按分隔符切**；必须拿这条边两端的网元名去卡
   `startswith(名 + "-")` 与 `_名 + "-"`（见 `parse_link_ports`）。
2. **源侧发送 = 源→宿**：`txUtil` 取源设备该端口的发送方向（`Send Traffic Rate`
   或交换机表的 `Tx Utilization`），`rxUtil` 取同一端口的接收方向。源侧没采到时
   退到宿侧并把两个方向**对调**（宿侧收到的正是源侧发出的），不是把方向猜成一样。
3. **利用率**：交换机表的行里 UME 已经算好利用率（分母是接口真实带宽），优先用它
   —— `ETH:` 这类链路名解析不出速率的端口因此也有数；其余表按
   `Mbps ÷ (端口速率 × 1000) × 100` 现算，端口速率来自链路名（`layers.speed_gb`，
   `10GE/25GE/100GE`），解析不出就**不给数字**，界面显示 N/A —— 不拿 `gb=None`
   去凑一个 0。
4. **交换机端口名要翻译**：拓扑链路名里的端口是标签（`SUB-5950-36TM-E[0-0-1-1]-GE:24`），
   交换机 PM 表的 `Measure Object` 却是 ifName（`gei-0/1/1/24`，常带 UME 描述后缀
   `gei-0/1/1/1 [to][5950_gul02][...]`，取首个空白前的一段）。按
   `port_label_key()` / `ifname_key()` 的结构键对齐（数字逐位相等才认，见常量注释），
   对不上就跳过 —— 不做模糊匹配。
5. **折叠边取组内最大**：一条边折叠了 n 条物理链路时，`rxUtil`/`txUtil` 取组内
   **最大**利用率 —— 与「带宽取最小端口速率」同一取向：让最先拥塞的那条浮现出来。
   每条物理链路的明细在 `utilPorts` 里。
6. `-SubPort:N` 行一律跳过：那是端口的子通道聚合行，和端口行同时存在，一起算会重复。

已知限制（界面必须如实体现，不要静默）
------------------------------------
- **IP RAN 层已整层覆盖（2026-12-07）**：`ipran_kpi_config.json` 新增
  `IPRAN_ALL_PORTS`（94 个网元、`filterlayer=me`、回看 24 小时），实测 ipran 层
  **138/144 条边、165/171 个端口**有流量（改之前只有 50 条边 —— 老配置只采 6 个
  查询/约 13 个网元）。剩下 6 条边是 `ETH:` 端口，端口速率解析不出，本来也只能 N/A。
- **其它层仍是部分覆盖**：metro 45/51；ipcore 自 2026-12-29 起做了两件事：
  ① 修复 UME 接口表 `Measure Object` 带描述后缀（`gei-0/1/1/1 [to][...]`）时
     `ifname_key` 认不出首个 ifName 的问题（取首个空白前的一段），并针对
     Leaf-03/Leaf-04 之间 UME 把链路名首端写成 `Leaf-043` 的粘连做了逐条还原；
  ② 新增 `IPCORE_ROUTERS`（UME 模板 `IPCORE-Routers_KPI_NEW`，id `1728025183899`，
     `BNCTN.PMP`、4 台 M6000-8S-Plus、回看 2 小时）。只修 ① 时实测 114/126 →
     **119/126**（+5 条：5950-60sm E01/E02 互联、5950_GUL02↔5950_GUL01、
     HQ_MSC2-5960QU-SR-Leaf-03↔Leaf-04，以及与 DCW1/DCW2 的两条交换机侧边）；
     再加 ② 模板后到 **123/126**（再补 4 条路由器侧边）。剩余 3 条仍未覆盖：
     ODC-M6000-8S-DCW1↔ODC_SPE03（ETH 口，模板和交换机表都没返回）、
     5960-4M-HC_1↔5960-52TM（5960-52TM 无行、HC_1 无 SmartGroup 行）、
     HQ_MSC2-5960QU-SR-Leaf-10↔HQ-9904S-Spine01（Leaf-10 无 100GE:49 接口行）。
- `Measure Object` 与拓扑端口名仍是**字符串精确匹配**（大小写不敏感，先去掉 UME
  的描述后缀）；型号或板卡命名有差异时会 miss，`traffic_partial` 的数字会跟着变，
  不猜近似名（Leaf-043 那条只在第二端精确命中、两端端口名完全相同的前提下还原，
  不做通用模糊匹配）。
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

from backend.database import get_raw_connection
from backend.dialect_helpers import table_columns
from backend.services.ipran.ipran_ume_kpi_service import IPRAN_KPI_QUERY_CONFIGS
from backend.services.ipran_topo import layers

logger = logging.getLogger("ipran_topo")

DB_PATH = Path(__file__).resolve().parents[3] / "data" / "ipran_ume" / "ipran_ume_kpi.sqlite3"

# 两个计数器的名字在宽表列名与 EAV 的 Counter 取值里**完全一致**，所以只留一份常量
RX_COUNTER = "Receive Traffic Rate(Mbps)"
TX_COUNTER = "Send Traffic Rate(Mbps)"

# 交换机 PM 表（`IPCORE_SWITCHES`，2026-12-08 新增）：UME 历史性能的 Interface 模板
# 不认 `BNCTN.PMP` 那组 Mbps 计数器（对 ZXR10 5960/5950/9904S 直接 499），改用
# `ip_interface` + 这四项。导出后的表头就是下面四个；**速率是 bit/s**，利用率是
# **0~1 的小数**（界面上的 0.01% 在导出里是 0.0001），读的时候各自换算。
RX_BPS = "Rx Rate(bits/s)"
TX_BPS = "Tx Rate(bits/s)"
RX_UTIL = "Rx Utilization(%)"
TX_UTIL = "Tx Utilization(%)"
BPS_PER_MBPS = 1_000_000.0

# 端口标签 → ifName 的结构关系（2026-12-08 用 ipcore 全层 434 个端口实测）：
# 拓扑链路里的端口标签形如 `SUB-5950-36TM-E[0-0-1-1]-GE:24` / `[0-0-1-1]-ETH:51`，
# 性能表的 `Measure Object` 却是 ifName `gei-0/1/1/24`。对应关系是
# **ifName 的四个数字 = (rack, slot, subslot, port)**，即方括号第 1/3/4 位加冒号后的
# 端口号，第 2 位 shelf 不写进 ifName；SmartGroup 标签 `[0-0-255]-SmartGroup:1`
# 对应 `smartgroup1`。交换机侧 312/312 个端口按此规则唯一命中、零歧义；对不上的是
# M6000/9000（它们走 BNCTN.PMP 表）与当前没采到的设备 —— 对不上就跳过，不猜近似名。
_PORT_LABEL_RE = re.compile(r"^(?:.*?)\[(\d+)-(\d+)-(\d+)(?:-(\d+))?\]-([A-Za-z0-9]+):(\d+)$")
_IFNAME_RE = re.compile(r"^[a-z][a-z0-9]*?-(\d+)/(\d+)/(\d+)/(\d+)$", re.I)

# 子通道聚合行：与端口行同时存在，一起用会重复计数
_SUBPORT_RE = re.compile(r"-SubPort:\d+$", re.I)

# 每条边的利用率明细不再截断：Link details 要列出所有物理链路的收发，
# 2026-12-08 用户要求「隐藏的也要显示」。折叠边最多几十条，抽屉整体滚动即可。


# ----------------------------------------------------------------------------
# 纯函数（不碰数据库，便于单测）
# ----------------------------------------------------------------------------
def parse_link_ports(name: str, left: str, right: str):
    r"""`A设备-端口_B设备-端口` → ((A设备, 端口), (B设备, 端口))；对不上返回 None。

    不能按 `_` 或 `-` 切分：设备名本身就是 `M6K_2S16_Logan_Town_UPE100` 这种，
    板卡名里也有 `-`（`P90E-4XGET-SFP+[0-0-0-1]-10GE:2`）。所以拿这条边已知的
    两个网元名去卡首尾：`名-` 开头、`_名-` 结尾，中间留给端口。大小写不敏感，
    返回的网元名以链路名里的写法为准（KPI 侧同样是 UME 的 displayName）。
    """
    if not name or not left or not right:
        return None
    low = name.lower()
    for a, b in ((left, right), (right, left)):
        if not low.startswith(a.lower() + "-"):
            continue
        start = len(a) + 1
        tail = "_" + b.lower() + "-"
        idx = low.find(tail, start)
        if idx < 0:
            continue
        port_b_start = idx + 1 + len(b) + 1
        port_a = name[start:idx]
        port_b = name[port_b_start:]
        # 两端端口都为空说明链路名不符合约定（例如两端同名的自环），不当成有效解析
        if not port_a or not port_b:
            return None
        return (name[:len(a)], port_a), (name[idx + 1:idx + 1 + len(b)], port_b)

    # UME 链路名粘连兜底（2026-12-29 实测，仅 ipcore、仅 1 对相邻 Leaf）：
    # HQ_MSC2-5960QU-SR-Leaf-03 与 Leaf-04 之间的 4 条物理链路，链路名首端写成
    # `...Leaf-043-SUB-...`（等于右端设备名 + 左端设备尾号），常规前缀匹配认不出。
    # 只在「第二端精确命中、首端以完全相同端口名结尾、首端前缀恰好是另一设备名
    # + 本端尾号」时才还原，不放开通用模糊匹配；其余情况仍返回 None。
    for a, b in ((left, right), (right, left)):
        tail = "_" + b.lower() + "-"
        idx = low.find(tail)
        if idx <= 0:
            continue
        port_b = name[idx + 1 + len(b) + 1:]
        if not port_b:
            continue
        first = name[:idx]
        suffix = "-" + port_b
        if not first.endswith(suffix):
            continue
        prefix = first[:-len(suffix)]
        if prefix.lower() == (b + a[-1]).lower():
            return (left, port_b), (right, port_b)
    return None


def util_pct(mbps, gb):
    """Mbps / (GB × 1000) → 百分比；任一缺失或带宽非法返回 None（界面显示 N/A）。"""
    if mbps is None or gb is None:
        return None
    try:
        rate = float(mbps)
        speed = float(gb)
    except (TypeError, ValueError):
        return None
    if speed <= 0:
        return None
    return round(rate * 100.0 / (speed * 1000.0), 2)


def _to_float(value):
    """`"2,435,094.46"` / `2435094.46` → float；空值或脏值返回 None。"""
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def bits_to_mbps(value):
    """bit/s → Mbps（交换机 PM 表给的是 bit/s）。"""
    v = _to_float(value)
    return None if v is None else v / BPS_PER_MBPS


def frac_to_pct(value):
    """0~1 的利用率小数 → 百分比。UME 导出的是 `0.0001`（=0.01%），不是 0.01。"""
    v = _to_float(value)
    if v is None:
        return None
    return round(v * 100.0, 4)


def port_label_key(label: str):
    """拓扑端口标签 → 与 ifName 对齐的数字键；对不上返回 None。

    `SUB-5950-36TM-E[0-0-1-1]-GE:24` → `("n", "0", "1", "1", "24")`（丢掉 shelf 位）；
    `[0-0-255]-SmartGroup:1` → `("sg", "1")`。
    """
    m = _PORT_LABEL_RE.match(str(label or "").strip())
    if not m:
        return None
    rack, _shelf, slot, subslot, kind, port = m.groups()
    if kind.lower() == "smartgroup":
        return ("sg", port)
    return ("n", rack, slot, subslot or "0", port)


def ifname_key(name: str):
    """UME ifName → 与端口标签对齐的数字键；对不上返回 None。

    `gei-0/1/1/24` → `("n", "0", "1", "1", "24")`；`smartgroup1` → `("sg", "1")`。
    UME 的接口表里 ifName 后面常带描述（`gei-0/1/1/1 [to][5950_gul02][...]`），
    只取首个空白前的 ifName；拿不到合法 ifName 仍返回 None。
    """
    text = str(name or "").strip()
    token = text.split(None, 1)[0] if text else ""
    low = token.lower()
    if low.startswith("smartgroup") and low[len("smartgroup"):].isdigit():
        return ("sg", low[len("smartgroup"):])
    m = _IFNAME_RE.match(token)
    if not m:
        return None
    rack, slot, subslot, port = m.groups()
    return ("n", rack, slot, subslot, port)


def _row_values(row):
    """统一 snapshot 行 → `(rx_mbps, tx_mbps, rx_util, tx_util, kind)`。

    老调用方（单测/旧表）给的是 2 元组，按「只有 Mbps、没有利用率」处理；
    新表给 5 元组，最后一位标出这一行是按**端口标签**还是 **ifName** 存的。
    """
    if row is None:
        return None
    if len(row) >= 5:
        return row[0], row[1], row[2], row[3], row[4]
    return row[0], row[1], None, None, "label"


def _ifname_index(snapshot: dict) -> dict:
    """`{(网元小写, 数字键): row}`：交换机 PM 表的 ifName 行按结构键索引。

    没给利用率列的旧表、以及本来就按端口标签存的表都不会进这个索引 —— 只有
    `kind == "ifname"` 的行需要翻译成拓扑里的端口标签。

    同一台设备若有两个 ifName 落到同一个数字键（不同前缀但槽位/端口号相同），
    **两个都丢掉**而不是随便挑一个：宁可这条边显示 N/A，也不把别的端口的数据
    贴上去（与「不猜近似名」同一取向）。
    """
    index = {}
    ambiguous = set()
    for (me, name), row in snapshot.items():
        values = _row_values(row)
        if values is None or values[4] != "ifname":
            continue
        key = ifname_key(name)
        if key is None:
            continue
        slot = (me, key)
        if slot in index:
            ambiguous.add(slot)
        else:
            index[slot] = values
    for slot in ambiguous:
        index.pop(slot, None)
    return index


def annotate(edges: list, node_names: dict, snapshot: dict, spec: layers.LayerSpec) -> dict:
    """把 `snapshot` 里的端口速率/利用率贴到 `edges` 上（就地修改），返回统计。

    snapshot: {(网元名小写, 端口名或 ifName 小写): (rx_mbps, tx_mbps[, rx_util, tx_util, kind])}

    两种行都要认：
    - 路由器/微波的 KPI 表按**端口标签**存（`Measure Object` = 拓扑链路里的端口名），
      利用率由 `Mbps ÷ 端口速率` 现算；
    - 交换机的 PM 表按 **ifName** 存（`gei-0/1/1/24`），且 UME 已经给了利用率 ——
      优先用 UME 的值（ETH 这类解析不出速率的端口也有数），没有再按速率现算。
    """
    stats = {
        "totalEdges": len(edges), "matchedEdges": 0,
        "totalPorts": 0, "matchedPorts": 0, "noBandwidthPorts": 0,
    }
    ifname_rows = _ifname_index(snapshot)

    def lookup(me: str, port: str):
        row = _row_values(snapshot.get((me.lower(), port.lower())))
        if row is not None:
            return row
        key = port_label_key(port)
        if key is None:
            return None
        return ifname_rows.get((me.lower(), key))

    for edge in edges:
        s_name = node_names.get(edge.get("s"), "")
        t_name = node_names.get(edge.get("t"), "")
        best_rx = None
        best_tx = None
        per_port = []
        for link_name in edge.get("ports") or []:
            pair = parse_link_ports(link_name, s_name, t_name)
            if pair is None:
                continue
            stats["totalPorts"] += 1
            (me_a, port_a), (me_b, port_b) = pair
            # 源侧 = 与 edge.s 同名的那一端；链路名的顺序由 UME 决定，不一定与 s/t 同向
            if me_a.lower() == s_name.lower():
                (src_me, src_port), (dst_me, dst_port) = (me_a, port_a), (me_b, port_b)
            else:
                (src_me, src_port), (dst_me, dst_port) = (me_b, port_b), (me_a, port_a)

            row = lookup(src_me, src_port)
            gb = layers.speed_gb(src_port, spec)
            side = "src"
            if row is None:
                # 源侧没采到：宿侧「收到」= 源侧「发出」，速率与利用率一起对调，
                # 不当成同一方向
                row = lookup(dst_me, dst_port)
                if row is not None:
                    row = (row[1], row[0], row[3], row[2], row[4])
                    gb = layers.speed_gb(dst_port, spec)
                    side = "dst"
            if row is None:
                continue

            stats["matchedPorts"] += 1
            rx = row[2] if row[2] is not None else util_pct(row[0], gb)
            tx = row[3] if row[3] is not None else util_pct(row[1], gb)
            if rx is None and tx is None:
                if gb is None:
                    # 既没有 UME 利用率、端口速率也解析不出：才算「有流量但显示 N/A」
                    stats["noBandwidthPorts"] += 1
                continue
            per_port.append({
                "port": src_port if side == "src" else dst_port,
                "me": src_me if side == "src" else dst_me,
                "side": side, "gb": gb, "rx": rx, "tx": tx,
            })
            if rx is not None and (best_rx is None or rx > best_rx):
                best_rx = rx
            if tx is not None and (best_tx is None or tx > best_tx):
                best_tx = tx

        if best_rx is not None or best_tx is not None:
            stats["matchedEdges"] += 1
            edge["rxUtil"] = best_rx
            edge["txUtil"] = best_tx
            edge["utilPorts"] = per_port
    return stats


# ----------------------------------------------------------------------------
# 读库
# ----------------------------------------------------------------------------
def kpi_tables() -> list:
    """采集侧配置里的**流量**表名（去重、保序）。表名真相源在 KPI 服务，不在此处。

    只认 `kind=traffic`（缺省即 traffic）。同目录的光功率采集（`IPRAN_OPTICAL`，
    1 天粒度、6 个光功率计数器）也写在同一份配置里，若不过滤会被当成端口速率表
    读一遍 —— 行全部认不出、但白读 1.4 万行/次，还会把表数报成 8 张。
    """
    out = []
    seen = set()
    for cfg in IPRAN_KPI_QUERY_CONFIGS.values():
        cfg = cfg or {}
        if str(cfg.get("kind") or "traffic") != "traffic":
            continue
        table = str(cfg.get("table_name") or "").strip()
        if table and table not in seen:
            seen.add(table)
            out.append(table)
    return out


def _me_latest_marks(cur, table: str) -> dict:
    """每个网元**各自**的最新采样时刻 `{ME: Begin Time}`。见 read_snapshot 的口径说明。"""
    cur.execute(f'SELECT "ME", MAX("Begin Time") FROM "{table}" GROUP BY "ME"')
    return {str(me or "").strip(): str(ts) for me, ts in cur.fetchall() if me and ts}


def read_snapshot(tables: list | None = None) -> dict:
    """读每张表**每个网元各自最新**采样时刻的收发速率。

    返回 {"rows": {...}, "sampledAt": str|None, "tables": [...], "rowCount": int}。
    表不存在 / 结构不认识 / 空表都只是跳过，不让一层的流量数据把拓扑取数带崩。

    ⚠ 为什么不是「全表一个 `MAX("Begin Time")`」（2026-12-07 修）
    ----------------------------------------------------------
    UME 侧**单个网元的时钟/时区可以比其它网元快 8 小时**（已知：Gbarnga 表的
    `BU`、IP RAN 整层表的 `6120HS_SKD_COW` 一带）。全表 MAX 会落到那个「超前」
    网元的时刻上，而这个时刻其它 90 多个网元**还没有数据** —— 实测 IP RAN 整层表
    689,396 行里，全表 MAX（19:15）只有 **56 行 / 1 个网元**，而 91 个网元的最新
    时刻都在 11:15（各 3592 行/采样）。照全表 MAX 取，覆盖率会从 138/144 条边
    直接塌到个位数，而且**看起来像「没采集」而不是「取错了时刻」**。

    所以改成按 ME 分组各取自己的 MAX（`GROUP BY "ME"` 实测 689k 行 0.15s、
    810 万行 1.16s），再把这几 个时刻的行一次取回、在 Python 里按 ME 对应的
    时刻过滤。`sampledAt` 报**最多网元共享的那个时刻**（主流时刻），不是被超前
    网元顶出来的最大时刻 —— 后者会让页面显示「采样于 19:15」而绝大多数数据是
    11:15 的，属于假新鲜。

    跨表合并仍是「同一端口取时间戳较新的那条」（文本比较，同表内格式一致）。
    """
    tables = list(tables or kpi_tables())
    rows: dict = {}
    used = []
    total = 0
    stamp_votes: dict = {}
    conn = get_raw_connection(str(DB_PATH), logical_name="ipran_ume", timeout=20)
    try:
        for table in tables:
            try:
                cols = set(table_columns(conn, table))
            except Exception as exc:  # 表不存在（新机器 / 采集还没跑过）
                logger.debug("[TRAFFIC] 表 %s 不可用: %s", table, exc)
                continue
            eav = {"Counter", "Counter Value"} <= cols
            wide = {RX_COUNTER, TX_COUNTER} <= cols
            # 交换机 PM 表：bit/s 速率 + UME 已算好的利用率（2026-12-08 新增）
            bps = {RX_BPS, TX_BPS} <= cols
            has_util = bps and {RX_UTIL, TX_UTIL} <= cols
            if not (eav or wide or bps):
                logger.debug("[TRAFFIC] 表 %s 没有收发流量列，跳过（列: %s）", table, sorted(cols))
                continue
            cur = conn.cursor()
            try:
                marks = _me_latest_marks(cur, table)
                if not marks:
                    continue
                stamps = sorted(set(marks.values()))
                holds = ",".join("?" * len(stamps))
                if eav:
                    sql = (f'SELECT "Begin Time","ME","Measure Object","Counter","Counter Value" '
                           f'FROM "{table}" WHERE "Begin Time" IN ({holds})')
                elif bps:
                    util_sql = f',"{RX_UTIL}","{TX_UTIL}"' if has_util else ""
                    sql = (f'SELECT "Begin Time","ME","Measure Object","{RX_BPS}","{TX_BPS}"{util_sql} '
                           f'FROM "{table}" WHERE "Begin Time" IN ({holds})')
                else:
                    sql = (f'SELECT "Begin Time","ME","Measure Object","{RX_COUNTER}","{TX_COUNTER}" '
                           f'FROM "{table}" WHERE "Begin Time" IN ({holds})')
                cur.execute(sql, stamps)
                raw = cur.fetchall()
            finally:
                cur.close()
            used.append(table)
            total += len(raw)
            for r in raw:
                stamp = str(r[0] or "")
                me = str(r[1] or "").strip()
                mo = str(r[2] or "").strip()
                if not me or not mo or _SUBPORT_RE.search(mo):
                    continue
                # 只留「该网元自己的最新时刻」那一行；同一 IN 里其它网元的时刻不混用
                if stamp != marks.get(me):
                    continue
                stamp_votes[stamp] = stamp_votes.get(stamp, 0) + 1
                kind = "label"
                if bps:
                    # 交换机：Measure Object 是 ifName，速率要 /1e6，利用率是 0~1 小数
                    rx, tx = bits_to_mbps(r[3]), bits_to_mbps(r[4])
                    rxu = frac_to_pct(r[5]) if has_util else None
                    txu = frac_to_pct(r[6]) if has_util else None
                    kind = "ifname"
                elif eav:
                    rxu = txu = None
                    counter = str(r[3] or "")
                    if counter == RX_COUNTER:
                        rx, tx = r[4], None
                    elif counter == TX_COUNTER:
                        rx, tx = None, r[4]
                    else:
                        continue
                else:
                    rx, tx = r[3], r[4]
                    rxu = txu = None
                key = (me.lower(), mo.lower())
                prev = rows.get(key)
                if prev is None:
                    rows[key] = [rx, tx, rxu, txu, stamp, kind]
                elif stamp > prev[4]:
                    # 同一端口在两张表里都出现时取时间戳较新的那条（文本比较，
                    # 同表内时间格式一致；跨表格式不同时以字符串较大者为准）
                    rows[key] = [rx, tx, rxu, txu, stamp, kind]
                elif stamp == prev[4]:
                    # 同一采样时刻的 Receive / Send 是两行，必须合并而不是互相覆盖
                    for i, value in ((0, rx), (1, tx), (2, rxu), (3, txu)):
                        if value is not None:
                            prev[i] = value
    finally:
        conn.close()

    # 主流时刻：被最多网元采用的那个（`sampledAt` 不能用 max，见 docstring）
    latest = max(stamp_votes.items(), key=lambda kv: (kv[1], kv[0]))[0] if stamp_votes else None
    return {
        "rows": {k: (v[0], v[1], v[2], v[3], v[5]) for k, v in rows.items()},
        "sampledAt": latest,
        "tables": used,
        "rowCount": total,
    }


# ----------------------------------------------------------------------------
# 对外入口（被 ipran_topo_service._aggregate 调用）
# ----------------------------------------------------------------------------
def annotate_edges(edges: list, nodes: list, spec: layers.LayerSpec) -> dict:
    """给 `edges` 就地补 rxUtil / txUtil / utilPorts，返回要放进 `meta.traffic` 的片段。

    任何异常都只转成 warning —— 拓扑本身能出图，不能因为 KPI 库读不到就整层失败。
    """
    base = {"tables": [], "sampledAt": None, "rows": 0, "totalEdges": len(edges),
            "matchedEdges": 0, "totalPorts": 0, "matchedPorts": 0,
            "noBandwidthPorts": 0, "warnings": []}
    try:
        snap = read_snapshot()
    except Exception as exc:
        logger.warning("[TRAFFIC] 读取端口 KPI 失败: %s", exc)
        base["warnings"].append(f"traffic_no_data: 读取 {DB_PATH.name} 失败：{exc}")
        return base

    base.update({"tables": snap["tables"], "sampledAt": snap["sampledAt"], "rows": snap["rowCount"]})
    if not snap["rows"]:
        base["warnings"].append("traffic_no_data: 没有可用的端口流量行（采集任务未跑或库为空）")
        return base

    node_names = {n.get("id"): n.get("name") or "" for n in nodes}
    stats = annotate(edges, node_names, snap["rows"], spec)
    base.update(stats)

    total = stats["totalEdges"]
    matched = stats["matchedEdges"]
    if matched == 0:
        base["warnings"].append(
            f"traffic_unmatched: KPI 采样 {snap['sampledAt']}，但本层 {total} 条链路没有一条匹配到端口流量")
    elif matched < total:
        pct = round(matched * 100 / max(1, total))
        base["warnings"].append(
            f"traffic_partial: 本层 {total} 条链路里 {matched} 条有流量数据（{pct}%），"
            f"其余端口当前未被 KPI 采集覆盖")
    if stats["noBandwidthPorts"]:
        base["warnings"].append(
            f"traffic_no_bandwidth: {stats['noBandwidthPorts']} 个已采到的端口无法从链路名解析速率（如 ETH 口），"
            f"利用率显示 N/A")
    logger.info("[TRAFFIC] layer=%s 边 %d/%d 端口 %d/%d 采样 %s",
                spec.key, matched, total, stats["matchedPorts"], stats["totalPorts"],
                snap["sampledAt"])
    return base
