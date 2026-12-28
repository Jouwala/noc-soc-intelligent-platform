---
name: Agent 任务
about: 跨 VM 多 Agent 协作的任务单（Muse 1 可写代码兼协调；Muse 3/4/5 开发/构建/发布；Muse 2 专职独立审核，不接开发；D:\02 本机 smoke-watcher 测试）。所有字段必填，缺字段的 Issue 会被 dispatch-check 提醒补齐。
title: "[任务] "
labels: ["state:todo"]
assignees: []
---

<!-- Task ID 即本 Issue 编号。任务中心是 GitHub Issues，唯一真相源，见 docs/workspace/agent-protocol.md -->

## 任务说明

<!-- 一句话说清要做什么、为什么做。不写背景的任务不认领。 -->

## 负责人

<!-- 开发任务从以下可选开发负责人中选一，打对应标签；同一任务同一时间只有一个负责人 -->
<!-- Muse 2 是专职独立审核者，不写代码、不接开发任务；不要给任务打 agent:muse-2 -->
<!-- - [ ] agent:muse-1（Coding Worker 兼协调：可写代码，后端/任务系统/数据层/前端文档等） -->
<!-- - [ ] agent:muse-3（Coding Worker：前端、重组、文档） -->
<!-- - [ ] agent:muse-4（生产构建与打包 Worker：ZIP 交付构建与打包任务） -->
<!-- - [ ] agent:muse-5（生产部署与发布 QA Worker：ZIP 交付部署与发布 QA 任务） -->
<!-- agent:grok 已于 2026-11-14 退役：QA 由 D:\02 本机 smoke-watcher 自动执行，不用再指派 -->

负责人：<!-- 如 agent:muse-1（不要填 agent:muse-2：Muse 2 只审核） -->

## 优先级

<!-- P0：阻塞主线 / P1：本轮要做 / P2：可延后 -->

优先级：<!-- 如 P1 -->

## 文件修改范围

<!-- 列出允许改的文件或目录。认领后只能改这个范围，超出范围先在评论里说明并等 Muse 1 确认。 -->
<!-- 重叠文件范围的任务由 Muse 1 串行化，见 docs/workspace/dispatch-rules.md -->
<!-- - apps/my_app/backend/services/xxx.py -->

> **提交纪律：禁止 `git add .` / `git add -A`。** 提交前用 `git status` 核对改动列表，
> 只 `git add` 本任务范围内的文件。worktree / 便携副本里
> `apps/my_app/monitor_fixes/nginx_monitor.ps1` 的 `NginxPort`（生产 80 / 副本 8080）
> 会被 post-checkout 钩子按本机角色改写，不是你改的 —— 用 `git checkout -- <文件>`
> 还原，不要带进 PR。规则原文见 `docs/workspace/agent-protocol.md` 第六节。

## 依赖任务

<!-- 前置任务全部完成（state:merged）后才能认领。无依赖写“无”。 -->
<!-- depends on #N -->

依赖：<!-- 如 depends on #12，或“无” -->

## 验收标准

<!-- 可逐条打勾的验收项。验收不通过即返工，不由口头确认代替。 -->
<!-- - [ ] agent-done-check.mjs 通过（改动前后端加 --full） -->
<!-- - [ ] quality.yml 全部 job 全绿 -->
<!-- - [ ] D:\02 本机冒烟通过（smoke-passed 标签，smoke-watcher 自动打） -->

- [ ]
- [ ]

## 所属分支

<!-- 一任务一分支，命名 agent/<agent-slug>-<任务>，如 agent/muse-1-task-12-data-access -->
<!-- 分支由认领的 Worker 创建，不在 Issue 里先建 -->

分支：`agent/<!-- 任务简称 -->`

## 当前状态

<!-- 状态只用标签表示，不要只写在正文里：state:todo → state:claimed → state:in-review → state:qa-ready → state:qa-passed / state:qa-failed → state:merged -->
<!-- 认领、进度、结果、失败一律以 Issue 评论承载，格式见 docs/workspace/agent-protocol.md -->

状态：<!-- 如 state:todo -->
