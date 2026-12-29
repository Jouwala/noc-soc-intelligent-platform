# UME 拓扑服务（四层共用，ipran_topo_service.py）

> 页面：`?page=ipranTopo`　|　路由：`GET /api/ipran-topo/graph`、`GET /api/ipran-topo/layers`
> 真相源：`layers.py`（层清单与每层口径）+ `ipran_topo_service.py` 模块 docstring（聚合口径）。
> 本文是给人看的使用与排障说明。

## 1. 它做什么

一次请求完成「调 UME 8 次 + 1 次网管布局 → 折叠平行链路 → 分层 → 匹配站点坐标 → 汇总告警」，
把结果作为一张图的 `nodes` / `edges` / `meta` 返回。前端只负责布局与绘制，不再逐条查。

四层（IP RAN 光纤 / IP Core / Metro Ring / DWDM）**共用同一份聚合实现**，差别只有
`layers.py` 里的 lid 与口径配置。下表的实测值**只针对 ipran 层**，其余三层待
`probe_layers.py` 实测后校准（见第 7 节）。

| 项 | ipran 层实测值（2026-11-10） |
| --- | --- |
| 层内网元 | 93 |
| 层外设备 | 7（89MW01/02 微波、HQ-RAN-SW5960-1/2、ODC-M6000-8S-DCW1、HQ-M6K-8S_Plus_PS01/02） |
| 原始链路 | 167 |
| 折叠后唯一边 | 141（一对机框最多 10 条物理链路，折叠掉 11 对） |
| 分层 | 核心 4 / 汇聚 11 / 接入 78 |
| 站点坐标命中 | 77 / 93（74 精确 + 3 近似） |
| 带 critical 告警网元 | 74 / 93（80%） |
| 一次聚合耗时 | 0.6~3.0s（会话热时 0.6s） |

## 2. 数据源与鉴权

- UME：`https://10.100.2.99:28001`（自签 TLS）。四层端点序列完全一致，只有 `lid` 不同：

| layer key | 层 | lid | 抓包留档 | 口径状态 |
| --- | --- | --- | --- | --- |
| `ipran` | IP RAN 光纤 | `1293626099480711168` | `url_ipran_fiber.txt` | 实测（第 1 节的数值） |
| `ipcore` | IP Core | `1306074142901587968` | `url_ipcore.txt` | 按抓包 moc 推断的默认 |
| `metro` | Metro Ring | `1377433011116101632` | `url_metro_ring.txt` | 按抓包 moc 推断的默认 |
| `dwdm` | DWDM | `1295386822405836800` | `url_dwdm.txt` | 按抓包 moc 推断的默认 |

  前端只传 layer key，**不接受任意 lid**，映射在 `layers.LAYERS` 白名单里；
  分层 / 站名清洗 / 带宽解析按层配置在 `layers.py`，聚合逻辑里不堆 if-else。
  除 ipran 外三层的口径都是合理默认，待探层校准（第 7 节）。

  四层取数量级（2026-12-05 实测，`build_graph` 直连 UME）：

  | 层 | 网元 | 层外 | 原始链路 | 折叠后边 |
  | --- | --- | --- | --- | --- |
  | ipran | 94 | 7 | 170 | 144 |
  | ipcore | 70 | 3 | 220 | 126 |
  | metro | 10 | 36 | 73 | 51 |
  | dwdm | 10 | 0 | 498 | 23 |

- 网管人工布局：`GET /api/topo/v1/layer/global-topo-layout/{lid}`，返回
  `{scale, translateX, translateY, <节点 lid>: {x, y}}`。服务层按 `x*scale+translateX`
  （y 同理）换算，并用 children 的 `lid → id` 映射挂到 `nodes[].nms`；该请求单独缓存
  600 秒，缺失时只把 `meta.nms.available` 置 false，不影响取数。层外设备在布局里没有
  条目，用邻居坐标均值兜底并给节点标 `nmsFallback`（前端悬停会说明是估算位置）。
- 鉴权复用 `backend/services/ipran/ipran_ume_kpi_service.py::UmeSessionClient`，凭据组 `ipran_ume`。
- 站点坐标取 PG/SQLite 的 `kml_mw_links`（`kind='site'`）。它是
  `frontend/public/mw_ume_orange_links.geojson` 的源表，由
  `backend/services/mw_ume/mw_links_store.py` 从 KML 写入。

两个实测坑（改动前务必知道）：

1. `forgerydefense` 请求头**不带 `-28001` 后缀**，带后缀一律 403。
2. 共享会话探活**不能打 `LOGIN_PORTAL`**（那里恒 200，会得到假绿），必须打真实业务端点。
3. `POST /api/fm-active/v1/north/statistic/links` 的 `links` 数组**一次最多 200 条**，
   超出返回 499（`The number of links can not be greater than 200`）。IP Core（220 条）
   与 DWDM（498 条）都会超限，而这一步失败会让**整层取数失败、页面空图**。
   `_link_alarms()` 因此按 200 分片再按 `link` 字段拼回单次调用的形状；
   ≤200 条仍走单次请求，IP RAN 层的请求与改造前一致。分片结果的完整性已在
   IP RAN 上对过「单次 vs 73 条/批」逐行相同（170/170），IP Core 220 条为 200+20 两批。

同目录的 `url_*.txt`（fiber / dwdm / ipcore / metro_ring）是取数方法的一手抓包留档，
**含有效会话 cookie，已由 `.gitignore` 挡在版本库外**（AGENTS.md 四.2）；修改取数逻辑时照着它核对接口与参数，不要把它复制进任何文档或代码。

## 3. 缓存与刷新

- 进程内缓存 `CACHE_TTL_SEC = 120` 秒，**按 layer 分槽**（切页签不会串数据）；
  四层共用一把 `_fetch_lock` 串行化，避免连切页签时 4×8 次调用同时打向 NMS。
- `GET /api/ipran-topo/graph?layer=ipcore&refresh=1` 只清该层图缓存并重载共用的
  站点坐标缓存；不带 layer 时默认 `ipran`，现有页面与旧调用方式行为不变。
- 上游取数失败时**回退上一版成功数据**，并在 `meta.stale = true` +
  `meta.warnings` 里显式标注 —— 界面必须把它显示出来，不能当新鲜数据看。
- KML 重新上传后站点坐标会变：`refresh=1` 即可，无需重启后端。

## 4. 返回结构

```jsonc
{
  "nodes": [{
    "id": "…", "name": "M6K_2S16_Chocolate_City_UPE99", "site": "Chocolate City",
    "tier": 1,            // 0 层外 / 1 核心 / 2 汇聚 / 3 接入
    "model": "M6000-2S16", "ip": "10.16.1.x",
    "up": 1,              // connectionState == 1
    "crit": 1, "major": 2, "minor": 1, "warn": 0,
    "sev": "crit",        // 最高级告警，仅用于徽标与排行，不做节点填色
    "lat": 6.31, "lon": -10.8,    // 未命中为 null
    "geo": "exact",       // exact / fuzzy / miss / ext
    "geoName": "…",       // 命中的库内站名（fuzzy 时用于人工核对）
    "nms": [941.4, 396.1],// 网管人工布局坐标（无布局/层外设备可能为 null 或邻居兜底）
    "nmsFallback": true,  // 仅层外设备兜底时出现
    "deg": 4              // 端口级度数（折叠前）
  }],
  "edges": [{
    "s": "nodeId", "t": "nodeId",
    "n": 3,               // 该对机框折叠了几条物理链路
    "gb": 100,            // 组内最小端口速率（GB）；解析不出为 null
    "down": 0,            // 组内 down 的链路条数
    "crit": 0, "major": 0,// 组内链路告警合计
    "ports": ["…"],       // 全部物理链路名（不再截断），供悬停与 Link details 明细
    // 以下三项只有 ?traffic=1 的响应才有（见第 5b 节）
    "rxUtil": 12.38,      // 宿→源方向利用率（%）；无数据为 null
    "txUtil": 2.71,       // 源→宿方向利用率（%）
    "utilPorts": [{ "port": "…-10GE:2", "me": "9000-8EA_SPE02", "side": "src",
                    "gb": 10, "rx": 12.38, "tx": 2.71 }],   // 命中的物理链路明细，全部返回
    // 以下三项只有 ?optical=1 的响应才有（见第 5d 节）
    "rxDbm": -8.3,        // 该边最差一端的收光（dBm）；无数据为 null
    "lossDb": 12.4,       // 各物理链路「本端发光 − 对端收光」的最大值（dB）
    "opticalPorts": [{ "port": "…-10GE:2", "me": "9000-8EA_SPE02", "side": "src",
                       "peerPort": "…", "peerMe": "…",
                       "outDbm": -3.4, "inDbm": -9.8, "minInDbm": -13.2,
                       "peerInDbm": -9.8, "lossDb": 6.4,
                       "linkName": "…", "designDb": 42.2 }]    // 每条物理链路两端各一行，全部返回（含反向推断行）；linkName 是本行所属 UME 链路名；designDb 只有 DWDM 有设计值的链路才有（缺省 = N/A）
  }],
  "meta": {
    "layer": "ipran", "layerName": "IP RAN 光纤",
    "fetchedAt": "2026-11-10T02:11:00+00:00", "elapsedSec": 2.31, "cached": false,
    "ne": 93, "ext": 7, "rawLinks": 167, "foldedLinks": 141,
    "tierCounts": {"0": 7, "1": 4, "2": 11, "3": 78},
    "geo": {"exact": 74, "fuzzy": 3, "miss": 16, "ext": 7},
    "geoMissSites": ["…"], "geoFuzzyPairs": [{"site": "Goodride", "matched": "Goodridge"}],
    "critNe": 75,
    "warnings": ["alarm_saturated: …", "geo_miss: …", "geo_fuzzy: …"],
    "nms": {"available": true, "count": 70, "fallback": 3},  // 网管布局可用性与覆盖数
    // 只有 ?traffic=1 时有
    "traffic": {"sampledAt": "2026-11-19T10:30:00+00:00", "tables": ["…"], "rows": 1290,
                 "totalEdges": 141, "matchedEdges": 50, "totalPorts": 167,
                 "matchedPorts": 70, "noBandwidthPorts": 0},
    // 只有 ?optical=1 时有
    "optical": {"table": "IPRAN_OPTICAL_me_1day", "source": "ume",
                 "sampledAt": "2026-12-06 00:00:00",
                 "rows": 7029, "meCount": 93, "totalEdges": 144, "matchedEdges": 138,
                 "totalLinks": 171, "matchedLinks": 157, "totalPorts": 314, "matchedPorts": 287}
  }
}
```

`warnings` 的三种前缀：`alarm_saturated`（告警饱和，颜色失去区分度）、
`geo_miss`（站点无坐标）、`geo_fuzzy`（近似匹配需人工确认）、
`upstream_unreachable`（回退到上次成功数据）。
带 `?traffic=1` 时还会追加四种 `traffic_*` 前缀：`traffic_no_data`（KPI 库读不到 / 为空）、
`traffic_unmatched`（本层一条都没匹配上）、`traffic_partial`（只覆盖一部分链路）、
`traffic_no_bandwidth`（采到了流量但端口速率解析不出）；前端的处理是把它们换成
中英双语常驻提示（口径类说明走收起的说明条，这几条属于「这次算不全」所以常驻）。
带 `?optical=1` 时追加四种 `optical_*` 前缀，语义同上：`optical_no_data`（表空/没导入）、
`optical_unreadable`（表不存在或库不可用）、`optical_unmatched`（本层一条都没匹配上）、
`optical_partial`（只覆盖一部分链路）。

## 5. 口径要点（都有实测依据，勿凭直觉改）

> 以下是**通用聚合口径**（四层一致，数值来自 ipran 层实测）；分层 / 站名清洗 /
> 带宽解析的**按层差异**在 `layers.py`，不在本节。

- **折叠取最小端口速率**：一对机框之间有 9 条、10 条链路时，看的是「还剩多少条最窄的」，
  取最大值会虚报容量。
- **端口速率从链路名解析**，不用 UME 的 `rate` 字段 —— 那是枚举码，含义未获确认。
- **模糊匹配带数字守卫**：`12th Street` 与 `18th Street` 相似度 0.94，但这是两条街。
- **告警不做节点填色**：80% 的网元带 critical 告警，填色等于全红。
- **层外设备必须保留**：89MW02 的度达 10，丢了对端会让核心节点看起来孤立。
- **层外设备名从 UME 取**，不从链路名切分（设备名含下划线、板卡名也用 `-`，切分必错）。

## 5b. 流量负载（`?traffic=1`，2026-11-19 新增）

给拓扑边补上「这条链路现在跑多少」的利用率，供前端 Weathermap 模式上色。
仅当请求带 `traffic=1` 时计算：额外读全部端口 KPI 表（当前 9 张），实测 ~1.9s；
**单独占一个缓存槽**（`<layer>|traffic`），不带这个参数的响应与改动前逐字段一致。
口径真相源是 `topo_traffic.py` 模块 docstring，这里只列结论与排障。

- **数据源**：`ipran_kpi_sync` 写的端口 KPI 表（表名取
  `ipran_ume_kpi_service.IPRAN_KPI_QUERY_CONFIGS[*].table_name`，不另抄一份）。
  每张表取**每个网元各自最新的 `Begin Time`**（`GROUP BY "ME"` 取各自 MAX，实测
  9 张合计 ~1.9s，不扫历史）。**不能取全表 `MAX("Begin Time")`**：UME 侧个别网元
  的时钟比其它网元快 8 小时（IP RAN 整层表的 `6120HS_SKD_COW`、Gbarnga 表的 BU），
  全表 MAX 会落到那个超前的时刻上，而其它 90 多个网元那时还没有数据 —— 实测
  689,396 行里全表 MAX 只有 56 行/1 个网元，覆盖率会从 138/144 塌到个位数。
  库里实测有三种结构，都要认：宽表（`Receive/Send Traffic Rate(Mbps)` 两列）、
  EAV（`Counter` + `Counter Value`）、以及 2026-12-08 新增的交换机 PM 表
  （`Rx/Tx Rate(bits/s)` + `Rx/Tx Utilization(%)` 四列，速率 /1e6 转 Mbps、
  利用率是 0~1 小数×100）。
- **匹配**：`(网元名, 端口名)` 大小写不敏感精确匹配。链路名
  `A设备-端口_B设备-端口` 的设备名自带下划线、板卡名自带减号，**不能按分隔符切**，
  而是用这条边两端已知的网元名卡首尾取出端口（`topo_traffic.parse_link_ports`）。
  不做近似匹配。`-SubPort:N` 行一律跳过（与端口行重复）。
  交换机 PM 表的 `Measure Object` 是 **ifName**（`gei-0/1/1/24`），与拓扑标签
  （`SUB-5950-36TM-E[0-0-1-1]-GE:24`）按**数字结构键**对齐：ifName 的
  `rack/slot/subslot/port` 必须与标签方括号第 1/3/4 位和冒号后的端口号逐位相等
  （SmartGroup 单独按 `smartgroupN`）；同一台设备若有两个 ifName 落到同一个键就
  两个都不用（`_ifname_index`），宁可 N/A 也不贴错端口。
- **方向**：`txUtil` = 源设备该端口的 `Send`（源→宿），`rxUtil` = 同一端口的 `Receive`
  （宿→源）。源侧没采到时退到宿侧并把两个方向**对调**，`utilPorts[].side` 标明用的是
  哪一端（`src`/`dst`）。
- **换算**：交换机表的行里 UME 已经给了利用率（分母是接口真实带宽），**优先用
  UME 的值** —— `ETH:` 这类链路名解析不出速率的端口因此也有数；其余表按
  `Mbps ÷ (端口速率 × 1000) × 100` 现算，保留两位小数，端口速率从链路名解析，
  解析不出就**不给数字**（计入 `noBandwidthPorts`）—— 界面显示 N/A，不是 0。
- **折叠边**：组内取**最大**利用率（与带宽取最小同一取向：让最先拥塞的那条浮现）。
- **实测覆盖（2026-12-08 生产 PG + 生产 UME 拓扑）**：ipran 层
  **138/144 条边、165/171 个端口**（2026-12-07 整层采集上线后的实测值）；metro
  45/51；ipcore 由 2026-12-08 新增的 `IPCORE_SWITCHES`（UME Interface 模板，
  18 种 ZXR10 型号、回看 2 小时、15 分钟粒度）提到 **115/126 条边、192/217 个端口**
  （改之前 6/126）。2026-12-29 做了两处补充：① 修复 UME 接口表 `Measure Object`
  带描述后缀（`gei-0/1/1/1 [to][...]`）时 ifName 认不出的问题，并还原
  Leaf-03/Leaf-04 链路名里 `Leaf-043` 的粘连；只修匹配时用现有交换机表实测
  114/126 → **119/126**（无既有边丢失、无歧义键）；② 接入 UME 模板
  `IPCORE-Routers_KPI_NEW`（`IPCORE_ROUTERS`，4 台 M6000-8S-Plus、回看 2 小时），
  再加 4 条路由器侧边到 **123/126**。剩下 3 条：`ODC-M6000-8S-DCW1↔ODC_SPE03`
  （ETH 口，模板和交换机表都无行）、`5960-4M-HC_1↔5960-52TM`（5960-52TM 无行、
  HC_1 无 SmartGroup 行）、`HQ_MSC2-5960QU-SR-Leaf-10↔HQ-9904S-Spine01`
  （Leaf-10 无 100GE:49 接口行）—— 页面底部常驻提示会写清覆盖数，不静默。
- **排障**：切到「按流量负载」后整张图都是灰虚线 → 看页面底部常驻的 `traffic_*` 提示，
  区分「KPI 库读不到」「采集没跑」「命名对不上」；`meta.traffic.sampledAt` 是数据时间
  （**取最多网元共享的那个时刻**，不是被超前网元顶出来的最大时刻），
  与 `meta.fetchedAt` 不是一回事（前者 15 分钟粒度，后者是本次取拓扑的时间）。
- **点链路按需取（2026-12-05）**：拓扑视图默认不带 `traffic=1`；用户点开某条链路时前端
  才补发一次带流量的请求（每层只自动试一次，后端 `<layer>|traffic` 缓存命中后不再读库）。
  抽屉里先显示「正在加载端口流量…」，拿到后给出本层覆盖 `matchedEdges/totalEdges`、
  采样时刻和 `utilPorts` 明细（取数端 / 带宽 / 收发利用率）。本层没有匹配时明确写
  「采集未覆盖，显示 N/A（不是 0%）」，不静默。实现见 `pages/IpranTopo.tsx` 的
  `selectedEdge` effect 与 `ipranTopo/TopologyDetails.tsx`。
- **下钻趋势（`GET /api/ipran-topo/link-trend`，2026-12-07 新增）**：抽屉里的面积图。参数 `layer` + `s`/`t`（两端网元名）+ `ports`（该边的物理链路名，前端从 `edges[].ports` 带过来） + `hours`（默认 24，上限 168）。口径真相源 `topo_trend.py`，与图上当前值**同源**：同 `parse_link_ports` / `speed_gb` / 折叠边取组内最大，所以曲线最右一点 = 抽屉里那行利用率。两点容易踩：① **端口要两端都收**，很多链路只有宿端那台在采（如 `89MW02 ↔ 9000-8EA_SPE02`），只留「源端能解析速率」的那一端会把趋势挑成空的；② 时间窗用 `now ± hours` 而不是表的`MAX("Begin Time")` —— 个别网元时钟快 8 小时，拿表 MAX 当终点会让窗口整体后移、右端出现未来时刻。空结果返回 `warnings`（`trend_no_ports` / `trend_no_data`），界面据此说「无数据」，不画 0 线。

- **DWDM 设计值校验（`GET /api/ipran-topo/dwdm-attenuation`，2026-12-08 新增）**：回答「实测 Loss dB 是否正常」，口径真相源 `dwdm_design.py`。设计值来自 OSS《Optical Attenuation Report》的 Design Value 列，用 `python -m backend.services.ipran_topo.dwdm_design <xlsx>` 固化成 `dwdm_design_values.json`（**14 条跨站链路 × 2 个方向**；同一 Link Name 两个方向共用设计值，冲突时生成器报错，不在读端猜）。规则：实测衰耗（本端发光 − 对端收光）**≤ 设计值 = 正常，> 设计值 = 超设计**；没有实测值记 `noData`（不是 0 dB），`abnormal = high + noData`。**只判有设计值的 14 条跨站链路** —— 拓扑 23 条折叠边里的站内 self-loop 没有设计值，不参与（所以卡面不能写 23）。匹配优先走板卡对（`Kakata-EONA...` 拼出来与报表 Source/Sink Board 精确对齐），两行都配不上时只有**站点对唯一**的链路才退到「同一对站点之间的实测值」并标 `match=span`；ODC↔Orange 这类同一站点对的并行链路（设计值 40/32 dB）必须靠板卡对区分，**不能按站点合并**。结果挂在 `?layer=dwdm&optical=1` 的 `meta.optical.design`，拓扑页右栏摘要卡/明细抽屉与门户「关键服务监控 · DWDM」卡读同一份。`dwdm_design.attenuation()` 缓存 15 分钟且**以库里最新快照时刻为准**：`dwdm_optical_sync` 刚写入新快照时强制重建一次（最多 4 次 UME 拓扑取数/小时），否则门户卡要等一整个缓存周期才追上页面。配置缺失/损坏时摘要带 `error` + `optical_design_unreadable` 警告，界面显示「无法判定」，不显示成 0 条/全部正常。**Link details 逐行设计值（2026-12-15 新增）**：`topo_optical.annotate` 给每条 `opticalPorts` 行写 `linkName`（推断的反向行沿用触发它的原链路），`annotate_edges` 在 DWDM 算完摘要后调 `dwdm_design.attach_design_to_rows(edges, summary)`，按该字段把 `links[].designDb` 贴到同一 Link Name 的所有行（两个方向共用、并行链路互不串值）。没有设计值的行不写 `designDb`，Link details 表格的「设计值 dB」列显示 N/A，不拿 0 dB 冒充。

## 5c. 把一层纳入端口流量采集（2026-12-05）

`topo_traffic` 不猜数据源：表清单来自 `ipran_ume_kpi_service.IPRAN_KPI_QUERY_CONFIGS`
的 `table_name`。所以「让某层能看流量」= 往 `ipran_kpi_config.json` 的 `query_configs`
加一条**端口级**查询，再等一次 `ipran_kpi_sync` 写库。

在项目 Python 环境下（`apps/my_app`，只读 UME，不建查询）：

    # 1) 生成条目：用该层 children 的 (id, moc) 直接拼 uilocations
    python -m backend.services.ipran_topo.port_kpi_config --layer ipcore --out TMP/_ipcore_kpi.json

    # 2) 先让 UME 确认条件可接受（创建一条探针查询后立即删除；exit 0 = 接受）
    python -m backend.services.ipran_topo.port_kpi_config --layer ipcore --check

    # 3) 合并进配置（自动备份成 *.bak_<时间>_port_kpi；worker 重载/重启后生效）
    python -m backend.services.ipran_topo.port_kpi_config --layer ipcore \
        --merge backend/services/ipran_kpi_config.json

配置形状与已验证的 `Metro_ring` 一致：`filterlayer=me`、`grouplayer=me,bnctp`、
`gr=900`、`motid=BNCTN.PMP`、`items=C019901990,C019911991`、`uilocations` 每个网元一项
（`id` 是 children 的 UUID、`moc` 是 `bn.me.<型号>`、`model=wlme`），`table_name`
如 `IPCORE_ALL_me_15mins`。**注意**：条目里的 `items`/`itemsposition` 写逗号串
（与文件里其它条目一致，导入时由 `normalize_query_configs` 归一）；直接拼 payload
时必须先归一，否则 UME 报 `499 Json conversion failed`。

⚠ **不是所有 NE 类型都能采**（2026-12-05 实测 UME，IP Core 70 个网元）：

| NE 类型 | `BNCTN.PMP` 收发速率 | 说明 |
| --- | --- | --- |
| `bn.me.ZXR10.15K-M6000-8S-Plus` | 接受 | IP Core 4 台，涉及 27/126 条折叠边 |
| `bn.me.ZXCTN.15K-9000-8EA` | 接受 | 3 台（2 台已在 Metro_ring 表里） |
| `bn.me.ZXR10.5960X-56QU-HF` / `5960-56QU-HC` / `5950-36TM-E` / `9904S` / `8902E` / `5928E` / `5952G` 等交换机型号 | **拒绝** | 499 `Granularity is invalid`；换 60/300/600/900/1800/3600/86400 粒度都一样 |

交换机型号是**已知类型但当前网管不提供这组性能数据**（同为 2 段式的
`bn.me.ZXR10.5960`、`bn.me.ZXR10.FOO` 这类未知类型反而被忽略接受）。结论：
**IP Core 的「全部链路流量」不是改本项目的配置就能补齐的** —— 剩下 99 条边是
ZXR10 交换机端口，需要网管侧先为该类型开启性能采集（或另接 SNMP / 其它采集源），
之后再用 `port_kpi_config.py --types <新类型>` 生成并 `--check` 验证。

数据量参考：Metro 层 8 个网元、306 个 Measure Object → 每次采样 ~1150 行、4 个月
3.4 GB；IP Core 若按 70 个网元全量采，稳态约为其 9 倍。先确认 UME 查询耗时与
本机 PG 增长可接受，再长期开启。

## 5d. 光功率（`?optical=1`，2026-12-07 新增；同日改为 UME 自动采集）

给拓扑边补上「这条链路收到的光有多弱」，供前端「按收光功率」着色。
仅当请求带 `optical=1` 时计算，**单独占一个缓存槽**（`<layer>|optical`），不带这个
参数的响应与改动前逐字段一致。口径真相源是 `topo_optical.py` 模块 docstring。

**IP RAN 的数据源两条，按优先级**（`meta.optical.source` 会标出本次读的是哪条）：

| 优先级 | 表 | 谁写 | 说明 |
| --- | --- | --- | --- |
| 1 | `IPRAN_OPTICAL_me_1day` | `ipran_kpi_sync` 每小时 | UME 历史性能查询：配置 `IPRAN_OPTICAL`（1 天粒度、回看 48h、6 个计数器），`source="ume"` |
| 2 | `ipran_optical_power` | `optical_import` 人工导入 | OSS 报表兜底；自动采集表空/不可用时才读，`source="import"` 且页底常驻提示 |

自动采集由 `optical_kpi_config.py` 生成配置（**只读 UME**，`--check` 例外：建一条
探针查询后立即删除）：

    python -m backend.services.ipran_topo.optical_kpi_config            # 打印条目
    python -m backend.services.ipran_topo.optical_kpi_config --check    # 让 UME 确认条件可接受
    python -m backend.services.ipran_topo.optical_kpi_config \
        --merge backend/services/ipran_kpi_config.json                  # 先备份再合并，下一轮生效

条目落在 `ipran_kpi_config.json` 的 `query_configs`（`kind: "optical"`，
`table_name: IPRAN_OPTICAL_me_1day`）。**必须带 `kind: "optical"`**：`topo_traffic.kpi_tables()`
只认 `kind=traffic`（缺省即 traffic），否则流量叠加会把这张 1 天粒度的光功率表也当
端口速率表读一遍。实测 2026-12-07 首轮：94 网元 → 93 个有数据、14058 行（12-05/12-06
两天），查询+导出+写库 8.1s；**UME 只返回「已完成的那一天」**，所以页面看到的是上一
自然日的日均值，`sampledAt` 会标出来。

**读端口径**（`topo_optical.read_snapshot`）：

- **按每个网元各自最新的 `Begin Time`** 取（同 `topo_traffic` 的理由：个别网元时钟/
  时区超前，全表 MAX 会把其它网元整批丢掉）；`sampledAt` 报被最多网元采用的时刻。
- 两张表都是 EAV（`Begin Time / ME / Measure Object / Counter / Counter Value`），
  值可能是带前导 `\t` 的文本，读时 `float()`；只认 `Output/Input Optical Power` 日均值
  与 `Min Value of Input`（当日最差），其余 Max/Min 随行入库不上色。
- 自动采集表不存在/空 → 静默回退导入表并加 `optical_source_import` 警告；
  两张都空 → `optical_no_data` / `optical_unreadable` 警告，链路显示 N/A。

**口径**（改之前先读 `topo_optical.py`）：

1. 链路名两端各取 `(网元名, 端口名)`，与 `ME` / `Measure Object` 大小写不敏感精确匹配。
2. `rxDbm` = 该边所有物理链路、两端 `Input Optical Power(dBm)` **日均值的最小值**（最差一端）；
   折叠边取组内最差、不展开。
3. **只用日均值上色**；Max/Min 只进详情（当日最差收光）—— 瞬时 -40 dBm 抖动会把整图染红。
4. `lossDb` = 本端发光 − 对端收光（两方向各算、边取最大）；负值是端口配对/计数器口径
   问题，照实显示不截断。
5. 色阶阈值 -6/-10/-14/-18 dBm 在 `frontend/src/pages/ipranTopo/opticalScale.ts`，只改那一处。

**实测覆盖**：IP RAN 2026-12-06 数据 **138/144** 条边（287 个端口有收光 / 1474 个有发光）、
metro 45/51、ipcore 0/126；DWDM 2026-12-08 首轮 **19/23** 条边（36 个端口有值 / 10 个 ME）。
IP RAN 数据里的 93 个 ME 全是 IP RAN 网元，不含 ZXONE 9700 —— DWDM 由下面这条独立链路供数。

**DWDM 层（2026-12-08 新增）**：`dwdm_optical_sync` 每 15 分钟跑一次 UME **当前性能**
保存查询（`DWDM-Power-KPI`，`QUERY_ID` 在 `dwdm_power.py`），把 ZXONE 9700 的
`Output Optical Power (dBm)` / `Input Optical Power(dBm)` 写成 EAV 表
`DWDM_OPTICAL_me_15mins`。与 IP RAN 的差别：

- 保存查询选好了 10 个网元的 28 块板卡 / 32 个位置，但**每个跨站 span 只选了一个方向**；
  采集端按「同 ME 同 shelf、slot±2」把伙伴板卡一起查（92 个位置 → 441 行），
  只留 `OTS_TTP` / `OMS_TTP` 线路端口（约 85 行）入库。网管侧改查询后下一轮自动跟随，
  删掉/改名则任务失败（0 行不静默当成功）。
- **反向方向是读端推断的**：UME 逻辑拓扑每 span 只登记一条单向链路。`topo_optical` 在
  同 ME 同 shelf 上找伙伴板卡的 `OTS_TTP_So`（源）和 `OTS_TTP_Si`（宿），配成反向方向，
  明细行标 `inferred: true`，界面显示「反向（推断）」。同一站点对有多条并行 span 时
  配对可能不唯一，不要把推断行当 UME 拓扑事实。
- `gr=900`，返回的是**本 15 分钟区间进行中**的平均值（`Gone Time` 是区间内已过秒数），
  所以同一端口相隔一分钟的值会小幅变化；`Begin Time` 记本机采集时刻，不是区间起点。
- 带 `(Incomplete)` 的值原样入库，读端按无数据跳过（不能当 -60 dBm，会把还在采的端口染成最差一级）。
- `topo_optical.read_snapshot("dwdm")` 只读这张表，**没有人工导入兜底**；表空/不可用返回
  `optical_unreadable` / `optical_no_data`。

**实测覆盖（2026-12-08 15:13，OTS/OMS 线路口径）**：DWDM **18/23** 条边有收光
（反向方向另计 `inferredLinks`，Gbarnga↔Sanniqueline 这类单向 span 会从 2 行变 4 行，
两方向都能看到）。表按 15 分钟 × 约 85 行增长（约 8 千行/天），当前**没有保留期清理**；
读端只取每个 ME 最新一次，需要腾空间时按 `Begin Time` 删旧行即可。

`IPRAN_OPTICAL_me_1day` 按天增长约 1.4 万行（一年约 500 万行），当前**没有保留期清理**；
读端永远只取每个 ME 最新一天，需要腾空间时按 `Begin Time` 定期删旧行即可（不要在采集
过程中删当前两天）。

**Link details 的设计值列**：`opticalPorts[]` 每行带 `linkName`（本行所属 UME 物理链路名）与 `designDb`（DWDM 有设计值的链路才有，按 Link Name 从 `meta.optical.design` 同一份配置贴上；同一链路两个方向共用，没有设计值的行缺省、界面显示 N/A）。判定规则与数据源仍在 `dwdm_design.py`，前端不重算判定：新响应直接显示行上的 `designDb`；前端产物先于后端重启生效或拿到旧图缓存响应（行上没有 `designDb`）时，`frontend/src/pages/ipranTopo/designValue.ts` 按后端已判定的 `design.links[].directions` 板卡对回查设计值（只查表，不猜站点对），仍查不到才显示 N/A。

## 6. 排障

| 症状 | 先看 |
| --- | --- |
| 页面全空 + 「上游取数失败」 | 后端日志 `[IPRAN-TOPO]` / `[LOGIN]`；凭据组 `ipran_ume` 是否有效（账号锁号 1440 分钟风险见 `05-security-and-credentials.md`） |
| 坐标大量为空（`geo_miss` 很多） | `kml_mw_links` 是否有 `kind='site'` 行；`refresh=1` 重载 |
| 结果一直是旧的 | `meta.fetchedAt` / `meta.cached`；改完代码要重启 7038 |
| 告警数全是 0 | `/api/fm-active/v1/north/statistic/me` 的 `maintainstatus=0` 参数是否被上游改动 |
| 新增三层节点全挤在同一条分带 | 当前 `tier_rules` 把整层判成同一级：跑第 7 节探层，按实测 moc 补规则 |
| 新增三层带宽全是 null / 站点坐标大量 miss | 链路名与设备命名跟 IP RAN 不同：按探层报告补 `speed_res` / `site_strip` |
| `/graph` 返回 400「未知拓扑层」 | `layer` 必须是 `layers.LAYERS` 的 key；先调 `/layers` 拿清单 |

## 7. 探层校准（新增三层上线前必做）

`layers.py` 除 ipran 外的口径是按抓包 moc 推断的默认，需在内网跑一次只读探层。
在 `Task/my_app` 下用**项目 Python 环境**（缺 requests / pandas 会明确报错）执行：

    python -m backend.services.ipran_topo.probe_layers --layer ipcore
    python -m backend.services.ipran_topo.probe_layers --out D:\tmp\topo_probe.json

脚本只读、不向 UME 写、不打印凭据、默认不落盘。报告给出每层真实 moc 分布、
网元/链路命名样例、当前口径下的 tier 分布与带宽解析命中率，并自动列出 `alerts`。
据此**只改 `layers.py`** 的 `tier_rules` / `site_strip` / `speed_res`，不要动聚合逻辑。
一次约 20~28 次上游调用，别频繁跑（UME 账号有锁号风险）；`--layer` 可只探一层。

改完后端代码**必须重启 7038**（uvicorn 无 reload 时不会热更；watchdog 会自动拉起）：
只杀 7038 的 uvicorn PID，不要用 `stop.bat`（会连 10 个 worker 一起停）。
