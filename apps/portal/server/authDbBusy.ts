// ============================================================================
// 「库被占用」与「库已损坏」的区分（server/authDbBusy.ts）
// ----------------------------------------------------------------------------
// 2026-12-13 生产事故：机器启动时两个门户实例同时拉起，后起的那个在
// `PRAGMA journal_mode = WAL` 上撞到前一个实例的写锁 → `database is locked`。
// 当时把**所有**打开失败都当成「库损坏」，于是：
//   ① 改名隔离（被占用 → EBUSY，失败）；
//   ② 仍然用 12/07 的备份 copyFileSync 覆盖了**正在使用的账号库**；
//   ③ 重连依旧 locked → 回退 JSON 账号表；
//   ④ users.json 早已迁走归档 → 判定「全新数据目录」→ 播种新 admin；
//   ⑤ 34 个真实账号不在在线账号表里 → 所有人登录 401「用户名或密码错误」，
//      而库里数据其实一直好好的。
//
// 结论（本文件的唯一职责）：
//   · SQLITE_BUSY / SQLITE_LOCKED 只说明「等一会儿就好」→ 重试，**绝不**动文件；
//   · 只有拿不到 BUSY/LOCKED 证据的失败才允许走「按损坏处理」的恢复流程。
//
// 拆成独立小文件的原因：authDb.ts 已超 1000 行（存量超限文件），
// 判定逻辑是纯函数 + 一个错误类型，放这里既不加深耦合也便于单测。
// 只依赖 node 内置能力，不 import 本项目任何模块（authDb 只允许依赖 auth/types）。
// ============================================================================

/** SQLite 主结果码：5 = BUSY，6 = LOCKED（扩展结果码的低 8 位就是主码） */
const SQLITE_BUSY_PRIMARY_CODES = new Set([5, 6]);

/**
 * 判定这个错误是「库被别的连接/进程占着」而不是「库坏了」。
 *
 * node:sqlite 抛出的错误带 `errcode`（扩展结果码，如 261 = SQLITE_BUSY_RECOVERY），
 * 没有 errcode 时回退看文案（跨 Node 版本/包装层都可能丢字段）。
 */
export function isDbBusyError(e: unknown): boolean {
  const errcode = (e as { errcode?: unknown } | null)?.errcode;
  if (typeof errcode === 'number' && SQLITE_BUSY_PRIMARY_CODES.has(errcode & 0xff)) return true;
  const message = String((e as Error | null)?.message ?? '');
  return /SQLITE_BUSY|SQLITE_LOCKED|database is locked|database table is locked/i.test(message);
}

/**
 * 账号库被另一个进程占用（不是损坏）。
 *
 * 上层必须让启动失败并由守护进程/运维重试，**绝不能**退回 JSON 账号表 ——
 * 那会得到一张空表并播种新 admin，等于把所有人挡在门外。
 */
export class AuthDbBusyError extends Error {
  constructor(
    readonly dbFile: string,
    readonly originalError: unknown
  ) {
    super(
      `[auth-db] 账号库被另一个进程占用（database is locked）：${dbFile}。` +
        '通常意味着还有第二个门户实例在跑或正在退出；请确认只有一个实例后重启。' +
        '本进程拒绝回退到 JSON 账号表。'
    );
    this.name = 'AuthDbBusyError';
  }
}

/** 同步睡眠：Node 没有 sleepSync，用 Atomics.wait 占满等待时间（启动阶段无需异步） */
export function sleepSync(ms: number): void {
  if (ms <= 0) return;
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}
