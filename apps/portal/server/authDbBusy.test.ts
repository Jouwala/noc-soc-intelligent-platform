/**
 * 「被占用」与「已损坏」的区分回归测试（2026-12-13 生产事故）。
 *
 * 事故：重启时两个门户实例并存，后起的那个在 `PRAGMA journal_mode = WAL` 上撞锁
 *  → `database is locked` → 被当成「库损坏」→ 用 12/07 的备份覆盖了在用账号库
 *  → 回退 JSON 读到空表并播种新 admin → 34 个真实账号全部登录 401。
 *
 * 这里只测判定函数本身（纯函数、不碰磁盘）：
 *   · SQLite 的 BUSY(5) / LOCKED(6) 及其扩展码（261/262/517…）必须判为「占用」；
 *   · CORRUPT(11) / NOTADB(26) 等必须判为「不是占用」，仍走损坏恢复流程。
 *
 * 运行：npm test（已登记到 apps/portal/package.json）。
 */
import assert from 'node:assert/strict';
import test from 'node:test';
import { isDbBusyError } from './authDbBusy';

function sqliteError(message: string, errcode: number): Error {
  return Object.assign(new Error(message), { code: 'ERR_SQLITE_ERROR', errcode });
}

test('扩展码 261（SQLITE_BUSY_RECOVERY）判为占用', () => {
  assert.equal(isDbBusyError(sqliteError('database is locked', 261)), true);
});

test('主码 5（SQLITE_BUSY）与 6（SQLITE_LOCKED）判为占用', () => {
  assert.equal(isDbBusyError(sqliteError('database is locked', 5)), true);
  assert.equal(isDbBusyError(sqliteError('database table is locked', 6)), true);
});

test('扩展码 262 / 517（LOCKED_SHAREDCACHE / BUSY_SNAPSHOT）判为占用', () => {
  assert.equal(isDbBusyError(sqliteError('locked', 262)), true);
  assert.equal(isDbBusyError(sqliteError('busy', 517)), true);
});

test('只有 message 没有 errcode 时仍按文案识别', () => {
  assert.equal(isDbBusyError(new Error('database is locked')), true);
  assert.equal(isDbBusyError(new Error('SQLITE_BUSY: cannot start a transaction')), true);
});

test('CORRUPT(11) / NOTADB(26) 不是「占用」，必须继续走损坏恢复', () => {
  assert.equal(isDbBusyError(sqliteError('database disk image is malformed', 11)), false);
  assert.equal(isDbBusyError(sqliteError('file is not a database', 26)), false);
});

test('无关错误不是「占用」', () => {
  assert.equal(isDbBusyError(new Error('ENOENT: no such file or directory')), false);
  assert.equal(isDbBusyError(undefined), false);
  assert.equal(isDbBusyError(null), false);
});
