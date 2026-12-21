#!/usr/bin/env node
/**
 * prod-guard.mjs —— 生产主 worktree 的只读守卫（2026-12-21）。
 *
 * 背景：根目录同时当生产树和开发树，会话在根目录切分支、留未提交修改，
 * 常驻进程加载的是旧代码、nginx 直读的 v3 静态壳却把未提交修改直接带上线。
 * 现约定：
 *   · 主 worktree（D:\02_olbr_portal，有 PRODUCTION.flag）= 生产，固定 main + 干净；
 *   · 所有开发在 .agent-worktrees/<slug> 的 linked worktree 里做。
 *
 * 本脚本只读，不改任何东西。挂在 agent-done-check 里，每轮收尾都会出现：
 *   根目录（主 worktree）：必须 branch=main、工作树无改动、无本地未上主线的提交；
 *   linked worktree：直接通过（开发树不参与生产守卫）。
 *
 * 用法：node ops/deploy/prod-guard.mjs [--json]
 * 退出码：0 通过 / 1 不通过 / 2 自身异常。
 */

import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const SCRIPT_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..')

function git(root, args) {
  return execFileSync('git', ['-C', root, ...args], {
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  }).replace(/\r\n/g, '\n')
}

/**
 * @returns {{ok: boolean, applicable: boolean, name: string, detail: string}}
 */
export function productionGuard(root = SCRIPT_ROOT) {
  const name = '生产树守卫（根目录固定 main 且干净）'
  let gitDir
  let commonDir
  try {
    gitDir = git(root, ['rev-parse', '--path-format=absolute', '--git-dir']).trim()
    commonDir = git(root, ['rev-parse', '--path-format=absolute', '--git-common-dir']).trim()
  } catch (err) {
    return { ok: false, applicable: true, name, detail: `无法读取 git 目录：${err.message}` }
  }

  // linked worktree = 开发树：生产守卫不适用。
  if (gitDir !== commonDir) {
    return {
      ok: true,
      applicable: false,
      name,
      detail: `当前是 linked worktree（开发树），不参与生产守卫：${root}`,
    }
  }

  // 主 worktree 但不是本机生产（例如隔离副本、临时克隆）：不适用。
  if (!existsSync(resolve(root, 'PRODUCTION.flag'))) {
    return { ok: true, applicable: false, name, detail: '主 worktree 无 PRODUCTION.flag，非本机生产树，不参与守卫' }
  }

  const problems = []
  const notes = []

  let branch = ''
  try {
    branch = git(root, ['symbolic-ref', '--quiet', '--short', 'HEAD']).trim()
  } catch {
    branch = ''
  }
  if (branch !== 'main') {
    problems.push(`当前分支是 ${branch || '(detached HEAD)'}，不是 main`)
  }

  const status = git(root, ['status', '--porcelain']).trimEnd()
  if (status) {
    const lines = status.split('\n')
    problems.push(`工作树有 ${lines.length} 项未提交改动（前 5 项）：`)
    for (const line of lines.slice(0, 5)) problems.push(`  ${line}`)
    if (lines.length > 5) problems.push(`  …还有 ${lines.length - 5} 项`)
  }

  let head = ''
  try {
    head = git(root, ['rev-parse', 'HEAD']).trim()
  } catch {
    problems.push('无法读取 HEAD')
  }

  let target = ''
  try {
    target = git(root, ['rev-parse', 'platform/main']).trim()
  } catch {
    notes.push('读不到 platform/main（未 fetch 或 remote 名不同）')
  }

  if (head && target) {
    const counts = git(root, ['rev-list', '--left-right', '--count', 'HEAD...platform/main']).trim().split(/\s+/)
    const ahead = Number(counts[0]) || 0
    const behind = Number(counts[1]) || 0
    if (ahead > 0) problems.push(`本地 main 有 ${ahead} 个未进入 platform/main 的提交（生产树禁止本地提交）`)
    if (behind > 0) notes.push(`落后 platform/main ${behind} 个提交（待发布：拉取 + 构建 + 重启）`)
  }

  const ok = problems.length === 0
  const detail = ok
    ? [`main @ ${head.slice(0, 8)}，工作树干净`, ...notes].join('\n')
    : [...problems, ...notes].join('\n')
  return { ok, applicable: true, name, detail }
}

const isCli = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)
if (isCli) {
  const result = productionGuard()
  if (process.argv.includes('--json')) {
    console.log(JSON.stringify(result, null, 2))
  } else {
    console.log(`${result.ok ? '✓' : '✗'} ${result.name}`)
    for (const line of result.detail.split('\n')) console.log(`    ${line}`)
  }
  process.exit(result.ok ? 0 : 1)
}
