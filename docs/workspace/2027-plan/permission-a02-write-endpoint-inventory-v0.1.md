# 权限矩阵 A-02：其余写接口逐条分级台账 v0.1

> 基准日：2026-12-31（UTC）；对应权限矩阵 A-02。
> 范围：2026-12-30 AST 初筛出的 69 条未在装饰器显式挂 `require_protected` 的写/动作路由（27 个 router 文件）。
> 本文只列接口、函数、分级与依据，不记录任何账号、口令、Token 或业务敏感值。

## 一、分级口径

以下四类结论覆盖全部 69 条，每条都有明确归属：

| 结论 | 条数 | 处理 |
| --- | ---: | --- |
| 新增 `require_protected` | 13 | 本次在路由装饰器补 `dependencies=[Depends(require_protected)]` |
| 已有等效 `require_protected` | 2 | 函数签名已用 `Depends(require_protected)`，本次登记、不重复改接线 |
| 已有角色/参与人/管理员判权 | 23 | AP 业务流、网络拓扑、反馈处理、号码查询 ACL；已有独立校验，不重复叠加 |
| 普通业务操作/只读计算/个人数据 | 31 | 保留会话级；逐条写明为何不属于管理性写操作 |

分级原则：会修改全局配置、共享数据集/静态产物、关闭外部工单、发起真实电话/短信、删除共享归档、触发运营级同步或后台预热的接口，补 `require_protected`；读取数据、AI 计算、个人草稿/存档、受业务状态机与参与人约束的流程、缓存刷新和临时诊断会话，保留为已登录用户的正常业务操作。普通业务并不等于“没有权限校验”，它们仍受 `main.py` 会话中间件约束（远程未登录 401）。

## 二、本次新增保护（13 条）

全部已改为路由装饰器显式依赖 `require_protected`。远程未登录 401、viewer 403、admin/本机/token 过门禁由 `test_require_protected_a02.py` 锁定。

| 文件 | 方法 路径 | 函数 | 结论 | 理由 |
| --- | --- | --- | --- | --- |
| `ai_model_settings.py` | POST `/api/ai-model-settings/compare` | `compare_models` | 已补保护 | 设置页的模型对比测试，使用服务端配置的模型端点/凭据并消耗调用配额，属管理配置动作 |
| `analysis.py` | DELETE `/api/analysis/{analysis_id}` | `delete_analysis` | 已补保护 | `analysis_archive` 是共享归档且无用户归属，任意登录者可删除他人分析记录；删除属管理性清理 |
| `eflow_qa.py` | POST `/api/eflow-qa/wo-close/submit` | `wo_close_submit` | 已补保护 | 批量关闭 eFlow 工单，会改变外部工单状态；预检 `/wo-close/check` 仍保留只读 |
| `incident_overview.py` | POST `/api/incident-overview/assistant/call` | `assistant_call` | 已补保护 | 可调用真实电话服务外呼，属于对外通信副作用 |
| `incident_overview.py` | POST `/api/incident-overview/assistant/sms` | `assistant_sms` | 已补保护 | 可调用真实短信服务发送消息，属于对外通信副作用 |
| `mw_links.py` | POST `/api/mw-links/import` | `import_kml` | 已补保护 | 上传 KML 会全量替换共享 `kml_mw_links` 表，属全局数据导入 |
| `mw_links.py` | POST `/api/mw-links/rebuild` | `rebuild` | 已补保护 | 重建并写入 GeoJSON 静态回退产物，影响所有使用方的共享展示数据 |
| `realtime_proxy.py` | POST `/api/realtime-proxy/start` | `start_proxy` | 已补保护 | 拉起服务端实时代理进程，属运行进程控制 |
| `realtime_proxy.py` | POST `/api/realtime-proxy/stop` | `stop_proxy` | 已补保护 | 关闭服务端实时代理进程，属运行进程控制 |
| `tables.py` | POST `/api/tables/import` | `import_excel_to_table` | 已补保护 | 建表/覆盖导入用户命名表，可改变数据库结构并覆盖业务数据 |
| `tt_exclude.py` | POST `/api/tables/import-exclude` | `import_exclude_list` | 已补保护 | 全量替换 NUR 排除名单，直接改变全局 KPI 口径 |
| `ume_in_kpi.py` | POST `/api/ume-in/sync` | `sync` | 已补保护 | 立即抓取 UME 数据并写入主库，属运营级同步触发 |
| `native_boards.py` | POST `/api/native-boards/_cache/prewarm` | `cache_prewarm` | 已补保护 | 手动触发全部原生看板后台预热，属后台运营触发；前端无此调用依赖 |

## 三、已有等效保护或独立判权（25 条）

这些路由不重复叠加 `require_protected`，因为它们已经在校验点做了等价或更细的权限判断。注意“未挂装饰器”不等于“viewer 可调用”。

| 文件 | 方法 路径 | 函数 | 结论 | 依据 |
| --- | --- | --- | --- | --- |
| `cmdb_site_update.py` | POST `/api/cmdb-site-update/generate` | `cmdb_site_update_generate` | 已有等效保护 | 函数签名 `_=Depends(require_protected)`；本次仅在台账登记，不改装饰器 |
| `cmdb_site_update.py` | POST `/api/cmdb-site-update/writeback/apply` | `writeback_apply` | 已有等效保护 | 函数签名 `_=Depends(require_protected)`，且需预览令牌 + `confirm=true` |
| `ap.py` | POST `/api/ap` | `ap_create` | 已有业务判权 | `_ctx` 计算 `can_manage`；创建仅 admin 或 AP Manager，审核人不得等于执行人 |
| `ap.py` | PUT `/api/ap/{ap_id}` | `ap_edit` | 已有业务判权 | `_require_view` / `_require_act` 按角色与参与人校验，受 AP 状态机约束 |
| `ap.py` | POST `/api/ap/{ap_id}/dispatch` | `ap_dispatch` | 已有业务判权 | `_require_act` 校验下发权限，且必须已有执行人 |
| `ap.py` | POST `/api/ap/{ap_id}/accept` | `ap_accept` | 已有业务判权 | `_require_act` 校验执行人接收权限 |
| `ap.py` | POST `/api/ap/{ap_id}/start` | `ap_start` | 已有业务判权 | `_require_act` 校验执行人开工权限 |
| `ap.py` | POST `/api/ap/{ap_id}/progress` | `ap_progress` | 已有业务判权 | `_require_act` 校验执行人进展更新权限 |
| `ap.py` | POST `/api/ap/{ap_id}/submit` | `ap_submit` | 已有业务判权 | `_require_act` 校验执行人提交权限 |
| `ap.py` | POST `/api/ap/{ap_id}/approve` | `ap_approve` | 已有业务判权 | `_require_act` 校验审核人权限，并写入审核留痕 |
| `ap.py` | POST `/api/ap/{ap_id}/reject` | `ap_reject` | 已有业务判权 | `_require_act` 校验审核人权限；退回必须填写原因 |
| `ap.py` | POST `/api/ap/{ap_id}/cancel` | `ap_cancel` | 已有业务判权 | `_require_act` 校验取消权限，并受状态机约束 |
| `ap.py` | POST `/api/ap/{ap_id}/attachments` | `ap_upload` | 已有业务判权 | `_require_act` 校验参与人上传权限，附件属该 AP 业务记录 |
| `network_topology.py` | PUT `/api/network-topology/layout` | `network_topology_update_layout` | 已有管理员判权 | 函数内 `_require_admin(request)` |
| `network_topology.py` | PUT `/api/network-topology/mappings` | `network_topology_update_mappings` | 已有管理员判权 | 函数内 `_require_admin(request)` |
| `network_topology.py` | POST `/api/network-topology/nodes` | `network_topology_create_node` | 已有管理员判权 | 函数内 `_require_admin(request)` |
| `network_topology.py` | DELETE `/api/network-topology/nodes/{node_id}` | `network_topology_delete_node` | 已有管理员判权 | 函数内 `_require_admin(request)` |
| `network_topology.py` | POST `/api/network-topology/links` | `network_topology_create_link` | 已有管理员判权 | 函数内 `_require_admin(request)` |
| `network_topology.py` | DELETE `/api/network-topology/links/{link_id}` | `network_topology_delete_link` | 已有管理员判权 | 函数内 `_require_admin(request)` |
| `network_topology.py` | POST `/api/network-topology/links/{link_id}/direction` | `network_topology_swap_direction` | 已有管理员判权 | 函数内 `_require_admin(request)` |
| `network_topology.py` | PUT `/api/network-topology/links/{link_id}/bend` | `network_topology_set_bend` | 已有管理员判权 | 函数内 `_require_admin(request)` |
| `network_topology.py` | POST `/api/network-topology/nodes/{node_id}/aliases` | `network_topology_add_alias` | 已有管理员判权 | 函数内 `_require_admin(request)` |
| `feedback.py` | PUT `/api/feedback/{fid}` | `update_feedback` | 已有管理员判权 | 函数内 `_require_admin`；普通用户改状态/处理人/备注为 403 |
| `feedback.py` | DELETE `/api/feedback/{fid}` | `delete_feedback` | 已有管理员判权 | 函数内 `_require_admin`；普通用户删除为 403 |
| `phone_query_acl.py` | PUT `/api/phone-query-acl` | `update_phone_query_acl` | 已有管理员判权 | `_can_edit(request)`：特权身份或门户 `role=admin`；否则 403 |

## 四、普通业务操作/只读计算/个人数据（31 条）

这些路由保留会话级访问。每条的保留理由均按代码实际行为核对，不以“POST 就是写”一概而论。

| 文件 | 方法 路径 | 函数 | 结论 | 理由 |
| --- | --- | --- | --- | --- |
| `alerts_v2.py` | POST `/api/alerts-v2/triage` | `triage_alerts` | 普通业务 | 本地 ACK/RESOLVED 人工处置，记录当前登录人为 `actor`，不回写上游；属 NOC 值班业务 |
| `analysis.py` | POST `/api/analysis` | `create_analysis` | 普通业务 | 读取指定表生成分析归档；创建分析是业务操作，删除归档已单列补保护 |
| `data_agent.py` | POST `/api/data-agent/ask` | `ask` | 只读计算 | 自然语言转只读 SQL 并返回结果，不修改业务数据 |
| `data_agent.py` | POST `/api/data-agent/attribute` | `attribute` | 只读计算 | 告警归因的客观统计 + AI 解读，不落库 |
| `eflow_flow.py` | POST `/api/eflow-flow/simulate` | `flow_simulate` | 只读计算 | 按给定条件模拟规则，不查询具体单、不写库 |
| `eflow_qa.py` | POST `/api/eflow-qa/tt-batch-check` | `tt_batch_check` | 只读计算 | 批量 TT 级别核查，只读、不落库、不写文件 |
| `eflow_qa.py` | POST `/api/eflow-qa/_tt_postmortem_export_md/{tt_no}` | `tt_postmortem_export_md` | 只读计算 | 实时生成复盘 Markdown 并返回，供下载/归档；不落盘 |
| `eflow_qa.py` | POST `/api/eflow-qa/wo-close/check` | `wo_close_check` | 只读计算 | 批量只读预检，不提交关闭；真正提交已单列补保护 |
| `feedback.py` | POST `/api/feedback` | `create_feedback` | 普通业务 | 普通用户按设计可提交，提交人取当前会话；处理/删除已由管理员判权 |
| `gis.py` | POST `/api/gis/realtime/rca-narrative` | `post_realtime_rca_narrative` | 只读计算 | 生成实时 RCA 叙述，不改变业务数据 |
| `incident_overview.py` | POST `/api/incident-overview/ai/analyze` | `ai_analyze` | 只读计算 | 对当前事件数据做 AI 分析；不发起电话/短信、不写业务表 |
| `incident_overview.py` | POST `/api/incident-overview/ai/{provider}` | `ai_provider` | 只读计算 | 兼容各 AI 提供商的分析调用，入参可带调用方 API key；不写业务表 |
| `ip_trace.py` | POST `/api/ip-trace/trace` | `trace` | 普通业务 | 交互式 IP 路径诊断，按会话启动，属 NOC 排障；不修改配置或持久业务数据 |
| `ip_trace.py` | POST `/api/ip-trace/stop` | `stop` | 普通业务 | 停止本次诊断会话，属同一排障流程 |
| `ip_trace.py` | POST `/api/ip-trace/analyze` | `analyze` | 只读计算 | 对本次追踪结果做 AI 分析，只读 |
| `ipt_power.py` | POST `/api/ipt-power/refresh` | `refresh_site` | 普通业务 | 页面“立即刷新”：实时查询 IPT 并落一条快照，属取数业务，不改配置、不删数据 |
| `portal_qa.py` | POST `/api/portal-qa/ask` | `qa_ask` | 只读计算 | 门户问答助手；服务端按会话填当前用户/特权标记，用于号码查询范围判定 |
| `portal_qa.py` | POST `/api/portal-qa/session/clear` | `qa_clear` | 普通业务 | 仅清当前页面的多轮问答上下文 |
| `portals.py` | POST `/api/portals/login` | `login_portal` | 普通业务 | 为用户打开已配置门户的服务端登录会话，是门户访问流程；不修改配置或账号数据 |
| `portals.py` | POST `/api/portals/client-login/ticket` | `create_client_login_ticket` | 普通业务 | 为直连门户签发短时一次性登录票据，供受管扩展换会话计划 |
| `portals.py` | POST `/api/portals/client-login/consume` | `consume_client_login_ticket` | 普通业务 | 消费一次性票据换会话写入计划，不返回账号口令 |
| `portals.py` | POST `/api/portals/close` | `close_portal` | 普通业务 | 关闭已打开的门户会话，属门户访问流程；不删除配置或账号数据 |
| `site_kpi_rt.py` | POST `/api/site-kpi-rt/query` | `query` | 只读计算 | 启动站点实时 KPI 异步取数，结果仅进程内缓存、不落库 |
| `site_kpi_rt.py` | POST `/api/site-kpi-rt/cache/clear` | `cache_clear` | 普通业务 | 仅清进程内缓存，不涉及任何持久化数据 |
| `tables.py` | POST `/api/tables/view-templates` | `save_view_template` | 普通业务 | 保存列显示模板，仅影响表格列可见性，不属于业务数据或权限配置 |
| `tables.py` | DELETE `/api/tables/view-templates` | `delete_view_template` | 普通业务 | 删除列显示模板，同上；如未来要求模板按用户/管理员归属，另立数据权限设计 |
| `ume_in_screen.py` | POST `/api/ume-in/screen/refresh` | `refresh` | 普通业务 | 仅清 UME 大屏进程内缓存，下次请求回源 |
| `vmax_diagnosis_override.py` | POST `/api/vmax-diagnosis/override` | `submit_override` | 个人数据 | 用户提交/更新本人的人工判定覆写，按 `username` 隔离并保留历史 |
| `vmax_diagnosis_override.py` | DELETE `/api/vmax-diagnosis/override/{override_id}` | `revoke_override` | 个人数据 | 仅允许软删本人记录，他人记录按 404 处理 |
| `vmax_xdr_records.py` | POST `/api/vmax-xdr-records/saved` | `save_record` | 个人数据 | 用户保存本人 XDR 记录，按 `username` 隔离，不从上游改数据 |
| `vmax_xdr_records.py` | DELETE `/api/vmax-xdr-records/saved/{record_id}` | `delete_saved` | 个人数据 | 仅允许删除本人存档，他人存档按 404 处理 |

## 五、验证与机器守卫

- 接线/分级守卫与行为测试：`apps/my_app/tests/test_require_protected_a02.py`（5 项，2026-12-31 本地通过）。其中静态检查要求：13 条新增保护均显式出现在装饰器；全量写路由中不带 `require_protected` 的集合必须与本文第三、四节的 54 个函数完全相等（新增未分级写接口或台账失效都会失败）。
- 行为检查：13 条新保护路由远程未登录 401、viewer 403、admin 会话过门禁后落到业务校验；测试中的外呼/写盘实现均已替换或使用会被业务拒绝的输入。
- A-01 原有 `test_require_protected_wiring.py` 继续覆盖凭据/任务/设置/收件人的 401、403、admin/local/token 判据。
- A-02 完成状态：代码与测试完成，待随 PR 合并、自动部署后生效；A-03（服务端数据边界）与 A-04（持久化操作审计）仍需单独立项，不在本台账内假称完成。

## 六、已知边界与后续

- 普通业务接口仍只有“已登录”一档，没有团队/看板数据隔离；这属于 A-03，不在本次用 `require_protected` 混同处理。
- 共享列模板、共享分析归档、服务端门户会话目前没有按用户归属。分析归档的删除已改为管理员保护；若业务要求列模板或门户会话也按用户隔离，应单独立项设计归属与界面，而不是把前端隐藏当边界。
- 操作审计（谁在何时调用敏感写接口）仍不完整；本次只补授权，不新增审计表，A-04 继续跟踪。
