#!/usr/bin/env node
/**
 * src/waAuthState.js（原子凭据存储）的离线单测。
 *
 * 2026-12-28 事故：notify.js 的 creds.json 被写门狗在 saveCreds 写入瞬间强杀，
 * 截成 0 字节，之后每次重连都 code=408。这里验证原子写与 .bak 自愈。
 */
import { mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { useAtomicMultiFileAuthState, parseCredsText } from '../src/waAuthState.js';

let pass = 0;
let fail = 0;
function check(cond, label) {
  if (cond) {
    pass++;
    console.log(`  ✓ ${label}`);
  } else {
    fail++;
    console.log(`  ✗ ${label}`);
  }
}

const roots = [];
async function freshDir() {
  const dir = await mkdtemp(join(tmpdir(), 'wa-auth-test-'));
  roots.push(dir);
  return dir;
}

try {
  // ---- 正常保存 + 上一次有效凭据备份 ----
  const dir = await freshDir();
  const first = await useAtomicMultiFileAuthState(dir);
  first.state.creds.me = { id: '111@s.whatsapp.net', name: 'first' };
  await first.saveCreds();
  let onDisk = parseCredsText(await readFile(join(dir, 'creds.json'), 'utf8'));
  check(onDisk?.me?.name === 'first', 'saveCreds 正常写入 creds.json');

  first.state.creds.me = { id: '222@s.whatsapp.net', name: 'second' };
  await first.saveCreds();
  onDisk = parseCredsText(await readFile(join(dir, 'creds.json'), 'utf8'));
  const bak = parseCredsText(await readFile(join(dir, 'creds.json.bak'), 'utf8'));
  check(onDisk?.me?.name === 'second', '第二次保存后 creds.json 是新值');
  check(bak?.me?.name === 'first', '覆盖前把上一份有效 creds 备份到 .bak');
  check(!(await readdir(dir)).some((f) => f.endsWith('.tmp')), '原子写后不残留临时文件');

  // ---- creds.json 被截成 0 字节：从 .bak 恢复 ----
  await writeFile(join(dir, 'creds.json'), '', 'utf8');
  const logs = [];
  const recovered = await useAtomicMultiFileAuthState(dir, { log: (l) => logs.push(l) });
  check(recovered.state.creds.me?.name === 'first', '空 creds.json 自动从 .bak 恢复');
  check(parseCredsText(await readFile(join(dir, 'creds.json'), 'utf8'))?.me?.name === 'first', '恢复后 creds.json 已重写为有效 JSON');
  check((await readdir(dir)).some((f) => f.startsWith('creds.json.corrupt-')), '坏文件改名保留为证据');
  check(logs.some((l) => l.includes('无法解析')), '记录了凭据损坏日志');

  // ---- 没有 .bak：按首次登录处理（等待扫码），不再拿着坏凭据空转 ----
  const dir2 = await freshDir();
  await writeFile(join(dir2, 'creds.json'), '{"truncated":', 'utf8');
  const initial = await useAtomicMultiFileAuthState(dir2);
  check(Boolean(initial.state.creds?.noiseKey), '无可用备份时初始化为全新凭据');
  check((await readdir(dir2)).some((f) => f.startsWith('creds.json.corrupt-')), '无备份时坏文件也被移走');
  check(!(await readdir(dir2)).includes('creds.json'), '无备份时不再留下损坏的 creds.json');

  // ---- 损坏的当前文件不能覆盖旧的好备份 ----
  const dir3 = await freshDir();
  const third = await useAtomicMultiFileAuthState(dir3);
  third.state.creds.me = { id: '333@s.whatsapp.net', name: 'good' };
  await third.saveCreds();
  third.state.creds.me = { id: '444@s.whatsapp.net', name: 'newer' };
  await third.saveCreds();
  await writeFile(join(dir3, 'creds.json'), '', 'utf8');
  await third.saveCreds();
  check(parseCredsText(await readFile(join(dir3, 'creds.json.bak'), 'utf8'))?.me?.name === 'good', '当前文件损坏时保留原 .bak');
  check(parseCredsText(await readFile(join(dir3, 'creds.json'), 'utf8'))?.me?.name === 'newer', '新写入的 creds 仍完整可解析');

  // ---- keys 读写删 + 并发保存不产生半截文件 ----
  const dir4 = await freshDir();
  const fourth = await useAtomicMultiFileAuthState(dir4);
  await fourth.state.keys.set({ 'pre-key': { 1: { key: 'v1' }, 2: { key: 'v2' } } });
  const keys = await fourth.state.keys.get('pre-key', ['1', '2', 'missing']);
  check(keys['1']?.key === 'v1' && keys['2']?.key === 'v2', 'keys.set/get 往返一致');
  check(keys['missing'] === null, '不存在的 key 返回 null');
  await fourth.state.keys.set({ 'pre-key': { 1: null } });
  const afterDelete = await fourth.state.keys.get('pre-key', ['1']);
  check(afterDelete['1'] === null, 'keys.set(null) 删除 key 文件');

  fourth.state.creds.me = { id: '555@s.whatsapp.net' };
  await Promise.all(Array.from({ length: 20 }, () => fourth.saveCreds()));
  const list4 = await readdir(dir4);
  check(!list4.some((f) => f.endsWith('.tmp')), '并发保存后不残留临时文件');
  check(parseCredsText(await readFile(join(dir4, 'creds.json'), 'utf8'))?.me?.id === '555@s.whatsapp.net', '并发保存后 creds.json 仍是完整 JSON');
} finally {
  for (const dir of roots) await rm(dir, { recursive: true, force: true });
}

console.log(`\n${pass} passed, ${fail} failed`);
if (fail) process.exit(1);
