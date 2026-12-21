#!/usr/bin/env node
/**
 * new-worktree.mjs —— 开发任务的唯一入口（2026-12-21 起）。
 *
 * 根目录是生产主 worktree（固定 main、必须干净），禁止在那里编辑/提交。
 * 每个任务在 .agent-worktrees/<slug> 建一个 linked worktree，分支 agent/<slug>，
 * 基线默认 platform/main。
 *
 * 为什么不用直接 `git worktree add`：
 *   · 漏 fetch 会基于过期 main；
 *   · 分支名/目录名要带自己的 agent slug（多 agent 署名约定）；
 *   · linked worktree 不继承 node_modules / .env / TMP（这是有意的：不能误用生产运行文件）。
 *
 * 用法：node ops/deploy/new-worktree.mjs <slug> [--base <ref>] [--no-fetch]
 *   <slug> 如 lead-prod-main-worktree（分支会是 agent/<slug>）
 */

import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'

function git(cwd, args, opts = {}) {
  return execFileSync('git', ['-C', cwd, ...args], { encoding: 'utf8', stdio: opts.stdio || ['ignore', 'pipe', 'pipe'] })
}

function die(msg) {
  console.error(`✗ ${msg}`)
  process.exit(1)
}

const argv = process.argv.slice(2)
const flags = new Set(argv.filter((a) => a.startsWith('-')))
const positional = argv.filter((a) => !a.startsWith('-'))
let baseIdx = argv.indexOf('--base')
let base = baseIdx >= 0 ? argv[baseIdx + 1] : 'platform/main'
const slug = positional[0]

if (flags.has('--help') || flags.has('-h') || !slug) {
  console.error('用法：node ops/deploy/new-worktree.mjs <slug> [--base <ref>] [--no-fetch]')
  process.exit(slug ? 0 : 1)
}
if (!/^[a-z0-9][a-z0-9-]*$/.test(slug)) die('slug 只能是小写字母/数字/连字符，例如 lead-prod-guard')
if (slug === 'main') die('slug 不能是 main')

// 无论在根目录还是已有 worktree 里调用，都在同一个仓库的公共 git 目录上操作。
let commonDir
try {
  commonDir = git(process.cwd(), ['rev-parse', '--path-format=absolute', '--git-common-dir']).trim()
} catch (err) {
  die(`当前目录不是 git 仓库：${err.message}`)
}
const mainRoot = dirname(commonDir)
if (!existsSync(join(mainRoot, 'PRODUCTION.flag'))) {
  die(`找不到生产主 worktree（${mainRoot} 缺 PRODUCTION.flag）—— 本脚本只在本机生产仓库使用`)
}

if (!flags.has('--no-fetch')) {
  try {
    git(mainRoot, ['fetch', 'platform', '--prune'], { stdio: ['ignore', 'ignore', 'pipe'] })
  } catch (err) {
    die(`git fetch platform --prune 失败：${err.stderr || err.message}`)
  }
}
try {
  git(mainRoot, ['rev-parse', '--verify', '--quiet', `${base}^{commit}`])
} catch {
  die(`基线 ${base} 不存在（先 fetch，或用 --base 指定）`)
}

const branch = `agent/${slug}`
const target = resolve(mainRoot, '.agent-worktrees', slug)
if (existsSync(target)) die(`目录已存在：${target}`)
try {
  git(mainRoot, ['show-ref', '--verify', '--quiet', `refs/heads/${branch}`])
  die(`本地分支已存在：${branch}（换一个 slug，或先确认旧分支是否还在用）`)
} catch (err) {
  if (err.status !== 1) throw err
}

try {
  const add = execFileSync('git', ['-C', mainRoot, 'worktree', 'add', '-b', branch, target, base], {
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  if (add.trim()) console.log(add.trim())
} catch (err) {
  die(`git worktree add 失败：${err.stderr || err.message}`)
}

console.log('')
console.log(`✓ 开发 worktree 已建立：${target}`)
console.log(`  分支：${branch}（基线 ${base}）`)
console.log('  接下来只在里面改代码、跑验证、提交；根目录（生产）不要动。')
console.log('  注意：worktree 不继承 node_modules / .env / TMP —— 这是有意的。')
console.log(`    cd "${target}"`)
