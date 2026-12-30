# 独立代码审核记录协议（Phase 2 P2-1，Issue #131）

> 状态：2026-11-18 起执行。替代 PR #118 的 `reviewed` 标签关口（标签无 SHA
> 绑定、无身份校验、可自贴，审计结论：不能作为审核凭证；#118 在双门禁
> 落地后关闭）。
>
> 本协议只定义**记录格式与判定规则**。门禁接线（auto-merge 双门禁 +
> PR 开启时通知）见 Issue #132。

## 一、为什么需要这份协议

2026-11-17 审计确认：`main` 的合并链路没有任何代码审核——PR #109、
#110、#112、#113、#114、#115、#117 全部只凭 CI 全绿 + 冒烟通过就合入，
CI 通过不等于代码没问题。用户指令（2026-11-17）：“审核是不可避免的、
不可缺失的”。

审核记录必须同时满足三条，缺一不可：

1. **SHA 绑定**：审核结论绑定到某一个具体的 head SHA；作者推新提交后，
   旧审核自动失效，必须重新审。
2. **可机读**：结论以机器可读标记写进 PR 评论，auto-merge 在合并前独立
   复核，不依赖任何人在场。
3. **可验证**：任何人按本文件都能复核“这条通过结论对应哪个 SHA、谁审的、
   什么结论”，不需要信任口头说法。

## 二、记录格式

审核者在 PR 下发一条评论，评论正文中须包含机器可读标记（HTML 注释，
惯例贴在首行，与 smoke-result 标记一致），第二行起是人可读正文
（结论、发现、复核证据）。一条评论只应含一个标记；同一评论含多条
时以最后一条为准。

```
<!-- review-result: pr-<N> sha-<40 位小写十六进制 SHA> reviewer-<审核者> verdict=passed|changes-requested|blocked -->
```

字段：

| 字段 | 说明 |
| --- | --- |
| `pr-<N>` | PR 编号，必须等于本 PR |
| `sha-<40>` | 被审核的 head SHA（完整 40 位） |
| `reviewer-<名>` | 审核者标识，只允许字母/数字/`_`/`-`/`.`，如 `muse-2`、`muse-4` |
| `verdict=` | 三选一（见第三节） |

**标记必须独占一行**（整行只有该 HTML 注释）：行内代码、代码块、引用块、
句子中间的标记门禁一律不解析（2026-12-22 PR #471 示例标记误放行，Issue #472）。
请审/说明格式时不要在评论里写出可解析的标记原文。

人可读正文写：结论、逐条发现（带 `文件:行号` 证据）、复核过的测试命令
与结果、CI 状态。不写空话。

示例（通过）：

```
<!-- review-result: pr-127 sha-dfbec07... reviewer-muse-2 verdict=passed -->

## 独立代码审核：通过

- 审核对象：head dfbec07，单 commit
- 复核：dispatch/tests/test_auto_dispatch.py 37 passed；dispatch/tests/ 107 passed
- 结论：阻塞问题已修，无新增问题。
```

示例（要求改动）：

```
<!-- review-result: pr-127 sha-6ce6b02... reviewer-muse-2 verdict=changes-requested -->

## 独立代码审核：要求改动

- 发现 1（阻塞）：Issue 事件分派评论误写“PR #0 合并后”
  （auto_dispatch.py:269-280，build_assignment_comment 无 issues 分支）
  ……
```

## 三、结论（verdict）

| verdict | 含义 | 对合并的影响 |
| --- | --- | --- |
| `passed` | 代码可合入（无阻塞发现；非阻塞建议可留待后续） | 满足审核门禁（还须 sha 等于当前 head） |
| `changes-requested` | 有阻塞发现，作者须改 | 阻断合并；作者改完推新提交后须重新审核 |
| `blocked` | 审核者判断此 PR 不应继续（如涉及生产库、需用户决定） | 阻断合并；须处理并重新审核通过后才能合入 |

## 四、判定规则（唯一真相源）

实现见 `apps/control-plane/backend/dispatch/review_gate.py`，
测试见 `apps/control-plane/backend/dispatch/tests/test_review_gate.py`。
规则：

1. **只看最后一条标记**：按评论时间顺序取 PR 下最后一条 review-result
   标记，之前的所有标记一律作废；同一评论含多条标记时取该评论的
   最后一条。
2. **三条件同时成立才放行**：标记的 pr 等于本 PR；verdict 是 `passed`；
   标记的 sha 等于 PR 当前 head SHA。
3. **新提交自动失效**：作者推新提交后 head 变化，旧 passed 标记的 sha
   对不上，不放行——不需要任何人手动摘标记。
4. **改判覆盖**：审核者事后补一条 `changes-requested` / `blocked`，最后
   一条标记说了算，旧 passed 失效。
5. **无记录 = 未审**：一条标记都没有，门禁不通过——全部 PR 都必须有
   passed 审核标记，没有例外（低风险免审已于 2026-12-04 由 #373
   取消，见下一节）。
6. **格式不对的标记不算数**：解析不到的标记直接跳过，不抛错、不放行。

## 四之二、全部 PR 必须有 passed 审核标记（2026-12-04 取消低风险免审）

低风险免审通道（2026-11-24 流程提速批，用户定 B 档）已于 2026-12-04
由 Issue #373 取消，用户当日 10:43 已明确确认收紧。取消原因：#371
于 2026-12-04 10:34Z 经免审通道（`REVIEW_TIER=waived`）合入，合入时
没有任何 passed 审核标记；事后人工审核发现 `public/manual.html`
未同步（见 #372），但 PR 已在 main 里。免审通道让小 PR 可以不经人审
就合入，与“每个 PR 合入前必须经过代码审核”的要求冲突。

取消后的口径（本 PR 自身同样走正常流程 review + smoke + CI，由
Muse 2 审核）：

- **全部 PR 都必须有 passed 审核标记**：标记的 pr 等于本 PR、verdict
  是 `passed`、sha 等于当前 head，三条同时成立才放行；没有 passed
  标记的 PR，`review-gate` 必须失败，不能合入——无论改动多小。
- **免审判定已删除**：`review_gate.py` 里的 `waiver_decision()`、
  `WAIVER_MAX_FILES` / `WAIVER_MAX_LINES`、受保护路径清单
  （`PROTECTED_*` / `is_protected_path()`）与 `--strict` 开关已随
  之清理，不留后门；`REVIEW_TIER=waived` 与 `<!-- review-waived: ... -->`
  审计评论已不存在，`auto-merge.yml` 里对应的免审分支与审计评论
  写入逻辑也一并删除。
- **改判仍阻断**：最后一条审核记录是 `changes-requested` / `blocked`
  的 PR 一律不放行，必须先重新审——推几行小修复不能绕过复审。
- **其他门禁不动**：CI 全绿 + `smoke-passed`（绑定当前 head）仍缺一
  不可。
- **回滚**：直接 revert 对应提交。

## 五、谁审、谁不能审

- **审核者**：2026-12-28 用户定：Muse 2（如意）为专职独立审核者，不写代码、不承接开发任务；
  Muse 1 可写代码并兼协调。审核者必须真正看 diff 与测试证据，不得只凭 CI 绿/标签通过。
- **作者不能审自己的代码**：审核者与 PR 作者必须是不同 Agent。当前三
  个 Muse 共用同一个 GitHub 身份（Jouwala），git 作者无法区分，因此以
  PR 正文的「执行者标识」与分支归属判定作者身份。
- **审核记录的发布**：审核通过后，由 Muse 2 把标记评论贴到 PR 上
  （`reviewer-muse-2`）；`needs-review` 标签同时摘掉（见 #132）。PR 提交后由 GitHub 邮件唤醒审核：
  就绪邮件在 `smoke-passed` + quality success 后触发（`pr-review-ready-email.yml`）。

## 六、身份校验的已知局限（诚实记录，不假装已解决）

三名 Muse 共用同一个 GitHub 账号，GitHub 侧看到的评论作者永远是
Jouwala——**仅凭 GitHub 评论无法区分“谁贴的标记”**。因此现阶段的
保证是程序性的，不是密码学意义上的：

- 标记只由 Muse 2 在完成一次独立审核（逐项复核 diff 与测试）
  后发布；
- 标记本身 SHA 绑定、可复核：任何人都能按第四节重算“这条 passed 对应
  哪个 head”；
- 作者自贴 passed 标记在技术上无法阻止——防线是流程（PR 正文执行者
  标识 + 审核记录的 reviewer 字段 + Muse 2 的复核），不是权限。

真正的身份隔离需要独立的审核者凭据（专用 PAT / 专用 GitHub App /
独立账号），这是 P2-2 的内容，需用户侧决策（审计报告第十节决策 3）。
**在 P2-2 落地前，不要对外宣称审核身份已通过技术手段验证。**

## 七、与 QA 门禁的关系（双门禁）

- **QA 门禁**（已有）：CI 全绿 + `smoke-passed` 标签 + smoke-result 标记
  绑定当前 head。回答“跑起来对不对”。
- **审核门禁**（本协议）：review-result 标记 passed + 绑定当前 head。
  回答“代码写得对不对”。
- 两者针对**同一 SHA**，缺一不可，互不替代。接线见 Issue #132：
  `auto-merge.yml` 在 smoke SHA 绑定通过后调 `review_gate.py`
  （取 main 检出的可信脚本）判定；任一门禁失败即跳过，不合入。

## 八、协议消息类型（补 agent-protocol.md）

在 `docs/workspace/agent-protocol.md` 第二节 15 类消息后追加：

| # | 消息类型 | 机器可读头 | 谁发 | 人可读正文写什么 |
| --- | --- | --- | --- | --- |
| 13 | REVIEW_PASSED | `<!-- review-result: pr-<N> sha-<40> reviewer-<名> verdict=passed -->` | Muse 2（独立审核） | 审核对象 head、复核的测试命令与结果、结论 |
| 14 | REVIEW_FAILED | `<!-- review-result: pr-<N> sha-<40> reviewer-<名> verdict=changes-requested -->` | Muse 2（独立审核） | 逐条阻塞发现（文件:行号 + 证据）与要求的修复 |
| 15 | REVIEW_BLOCKED | `<!-- review-result: pr-<N> sha-<40> reviewer-<名> verdict=blocked -->` | Muse 2（独立审核） | 阻断原因（如涉生产库、须用户决定）与下一步 |

状态机补充：`state:in-review` 是“PR 已开、待独立审核”的状态，由开发
Agent 在 TASK_COMPLETED 时打上；watcher 在冒烟开始时按既有行为摘掉
它（QA 状态单值化），此后审核状态不由 Issue 标签承载，而由 PR 评论
里的 review-result 标记承载。QA 标签（qa-ready / qa-passed /
qa-failed）与审核状态并行存在，互不覆盖。

## 九、PR 开启通知与 needs-review 标签生命周期（#132）

- **PR 一打开**，`pr-opened-notify.yml` 给 PR 打 `needs-review` 标签并留提示评论；
  PR #524 的 `pr-opened-email.yml` 仍在 OPEN（拟在 opened/reopened/ready_for_review 时发邮件唤醒 Muse 2）。
- **审核就绪时再次唤醒**：`pr-review-ready-email.yml` 监听 `pull_request[labeled]` 的 `smoke-passed`，
  并在发送前用 Actions API 核验当前 head 的 quality 为 success，再发邮件请 Muse 2 复核。
  新 head 返工后 watcher 摘除/重打 `smoke-passed`，会再次触发；不依赖对话模型轮询。
- **审核通过后**，审核者在贴 passed 标记时顺手摘掉 `needs-review`
  标签（浏览器操作，与贴标记同一趟）。标签只是“待审”信号，不是门禁
  本身——真正阻断合并的是 auto-merge 里的 review-gate 判定。
- **作者推新提交**不需要重打标签：`needs-review` 一直挂着，直到
  审核通过摘掉；新 head 使旧 passed 失效由门禁的 SHA 比对处理。
- 标签定义见 `.github/labels.yml`（先定义再创建）；工作流用 `--fail`
  调标签接口——标签缺失时作业变红，而不是静默跳过（没标签就等于没通知）。

## 九之二、审核退改自动衔接（review-rework，2026-12-28）

- **触发**：`.github/workflows/review-rework.yml` 监听 PR 的 `issue_comment[created]`，
  调 `apps/control-plane/backend/dispatch/review_rework.py`；只认独占行的 `review-result`
  标记，且标记的 pr、sha 必须等于当前 PR 与当前 head，旧 head / 示例/行内标记一律忽略。
- **changes-requested**：自动建 `state:todo` 返工 Issue，标题 `[审核返工] PR #N：…`，正文带审核评论链接、
  逐条验收与原 PR 分支；负责人优先回派原执行者（PR 标签/正文「执行者标识」/分支推断），若作者不是
  builder（如 lead、未知、已转审核的 muse-2）则默认回派 `agent:muse-1` 并在正文/评论注明请协调者复核。
  因 `GITHUB_TOKEN` 建的 Issue 不会触发 `issues[opened]` 工作流，`review-rework` 在建单/幂等命中/对账返回
  `dispatch_issue` 时立即用 `gh workflow run auto-dispatch.yml -f issue_scan=true` 触发一次
  `auto-dispatch` 的 issue_scan 模式（2026-12-29 线上发现小时 schedule 经常延迟/跳过）。它仍走
  `auto-dispatch.yml` 的全局 `concurrency: auto-dispatch` 串行与同一套幂等 CAS/就绪判定，不在
  `review-rework` 里内联执行绕过；派单工作流失败或原评论重跑时仍会重新触发并可恢复，
  `blocked` 仅事件单不会触发。返工提交仍推原 PR 分支，不另开 PR。
- **blocked**：只建 `state:blocked` 事件单（**不带** `state:todo`/agent 标签，不自动派单、不自动通过/合入），
  等协调者/责任人处理后重审。
- **passed**：自动关闭该 PR 仍开着的返工/阻断单，闭环。
- **受信作者**：只有仓库 owner（Jouwala，及其下所有 Agent 共用账号）或 `github-actions[bot]`、
  以及 OWNER/MEMBER/COLLABORATOR 的评论才被采信；外部用户伪造独占行标记既不建单也不能关单。
  搜索对账得到的工单也只认 owner / `github-actions[bot]` 创建，外部预埋同标记 Issue 不会被当成已有返工单。
  workflow 的 `if` 先按 `author_association` 过滤，Python 侧再按评论作者二次校验（fail-closed）。
- **幂等与上限**：PR 评论里的 `review-rework-opened: pr-N sha-SHA verdict-… issue-…` 独占行标记保证
  同一 `(pr, sha, verdict)` 在对应工单仍 **open** 时只建一次；旧单已关闭（如 passed 后同 head 重新
  changes-requested/blocked）不算重复，会再次建新单/事件单。新 head/新结论会关闭旧返工单避免两个
  builder 同时改同一分支。建单成功但 PR 评论回写失败时，下一次重放按 Issue 正文
  `<!-- review-rework: pr-N sha-SHA verdict-… -->` 搜索受信创建者的 open 工单并只补记 PR 标记（对账，不重复建单）。
  `passed` 关闭和新 head 替代旧单都会合并「PR 评论标记」与「搜索到的受信 open 工单」并按 issue 号去重，
  所以即使 PR 评论回写失败留下孤儿单，也能在 passed 后关闭或被新 head 结论替代关闭。
  幂等命中（已有同 head/verdict 的 open 单）与 reconciled 提前返回前同样先 supersede 其他旧单、保留当前单，
  不让旧 head 的工单和当前单并存导致两个 builder 同时改同一分支；且关闭前核对 `pr` 号属于当前 PR。
  `review-rework-opened` 标记解析忽略 ``` / ~~~ 代码围栏里的示例；每个标记指向的工单在关闭/保留/替代前
  重新校验「受信创建者 + 正文含 pr-N 标记」，指向不存在工单（404）或身份不符的标记跳过、不抛错也不误关。
  工单必须包含 `agent-task.md` 的八节：任务说明/负责人/优先级/文件修改范围/依赖任务/验收标准/所属分支/当前状态。
  本工作流不写代码、不贴 `review-result`、不改变 auto-merge/review-gate 门禁；即使建单失败，
  门禁仍按原审核标记阻断，绝不自动通过。

## 十、分支保护必填检查 review-gate（2026-11-27）

`auto-merge.yml` 自身的检查结论恒为 success（只表示“评估跑过”），
在 #317 的 head 上也是绿的——它拦不住手动合入。分支保护因此要求一个
**结论即判定**的检查：`.github/workflows/review-gate.yml` 把与 auto-merge
完全相同的合并门禁写成 head SHA 上的 check run `review-gate`，
success = 可合入，failure = 阻断。

判定（逐项与 auto-merge 一致）：PR open、非草稿、base 为 main；无
do-not-merge；smoke-passed 标签 + smoke-result 标记 SHA 等于 head；
`review_gate.py` 判定通过（passed）；mergeable 不为
false；head 上 quality 全部运行完成且 success；head 上除 review-gate
与 evaluate 自身外的全部检查完成且结论为 success / skipped / neutral。

触发：PR 事件（打开/新提交/重开/转正式/打标签/摘标签）、PR 评论新建/
编辑、quality 跑完、任一检查跑完（按 head SHA 找对应 PR）、手动
dispatch。先算出结论再发检查；自己发的检查与自己作业的检查都不触发
新一轮评估（作业名固定叫 evaluate，不叫 review-gate，否则作业自身的
success 检查会与发布的检查同名、盖掉发布的 failure 结论——2026-11-27
PR #324 实测）。

双通道上报（2026-11-29 修复）：判定结论同时发两份——head SHA 上的
check run `review-gate` 与 context 为 `review-gate` 的 commit status
（旧式 status）。分支保护的 review-gate 条目等的是 contexts 里的旧
式 status，check run 与它同名但不在同一命名空间：#331 三次 405 实
测，head 上 check run 已 success，合入端点仍报 "Required status
check review-gate is expected"。只发 check run 满足不了这条必填检
查；status 的 state 与 verdict 同步（success / failure）。

分支保护设置（main）：必填检查 `review-gate`，`enforce_admins=true`
（所有者手动合入同样被拦），`strict=false`（不要求分支最新）。
紧急通道：所有者在 Settings → Branches 里临时关闭保护，用完即恢复；
不要改工作流绕过。
