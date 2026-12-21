#!/usr/bin/env node
/**
 * delivery-guard.mjs —— 交付守卫：改完未提交、未推送、未开 PR，就不算交付。
 *
 * 背景（2026-12-21）：
 *   多个会话把功能改完、自检通过后，按旧「等发布授权」口径停在本地：
 *   不 commit、不 push、不冒烟。agent-done-check 只检查代码/文档质量，
 *   不能证明改动已经离开本机。本脚本补的是「交付状态」这一层。
 *
 * 分工：
 *   · agent-done-check.mjs：提交前的代码/文档/构建/测试自检；
 *   · delivery-guard.mjs（本文件）：提交推送并开 PR 后、声称「已交付」前。
 *   本脚本只读：不 commit、不 push、不改标签。
 *
 * 检查项（必须在任务 worktree 里运行）：
 *   1. 当前在任务分支（不是 main、不是 detached HEAD）；
 *   2. 工作树没有未提交改动（git status --porcelain 为空）；
 *   3. 当前分支的 upstream 是它在远端的同名分支（new-worktree 默认跟踪
 *      platform/main，必须用 `git push -u platform HEAD` 改成自己的分支）；
 *   4. 远端上该分支存在，且远端 SHA == 本地 HEAD（证明当前提交已推送）；
 *   5. 该分支已有 PR（OPEN 或 MERGED；草稿、closed 未合并不算），且 baseRefName=main、
 *      PR 的 headRefOid 必须等于本地 HEAD（旧 MERGED PR 或堆叠到别的 base 不算）。
 *      `--merged` 把第 5 项收紧为必须 MERGED（合入后、宣布完成前用）。
 *      `--no-pr` 可只做 git 交付状态检查（离线排查用），此时不检查 PR。
 *   取不到真相（git 报错、远端不可达、gh 不可用等）一律失败，不算通过。
 *
 * 用法：
 *   node ops/deploy/delivery-guard.mjs              # PR 阶段：已提交、已推送、已有 PR
 *   node ops/deploy/delivery-guard.mjs --merged     # 合入后：要求 PR 已 MERGED
 *   node ops/deploy/delivery-guard.mjs --no-pr      # 只查提交/推送状态（离线排查）
 *   node ops/deploy/delivery-guard.mjs --json       # 机器可读输出
 *
 * 退出码：0 通过；1 未完成交付或无法验证；2 脚本自身异常。
 */

import { spawnSync } from 'node:child_process'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const SCRIPT_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..')

function git(root, args) {
  const r = spawnSync('git', ['-C', root, ...args], {
    encoding: 'utf8',
    windowsHide: true,
    maxBuffer: 8 * 1024 * 1024,
  })
  return {
    status: r.status,
    stdout: (r.stdout ?? '').replace(/\r\n/g, '\n').trim(),
    stderr: (r.stderr ?? '').replace(/\r\n/g, '\n').trim(),
    error: r.error ? r.error.message : '',
  }
}

/** 从 GitHub 风格的 remote URL 取 owner/repo；识别不了返回空串。 */
export function repoSlugFromRemote(url) {
  const s = String(url || '').trim().replace(/\.git$/i, '')
  let m = s.match(/^https?:\/\/[^/]+\/([^/]+)\/([^/]+)$/)
  if (!m) m = s.match(/^ssh:\/\/[^/]+\/([^/]+)\/([^/]+)$/)
  if (!m) m = s.match(/^[^@\s]+@[^:\s]+:([^/]+)\/([^/]+)$/)
  return m ? `${m[1]}/${m[2]}` : ''
}

/** 用 gh 查该分支的 PR（OPEN / MERGED 优先；CLOSED 未合并不算交付）。 */
export function lookupPr(root, remote, branch) {
  const url = git(root, ['remote', 'get-url', remote])
  if (url.status !== 0) {
    return { ok: false, reason: `读不到 remote ${remote} 的 URL：${url.stderr || url.error}` }
  }
  const slug = repoSlugFromRemote(url.stdout)
  if (!slug) return { ok: false, reason: `无法从 remote URL 解析 owner/repo：${url.stdout}` }

  const r = spawnSync(
    'gh',
    [
      'pr', 'list', '--repo', slug, '--head', branch, '--state', 'all',
      '--limit', '10', '--json', 'number,url,state,isDraft,headRefOid,baseRefName',
    ],
    { cwd: root, encoding: 'utf8', windowsHide: true, maxBuffer: 8 * 1024 * 1024 },
  )
  if (r.error) return { ok: false, reason: `无法运行 gh：${r.error.message}` }
  if (r.status !== 0) {
    return { ok: false, reason: `gh pr list 失败（exit ${r.status}）：${(r.stderr || r.stdout || '').trim().slice(0, 200)}` }
  }
  let list
  try {
    list = JSON.parse((r.stdout || '[]').trim() || '[]')
  } catch {
    return { ok: false, reason: 'gh pr list 返回的 JSON 无法解析' }
  }
  if (!Array.isArray(list)) return { ok: false, reason: 'gh pr list 返回结果不是数组' }
  if (!list.length) return { ok: true, found: false }
  const pr = list.find((x) => x.state === 'OPEN') || list.find((x) => x.state === 'MERGED') || list[0]
  return {
    ok: true,
    found: true,
    number: pr.number,
    url: pr.url,
    state: pr.state,
    isDraft: pr.isDraft === true,
    headRefOid: pr.headRefOid || '',
    baseRefName: pr.baseRefName || '',
  }
}

/**
 * 读取并评估交付状态。只读。
 *
 * @param {string} [root] 仓库 worktree 根目录，默认脚本所在仓库
 * @param {{checkPr?: boolean, requireMerged?: boolean, prLookup?: typeof lookupPr}} [options]
 * @returns {{ok: boolean, name: string, detail: string}}
 */
export function deliveryGuard(root = SCRIPT_ROOT, options = {}) {
  const { checkPr = true, requireMerged = false, prLookup = lookupPr } = options
  const name = '交付守卫（已提交、已推送并有 PR）'
  const problems = []
  if (requireMerged && !checkPr) {
    return { ok: false, name, detail: '--merged 必须检查 PR，不能与 --no-pr 同用。' }
  }

  const branchR = git(root, ['symbolic-ref', '--quiet', '--short', 'HEAD'])
  if (branchR.status !== 0 || !branchR.stdout) {
    return { ok: false, name, detail: '当前是 detached HEAD，无法确认交付的是哪个任务分支。' }
  }
  const branch = branchR.stdout.split('\n')[0].trim()
  if (branch === 'main') {
    return { ok: false, name, detail: '当前在 main（生产主分支），不是任务分支。请到任务 worktree 里运行交付守卫；生产树由 prod-guard 负责。' }
  }

  const status = git(root, ['status', '--porcelain', '--untracked-files=all'])
  if (status.status !== 0) {
    return { ok: false, name, detail: `无法读取 git 状态：${status.stderr || status.error}` }
  }
  if (status.stdout) {
    const lines = status.stdout.split('\n')
    problems.push(`工作树有 ${lines.length} 项未提交改动：`)
    for (const line of lines.slice(0, 5)) problems.push(`  ${line}`)
    if (lines.length > 5) problems.push(`  …还有 ${lines.length - 5} 项`)
  }

  const headR = git(root, ['rev-parse', 'HEAD'])
  if (headR.status !== 0 || !/^[0-9a-f]{40}$/.test(headR.stdout)) {
    problems.push(`无法读取本地 HEAD：${headR.stderr || headR.error}`)
  }
  const head = headR.stdout

  const remote = git(root, ['config', '--get', `branch.${branch}.remote`]).stdout
  const mergeRef = git(root, ['config', '--get', `branch.${branch}.merge`]).stdout
  const expectedRef = `refs/heads/${branch}`
  let remoteOk = true
  if (!remote || !mergeRef) {
    remoteOk = false
    problems.push(
      `分支 ${branch} 还没有自己的 upstream，不能确认已推送。请执行：git push -u platform ${branch}`,
    )
  } else if (remote === '.' || mergeRef !== expectedRef) {
    remoteOk = false
    problems.push(
      `分支 ${branch} 的 upstream 指向 ${remote}/${mergeRef.replace(/^refs\/heads\//, '')}，不是自己的远端分支。` +
      `请执行：git push -u ${remote} ${branch}`,
    )
  }

  if (remoteOk && head) {
    const ls = git(root, ['ls-remote', '--exit-code', '--heads', remote, expectedRef])
    if (ls.status === 2) {
      problems.push(`远端 ${remote} 上还没有分支 ${branch}：本地提交尚未推送。请执行：git push -u ${remote} ${branch}`)
    } else if (ls.status !== 0) {
      problems.push(`无法向远端 ${remote} 核对分支 ${branch}：${ls.stderr || ls.error || `exit ${ls.status}`}`)
    } else {
      const remoteSha = (ls.stdout.split(/\s+/)[0] || '').trim()
      if (!/^[0-9a-f]{40}$/.test(remoteSha)) {
        problems.push(`远端 ${remote} 的 ls-remote 输出无法解析：${ls.stdout.slice(0, 160)}`)
      } else if (remoteSha !== head) {
        problems.push(
          `远端 ${remote}/${branch} @ ${remoteSha.slice(0, 12)} 与本地 HEAD @ ${head.slice(0, 12)} 不一致：` +
          '本地还有未推送的提交，或远端有尚未同步的提交。请同步并 git push 后再检查。',
        )
      }
    }
  }

  let pr = null
  if (checkPr && problems.length === 0) {
    let found
    try {
      found = prLookup(root, remote, branch)
    } catch (err) {
      found = { ok: false, reason: err?.message || String(err) }
    }
    if (!found || !found.ok) {
      problems.push(`无法验证 PR：${found?.reason || '未知错误'}`)
    } else if (!found.found) {
      problems.push(`分支 ${branch} 已推送，但还没有关联的 PR。请先创建目标为 main 的 PR。`)
    } else if (found.state === 'OPEN' && found.isDraft) {
      problems.push(`PR #${found.number} 仍是草稿，先转为可审核状态。`)
    } else if (found.state !== 'OPEN' && found.state !== 'MERGED') {
      problems.push(`PR #${found.number} 状态是 ${found.state}（未合并），不算已交付。`)
    } else if (requireMerged && found.state !== 'MERGED') {
      problems.push(`PR #${found.number} 仍是 ${found.state}（尚未合并）；--merged 要求 PR 已 MERGED。`)
    } else if (found.baseRefName !== 'main') {
      problems.push(`PR #${found.number} 的 base 是 ${found.baseRefName || '(空)'}，不是 main。`)
    } else if (String(found.headRefOid || '').toLowerCase() !== String(head).toLowerCase()) {
      problems.push(
        `PR #${found.number} 绑定的 head 是 ${String(found.headRefOid || '(空)').slice(0, 12)}，` +
        `不是本地 HEAD ${head.slice(0, 12)}（旧 PR 或分支已更新）。`,
      )
    } else {
      pr = found
    }
  }

  if (problems.length) return { ok: false, name, detail: problems.join('\n') }

  const detail = [
    `${branch} @ ${head.slice(0, 12)} 工作树干净，已推送至 ${remote}/${branch}`,
    ...(pr
      ? [
          `PR #${pr.number}（${pr.state}）${pr.url || ''}`,
          pr.state === 'MERGED'
            ? 'PR 已合入；是否已上线仍须按 AGENTS.md 1d 第 6 步完成部署实测。'
            : 'PR 阶段：只证明已提交、已推送、已开 PR；还未合并/上线，收尾只能报「进行中」。',
        ]
      : ['未检查 PR（--no-pr）；这不代表已交付。']),
  ]
  return { ok: true, name, detail: detail.join('\n') }
}

const isCli = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)
if (isCli) {
  try {
    const result = deliveryGuard(undefined, {
      checkPr: !process.argv.includes('--no-pr'),
      requireMerged: process.argv.includes('--merged'),
    })
    if (process.argv.includes('--json')) {
      console.log(JSON.stringify(result, null, 2))
    } else {
      console.log(`${result.ok ? '✓' : '✗'} ${result.name}`)
      for (const line of result.detail.split('\n')) console.log(`    ${line}`)
    }
    process.exit(result.ok ? 0 : 1)
  } catch (err) {
    console.error(`交付守卫自身异常：${err?.stack || err}`)
    process.exit(2)
  }
}
