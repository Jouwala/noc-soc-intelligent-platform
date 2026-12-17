#!/usr/bin/env node
/** 工单统计缓存/单飞/陈旧兜底（2026-12-16）：node scripts/test-ttstatscache.mjs */
import { StatsTtlCache } from '../src/ttstatscache.js';
import { renderStats } from '../src/ttquery.js';

let pass = 0;
let fail = 0;
function check(cond, label, detail = '') {
  if (cond) { pass++; console.log(`  ✓ ${label}`); }
  else { fail++; console.log(`  ✗ ${label}${detail ? `\n      ${detail}` : ''}`); }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function deferred() {
  let resolve, reject;
  const promise = new Promise((a, b) => { resolve = a; reject = b; });
  return { promise, resolve, reject };
}

console.log('\n[1] TTL 内命中缓存');
{
  let now = 1000;
  let calls = 0;
  const cache = new StatsTtlCache({ ttlMs: 5000, staleMs: 60000, waitMs: 100, now: () => now });
  const loader = async () => { calls++; return { v: calls }; };
  const a = await cache.get('k', loader);
  now += 4999;
  const b = await cache.get('k', loader);
  check(calls === 1 && a.data.v === 1 && b.data.v === 1 && b.cached, 'TTL 内复用最近结果，不重复请求');
}

console.log('\n[2] 同时过期只发一次请求（单飞）');
{
  let now = 1000;
  let calls = 0;
  const cache = new StatsTtlCache({ ttlMs: 5000, staleMs: 60000, waitMs: 2000, now: () => now });
  const first = deferred();
  const loader = async () => { calls++; return first.promise; };
  await cache.get('k', async () => 'old'); // 先有种
  now += 10000;
  const p1 = cache.get('k', loader);
  const p2 = cache.get('k', loader);
  await sleep(5);
  first.resolve('fresh');
  const [r1, r2] = await Promise.all([p1, p2]);
  check(calls === 1, '两个并发 miss 共用同一个 inflight', `calls=${calls}`);
  check(r1.data === 'fresh' && r2.data === 'fresh', '并发双方都拿到新值');
}

console.log('\n[3] 实时查询超过等待预算时先返回旧值，后台成功后自动更新');
{
  let now = 1000;
  const cache = new StatsTtlCache({ ttlMs: 1000, staleMs: 60000, waitMs: 20, now: () => now });
  await cache.get('k', async () => 'v1');
  now += 2000;
  const slow = deferred();
  const p = cache.get('k', async () => slow.promise);
  const r = await p;
  check(r.stale === true && r.data === 'v1' && r.ageMs >= 2000, '慢查询到达等待上限前返回未过期的旧值');
  slow.resolve('v2');
  await sleep(5);
  now += 100;
  const r2 = await cache.get('k', async () => { throw new Error('不应再请求'); });
  check(r2.data === 'v2' && r2.stale === false, '后台成功后缓存被替换为新值');
}

console.log('\n[4] 实时查询失败时回退旧值；过期太久则如实抛错');
{
  let now = 1000;
  const cache = new StatsTtlCache({ ttlMs: 1000, staleMs: 5000, waitMs: 50, now: () => now });
  await cache.get('k', async () => 'v1');
  now += 2000;
  const r = await cache.get('k', async () => { throw new Error('backend down'); });
  check(r.stale === true && r.data === 'v1', '后端失败但旧值未超 staleMs → 返回旧值');
  now += 10000;
  let threw = false;
  try { await cache.get('k', async () => { throw new Error('backend down'); }); }
  catch (e) { threw = /backend down/.test(String(e)); }
  check(threw, '超过 staleMs 后不再冒充可用结果，如实抛错');
}

console.log('\n[5] 陈旧兜底结果给用户明确提示（中英）');
{
  const data = { start: '2026-12-16', end: '2026-12-16', total: 48, open: 36,
    by_severity: { P1: 1, P2: 21, P3: 8, P4: 18 }, status: 'all', cache_stale_age_ms: 23000 };
  const zh = renderStats(data, 'zh');
  const en = renderStats(data, 'en');
  check(zh.includes('约 23 秒前最近一次成功查询'), '中文回复标注旧结果年龄');
  check(en.includes('about 23s ago'), '英文回复标注旧结果年龄');
  check(!renderStats({ ...data, cache_stale_age_ms: undefined }, 'en').includes('live service is busy'),
    '正常实时结果不出现兜底提示');
}

console.log('\n[6] TTL 与 STALE 都设 0 时完全直通');
{
  let calls = 0;
  const cache = new StatsTtlCache({ ttlMs: 0, staleMs: 0, waitMs: 800 });
  await cache.get('k', async () => ++calls);
  await cache.get('k', async () => ++calls);
  check(calls === 2, '关闭缓存后每次都走实时查询');
}

console.log('\n[7] 等待期间越过 stale 上限不返回陈旧值');
{
  let now = 1000;
  let timerId = 0;
  const cache = new StatsTtlCache({
    ttlMs: 0, staleMs: 100, waitMs: 20, now: () => now,
    setTimer: (callback) => { now = 1101; callback(); return ++timerId; },
    clearTimer: () => {},
  });
  await cache.get('k', async () => 'old');
  const result = await cache.get('k', async () => 'fresh');
  check(result.data === 'fresh' && result.stale === false,
    '等待期间超过 staleMs 后继续等待实时结果');
}

console.log(`\n通过 ${pass} / 失败 ${fail}`);
process.exit(fail ? 1 : 0);
