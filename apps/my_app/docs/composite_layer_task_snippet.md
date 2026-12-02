# 综合评估（200 米）图层：周任务登记片段（尚未登记）

`backend/services/ngi_data/ngi_composite.py` 已可单跑，但**没有**登记进 `task_registry.TASK_SPECS`（2026-12-02）。
原因：登记要同时改 `task_registry.py`、`worker_watchdog.py` 的 worker 分组表、`docs/manual/04-task-system.md`
与 `15-user-help*.md`、前端 `helpContent.ts` / `helpTaskDocs.ts`（`check:docs` 守卫会对不上），而且生效要重启后端——
这些不在「只加图层」的范围内，也不该在有别的代理未提交改动的树里顺手做。

手动运行（只读 SELECT，写 `public/layers` 与 `_fe_dist/layers`，写入即生效、不需要 build / 重启）：

    cd D:\02_olbr_portal\apps\my_app
    python -m backend.services.ngi_data.ngi_composite            # 读 PG（backend/.env 的 DATABASE_URL）
    python -m backend.services.ngi_data.ngi_composite --selftest # UTM 往返自检

要登记时，在 `TASK_SPECS` 末尾（`ngi_param_coverage_sync` 之后）加：

    dict(task_id="ngi_composite_build", name="综合评估（200米）图层生成",
         name_en="Composite 200 m Layer Build",
         loader=("backend.services.ngi_data.ngi_composite", "run_ngi_composite"),
         description="每周日 04:00（02:00 的 ngi_param_coverage_sync 之后）读 app.ngi_coverage_grid 与 LTE/NR/2G/3G 工参，"
                     "与 data/composite/pop_hrsl_200m.npz 的 HRSL 人口合成 200 m 综合标签，写 composite_200m.png/json/cells.bin。",
         description_en="Sundays 04:00 (after the 02:00 NGI sync) build the composite 200 m layer from the coverage grid, site tables "
                        "and the precomputed HRSL population grid.",
         default_cron="0 4 * * sun", category="ngi_data"),

并同步：`worker_watchdog.py` 的分组表（建议与 ngi_param_coverage_sync 同组 `u`，排在它之后）、两份手册的任务表、
`helpContent.ts` / `helpTaskDocs.ts`；然后**重启后端与 worker** 才会生效。
`loader` 是懒加载：只有任务真正运行时才 import 本模块（numpy / scipy / Pillow，均已在 requirements.txt）。
