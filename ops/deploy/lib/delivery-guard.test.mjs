import test from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { deliveryGuard, repoSlugFromRemote } from '../delivery-guard.mjs'

function git(cwd, args) {
  const r = spawnSync('git', ['-C', cwd, ...args], {
    encoding: 'utf8',
    windowsHide: true,
  })
  if (r.status !== 0) {
    throw new Error(`git ${args.join(' ')} 失败（${r.status}）：${(r.stderr || r.stdout || '').trim()}`)
  }
  return (r.stdout || '').replace(/\r\n/g, '\n')
}

function makeRepo(t) {
  const tmp = mkdtempSync(join(tmpdir(), 'delivery-guard-'))
  t.after(() => rmSync(tmp, { recursive: true, force: true }))
  const repo = join(tmp, 'repo')
  const remote = join(tmp, 'remote.git')
  const branch = 'agent/test-delivery'

  git(tmp, ['init', '--bare', remote])
  git(tmp, ['init', '-b', 'main', repo])
  git(repo, ['config', 'user.email', 'delivery-guard@example.invalid'])
  git(repo, ['config', 'user.name', 'Delivery Guard Test'])
  writeFileSync(join(repo, 'base.txt'), 'base\n')
  git(repo, ['add', '.'])
  git(repo, ['commit', '-m', 'init'])
  git(repo, ['remote', 'add', 'platform', remote])
  git(repo, ['push', '-u', 'platform', 'main'])

  git(repo, ['switch', '-c', branch])
  writeFileSync(join(repo, 'feature.txt'), 'feature\n')
  git(repo, ['add', '.'])
  git(repo, ['commit', '-m', 'feat: test delivery'])
  git(repo, ['push', '-u', 'platform', branch])
  return { tmp, repo, remote, branch }
}

function prFor(repo, overrides = {}) {
  const snapshot = {
    ok: true,
    found: true,
    number: 123,
    url: 'https://example.invalid/pull/123',
    state: 'OPEN',
    isDraft: false,
    headRefOid: git(repo, ['rev-parse', 'HEAD']).trim(),
    baseRefName: 'main',
    ...overrides,
  }
  return () => snapshot
}

test('remote URL 解析：https / scp / ssh，本地路径返回空', () => {
  assert.equal(
    repoSlugFromRemote('https://github.com/Jouwala/noc-soc-intelligent-platform.git'),
    'Jouwala/noc-soc-intelligent-platform',
  )
  assert.equal(
    repoSlugFromRemote('git@github.com:Jouwala/noc-soc-intelligent-platform.git'),
    'Jouwala/noc-soc-intelligent-platform',
  )
  assert.equal(
    repoSlugFromRemote('ssh://git@github.com/Jouwala/noc-soc-intelligent-platform.git'),
    'Jouwala/noc-soc-intelligent-platform',
  )
  assert.equal(repoSlugFromRemote('C:/tmp/remote.git'), '')
})

test('已提交、已推送到同名远端分支并有 PR：通过', (t) => {
  const { repo } = makeRepo(t)
  const r = deliveryGuard(repo, { prLookup: prFor(repo) })
  assert.equal(r.ok, true, r.detail)
  assert.match(r.detail, /工作树干净/)
  assert.match(r.detail, /PR #123（OPEN）/)
})

test('工作树有未提交改动：失败', (t) => {
  const { repo } = makeRepo(t)
  writeFileSync(join(repo, 'dirty.txt'), 'not committed\n')
  const r = deliveryGuard(repo, { prLookup: prFor(repo) })
  assert.equal(r.ok, false)
  assert.match(r.detail, /未提交改动/)
  assert.match(r.detail, /dirty\.txt/)
})

test('本地有新提交未推送：失败；推送后通过', (t) => {
  const { repo, branch } = makeRepo(t)
  writeFileSync(join(repo, 'next.txt'), 'next\n')
  git(repo, ['add', '.'])
  git(repo, ['commit', '-m', 'feat: second'])

  let r = deliveryGuard(repo, { prLookup: prFor(repo) })
  assert.equal(r.ok, false)
  assert.match(r.detail, /不一致/)
  assert.match(r.detail, /未推送的提交/)

  git(repo, ['push', 'platform', branch])
  r = deliveryGuard(repo, { prLookup: prFor(repo) })
  assert.equal(r.ok, true, r.detail)
})

test('还没有 PR / PR 是草稿 / PR 查询失败：都不能算交付', (t) => {
  const { repo } = makeRepo(t)
  let r = deliveryGuard(repo, { prLookup: () => ({ ok: true, found: false }) })
  assert.equal(r.ok, false)
  assert.match(r.detail, /还没有关联的 PR/)

  r = deliveryGuard(repo, { prLookup: prFor(repo, { isDraft: true }) })
  assert.equal(r.ok, false)
  assert.match(r.detail, /草稿/)

  r = deliveryGuard(repo, { prLookup: () => ({ ok: false, reason: 'gh 不可用' }) })
  assert.equal(r.ok, false)
  assert.match(r.detail, /无法验证 PR/)

  r = deliveryGuard(repo, { checkPr: false })
  assert.equal(r.ok, true, r.detail)
  assert.match(r.detail, /未检查 PR/)
})

test('upstream 仍指向 platform/main：失败；push -u 改成自己的分支后通过', (t) => {
  const { repo, branch } = makeRepo(t)
  git(repo, ['branch', '--set-upstream-to=platform/main'])
  let r = deliveryGuard(repo, { prLookup: prFor(repo) })
  assert.equal(r.ok, false)
  assert.match(r.detail, /upstream 指向 platform\/main/)
  assert.match(r.detail, /git push -u platform/)

  git(repo, ['push', '-u', 'platform', branch])
  r = deliveryGuard(repo, { prLookup: prFor(repo) })
  assert.equal(r.ok, true, r.detail)
})

test('main 分支不是任务交付：失败', (t) => {
  const { repo } = makeRepo(t)
  git(repo, ['switch', 'main'])
  const r = deliveryGuard(repo, { prLookup: prFor(repo) })
  assert.equal(r.ok, false)
  assert.match(r.detail, /当前在 main/)
})

test('--merged：OPEN 仍是进行中，MERGED 才通过', (t) => {
  const { repo } = makeRepo(t)
  let r = deliveryGuard(repo, { prLookup: prFor(repo), requireMerged: true })
  assert.equal(r.ok, false)
  assert.match(r.detail, /仍是 OPEN（尚未合并）/)

  r = deliveryGuard(repo, {
    prLookup: prFor(repo, { state: 'MERGED' }),
    requireMerged: true,
  })
  assert.equal(r.ok, true, r.detail)
  assert.match(r.detail, /PR #123（MERGED）/)
  assert.match(r.detail, /PR 已合入/)

  r = deliveryGuard(repo, { checkPr: false, requireMerged: true })
  assert.equal(r.ok, false)
  assert.match(r.detail, /不能与 --no-pr 同用/)
})

test('旧 MERGED PR 的 headRefOid 不是本地新 HEAD：失败', (t) => {
  const { repo, branch } = makeRepo(t)
  const staleMergedPr = prFor(repo, { state: 'MERGED' })
  writeFileSync(join(repo, 'next.txt'), 'next\n')
  git(repo, ['add', '.'])
  git(repo, ['commit', '-m', 'feat: new head after merge'])
  git(repo, ['push', 'platform', branch])

  const r = deliveryGuard(repo, { prLookup: staleMergedPr, requireMerged: true })
  assert.equal(r.ok, false)
  assert.match(r.detail, /绑定的 head/)
  assert.match(r.detail, /不是本地 HEAD/)
})

test('PR 的 base 不是 main：失败', (t) => {
  const { repo } = makeRepo(t)
  const r = deliveryGuard(repo, { prLookup: prFor(repo, { baseRefName: 'develop' }) })
  assert.equal(r.ok, false)
  assert.match(r.detail, /base 是 develop，不是 main/)
})
