#!/usr/bin/env node
/**
 * 规则文件 → 知识库 同步器（**幂等**：没有变化就什么都不做）。
 *
 *   node scripts/sync-kb.mjs            # 检查并同步
 *   node scripts/sync-kb.mjs --force    # 跳过「有无变化」判断，强制重建
 *   node scripts/sync-kb.mjs --dry-run  # 只报告会做什么，不执行
 *
 * ## 为什么需要它
 *
 * 知识库有两条链路会用到 TT 规则，它们的自动性是**不一样**的：
 *
 *   · 实时通道（带 TT 单号提问）：`src/tt.js` 每次起子进程跑 `tt-analyze.py`，
 *     每次都重新读 xlsx —— 规则一改，**下一个问题就用新规则**。不需要任何操作。
 *
 *   · 知识库通道（「推单规则怎么配」这类叙述题）：索引 `data/index.json` 是
 *     `npm run ingest` 生成的快照，且 bot 进程启动时一次性读进内存。规则改了
 *     但不 export + ingest + 重启，bot 会一直按旧规则回答，且**不报任何错**。
 *     2026-09-15 与 2026-10-23 各踩过一次。
 *
 * 本脚本把「export → ingest → 重启」串成一步，并由 my_app 的定时任务在每次
 * 规则采集完成后调用（见 `backend/services/whatsapp/whatsapp_kb_service.py`）。
 *
 * ## 判据：看「导出的知识正文」，不看 xlsx 的 mtime（2026-11-16 改）
 *
 * 旧实现把四份源 xlsx 的 size + mtime 拼成指纹。问题在于**规则采集每天 04:20
 * 都会重写** `eflow_TT_rules.xlsx`：mtime 天天变 → 指纹天天变 → 每天都被判成
 * 「规则更新了」：白算 6001 条向量（约 4 分钟）、每天重启一次 bot，还把
 * 「那一刻 Ollama 必须在线」变成每日固定赌注 —— 2026-11-11 / 11-12 / 11-16
 * 三次失败都是这么来的（当天规则正文其实只有一份文档真的变了）。
 *
 * 现在改成：
 *   1. 先跑导出（本地、幂等；正文没变不落盘，见 export-tt-knowledge.py::write_doc）；
 *   2. 对 knowledge/ 下全部文档算**正文哈希**（src/indexFreshness.js::hashKnowledge）；
 *   3. 与上次成功同步时存下的哈希比对：一致 → 直接退出 0（1~2 秒，不碰 Ollama）；
 *      不一致 → 预检 Ollama → ingest → 重启 bot → 写回新哈希。
 * 中途失败**不写**哈希，下一次运行会重试整套流程。
 *
 * ⚠ 指纹只覆盖**知识库正文**。如果有人手改了 knowledge/ 下的 md，正文哈希会变，
 * 本脚本会照常重建 —— 这正是我们想要的行为（旧实现查不出手改，只能靠 bot 的
 * `ping` 报「磁盘知识比索引新」）。
 *
 * ## 失败时的报错要求（2026-11-16）
 *
 * 失败行必须带 **Ollama 地址**（如 http://192.168.100.27:11434）。my_app 的
 * auto_retry（backend/services/auto_retry.py）会从错误文本里提 host:port 做 TCP
 * 探测门控：嵌入机不可达时**跳过重试且不烧重试额度**，等它恢复后立刻重投。
 * 这是「凌晨 Ollama 不在线 → 知识库陈旧一整天」的自愈路径：2026-11-16 04:35
 * 那次失败后 2 次自动重试在 1 小时内烧光，知识库一直陈旧到第二天。
 *
 * ## 退出码
 *
 *   0 已同步 / 无需同步    1 同步失败（调用方据此把任务标记为失败）
 */
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync, writeFileSync, statSync, mkdirSync, unlinkSync, openSync, writeSync, closeSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { scanKnowledge, diffIndex, hashKnowledge } from '../src/indexFreshness.js';
import { myAppDir, RULE_SOURCE_FILES } from '../src/myAppPaths.js';
import { resolvePython } from '../src/pythonPath.js';
import { CONFIG } from '../src/config.js';
import { healthCheck } from '../src/ollama.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '..');
const STATE_PATH = join(ROOT, 'data', 'kb_sync_state.json');
const INDEX_PATH = join(ROOT, 'data', 'index.json');
const KNOWLEDGE_DIR = join(ROOT, 'knowledge');

const FORCE = process.argv.includes('--force');
const DRY_RUN = process.argv.includes('--dry-run');

/**
 * 计算规则源文件指纹；任一文件缺失返回 ok=false（调用方据此判定不可同步）。
 *
 * ⚠ 这个指纹**只用来判断「源文件在不在」和打印排查线索**，不再参与「要不要重建」
 * 的决策（那个决策看知识正文哈希，见文件头）。规则源清单与路径解析都在
 * `src/myAppPaths.js` —— 与 ping 的鲜度检测共用同一份事实。
 */
function computeSourceFingerprint(myAppDir) {
  const parts = [];
  for (const segs of RULE_SOURCE_FILES) {
    const full = join(myAppDir, ...segs);
    if (!existsSync(full)) return { ok: false, missing: segs.join('/') };
    const st = statSync(full);
    parts.push(`${segs[segs.length - 1]}:${st.size}:${Math.round(st.mtimeMs)}`);
  }
  return { ok: true, fingerprint: parts.join('|'), parts };
}

/**
 * 派生规则源 —— 不是从 eFlow 采集来的，而是 my_app 从 `app.eflow_tt` 现算出来的。
 *
 * 前三份规则表由采集任务每天/每 3 天重写；这一份**没有任何任务自动重建**，
 * 只落在被 `.gitignore` 挡住的 `data/` 下。新克隆的仓库天然没有它，误删、
 * data/ 清理、换机都会让它消失 —— 而 `RULE_SOURCE_FILES` 把它当必需源，
 * 少一个就三个 `whatsapp_kb_sync_*` 任务一起失败（2026-11-21~22 实测：
 * 文件被删后知识库同步整夜 100% 失败，bot 一直按旧规则回答且没人察觉）。
 *
 * 所以缺了就地重新生成，而不是直接判失败 —— 生成器本来就是幂等的。
 */
const DERIVED_SOURCE = ['data', 'eflow_tt_alarm_code_distinct.xlsx'];
const DERIVED_GENERATOR = ['tools', 'export_eflow_tt_alarm_codes.py'];

/**
 * 补回缺失的派生规则源；返回 {ok, error}。**只在文件缺失时调用**。
 *
 * 生成失败不在这里抛出：让调用方统一走 computeSourceFingerprint 的
 * 「缺哪个文件 + 怎么补」报错路径，避免两处各说一套。
 */
function regenerateDerivedSource(myAppDir) {
  const target = join(myAppDir, ...DERIVED_SOURCE);
  if (existsSync(target)) return { ok: true, regenerated: false };
  const generator = join(myAppDir, ...DERIVED_GENERATOR);
  if (!existsSync(generator)) {
    return { ok: false, error: `生成脚本不存在：${generator}` };
  }
  console.log(`\n! 派生规则源缺失，尝试现生成：${DERIVED_SOURCE.join('/')}`);
  const r = spawnSync(resolvePython(), [generator], {
    cwd: myAppDir,
    stdio: 'inherit',
    timeout: 180_000,
    env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
  });
  if (r.error) {
    return { ok: false, error: `生成脚本启动失败：${r.error.message}` };
  }
  if ((r.status ?? 1) !== 0) {
    return { ok: false, error: `生成脚本失败（exit=${r.status ?? 1}）` };
  }
  if (!existsSync(target)) {
    // 退出 0 却没产出 = 生成器与路径约定分叉了，不能当成功
    return { ok: false, error: '生成脚本退出 0 但没有产出文件' };
  }
  console.log(`✓ 已生成 ${DERIVED_SOURCE.join('/')}`);
  return { ok: true, regenerated: true };
}

function readState() {
  try {
    return JSON.parse(readFileSync(STATE_PATH, 'utf8'));
  } catch {
    return {};
  }
}

function writeState(obj) {
  mkdirSync(dirname(STATE_PATH), { recursive: true });
  writeFileSync(STATE_PATH, JSON.stringify(obj, null, 2) + '\n', 'utf8');
}

// ---------------------------------------------------------------- #
// 互斥锁
// ---------------------------------------------------------------- #

const LOCK_PATH = join(ROOT, 'data', 'kb_sync.lock');
/** 超过这个时长视为「上一轮已死」，可以抢锁重建。 */
const LOCK_STALE_MS = 30 * 60 * 1000;

function isPidAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

/**
 * 抢同步锁。抢不到返回 null（调用方直接按成功退出）。
 *
 * ## 为什么需要（2026-12-10 复盘）
 *
 * 三个 `whatsapp_kb_sync_*` 任务会在各自规则采集完成后各自触发一次同步。
 * 规则一变，三个任务常常在同一分钟里同时判定「需要重建」，于是三个
 * `npm run ingest` 并发往同一个 `data/index.json` 写 79MB，互相拖慢：
 * 单次全量重建从约 8 分钟被拖到 30 分钟以上，三个全部 420s 超时；
 * 而超时又都不写回同步状态 —— 下一轮继续三个一起重建。
 *
 * 有了锁，只有第一个真正干活，后两个立刻退出（按 skipped 记账），
 * 既不会重复烧向量，也不会互相踩写索引。
 *
 * ## 锁必须原子创建（2026-12-11 审核指出）
 *
 * 旧写法是「先 readFileSync 看有没有锁，再 writeFileSync 覆盖写」——两步之间没有
 * 互斥：三个任务同一分钟启动时，两个进程可以同时读到「无锁/残留锁」，然后双双
 * `writeFileSync` 建锁成功、一起进入重建，锁等于没加。所以建锁一律走
 * `openSync(path, 'wx')`（O_CREAT|O_EXCL）：操作系统保证同一路径只有一个创建者，
 * 失败方拿到 EEXIST，再按 pid 存活 / 30 分钟过期判残留，清理后重试一次独占创建。
 */
function tryCreateLock() {
  try {
    const fd = openSync(LOCK_PATH, 'wx');
    try {
      writeSync(fd, JSON.stringify({ pid: process.pid, startedAt: new Date().toISOString() }), null, 'utf8');
    } finally {
      closeSync(fd);
    }
    return true;
  } catch (err) {
    if (err && err.code === 'EEXIST') return false;
    throw err;
  }
}

function acquireLock() {
  mkdirSync(dirname(LOCK_PATH), { recursive: true });
  if (tryCreateLock()) return { pid: process.pid };

  // 锁已存在：先读原始内容（后面删残留时按它比对，避免误删别人刚建的锁）
  let raw = null;
  try {
    raw = readFileSync(LOCK_PATH, 'utf8');
  } catch {
    raw = null;
  }
  if (raw === null) {
    // 刚好被别人释放 → 直接再抢一次
    if (tryCreateLock()) return { pid: process.pid };
    console.log('! 抢锁失败（另一进程同一时刻建锁成功），本轮跳过');
    return null;
  }

  let prev = null;
  try {
    prev = JSON.parse(raw);
  } catch {
    prev = null; // 损坏的锁文件：读不出 pid，不能让它永久挡住同步
  }
  if (prev) {
    const age = Date.now() - Date.parse(prev.startedAt || 0);
    if (Number.isFinite(age) && age >= 0 && age < LOCK_STALE_MS && isPidAlive(prev.pid)) {
      console.log(`! 另一轮知识库同步正在进行（pid=${prev.pid}，开始于 ${prev.startedAt}），本轮跳过`);
      return null;
    }
    console.log(`! 清理上一轮残留的同步锁（pid=${prev.pid ?? '?'}，开始于 ${prev.startedAt ?? '?'}）`);
  } else {
    console.log('! 清理损坏的同步锁（读不出 pid）');
  }

  // 删残留之前再读一次：内容没变才删（两次之间若已被别人重新建锁，就不是我们的残留）
  try {
    if (readFileSync(LOCK_PATH, 'utf8') === raw) unlinkSync(LOCK_PATH);
  } catch {
    /* 已经被删了 → 交给下面独占创建裁决 */
  }

  if (tryCreateLock()) return { pid: process.pid };
  console.log('! 抢锁失败（另一进程同一时刻建锁成功），本轮跳过');
  return null;
}

function releaseLock() {
  try {
    const cur = JSON.parse(readFileSync(LOCK_PATH, 'utf8'));
    // 只删自己的锁：抢锁失败的一方不能把正在干活那轮的锁删掉
    if (cur.pid !== process.pid) return;
    unlinkSync(LOCK_PATH);
  } catch {
    /* 没锁 / 已被清 → 什么都不用做 */
  }
}

/** 运行中的 bot 是不是在这个索引建好之后才启动的（= 内存里已经是这份索引）。 */
function botStartedAfter(iso) {
  try {
    const lock = JSON.parse(readFileSync(join(ROOT, 'data', 'bot.lock'), 'utf8'));
    const at = Date.parse(lock.at || 0);
    const built = Date.parse(iso || 0);
    if (!Number.isFinite(at) || !Number.isFinite(built) || at < built) return false;
    return isPidAlive(lock.pid);
  } catch {
    return false;
  }
}

/** 用 my_app 的解释器跑 Python 脚本（与 run-py.mjs 同一条路径）。 */
function runPy(scriptName, extraArgs = []) {
  const r = spawnSync(
    process.execPath,
    [join(HERE, 'run-py.mjs'), scriptName, ...extraArgs],
    { cwd: ROOT, stdio: 'inherit', env: { ...process.env, PYTHONIOENCODING: 'utf-8' } }
  );
  return r.status ?? 1;
}

function runNpm(script) {
  const isWin = process.platform === 'win32';
  const r = spawnSync(isWin ? 'npm.cmd' : 'npm', ['run', script], {
    cwd: ROOT,
    stdio: 'inherit',
    shell: isWin,
    env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
  });
  return r.status ?? 1;
}

/**
 * 重启 bot 进程。
 *
 * 走 `autostart.ps1`：它同时处理「stop 旧进程」与「start 新进程 + 等连上」，
 * 并且在计划任务 WhatsAppKB_Bot_EnsureRunning 同时存在时不会起出两份
 * （脚本自己判活：已有健康进程时直接复用）。
 *
 * @returns {number} 0 = 成功
 */
function restartBot() {
  const isWin = process.platform === 'win32';
  if (!isWin) {
    console.warn('! 非 Windows 平台，跳过 bot 重启（请手动重启）');
    return 0;
  }
  const stop = spawnSync(
    'powershell.exe',
    ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', join(ROOT, 'autostart.ps1'), '-Stop'],
    { cwd: ROOT, stdio: 'inherit' }
  );
  if ((stop.status ?? 1) !== 0) return stop.status ?? 1;
  const start = spawnSync(
    'powershell.exe',
    ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', join(ROOT, 'autostart.ps1')],
    { cwd: ROOT, stdio: 'inherit' }
  );
  return start.status ?? 1;
}

/** 索引与磁盘知识是否一致（重启后核对，确认新索引真的被加载）。 */
function checkIndexFresh() {
  try {
    const meta = JSON.parse(readFileSync(INDEX_PATH, 'utf8')).meta;
    const diff = diffIndex(meta, scanKnowledge(KNOWLEDGE_DIR, ROOT));
    return { ok: diff.ok, diff, meta };
  } catch (err) {
    return { ok: false, error: err.message };
  }
}

async function main() {
  const appDir = myAppDir();
  if (!appDir) {
    console.error('✗ 找不到 my_app 目录（可设 MY_APP_DIR 覆盖）');
    return 1;
  }
  console.log(`my_app 目录：${appDir}`);

  // 三条 whatsapp_kb_sync_* 会各自在规则采集后触发：只让第一个真正干活，
  // 其余立刻按成功退出（详见 acquireLock 的注释）
  if (!DRY_RUN) {
    if (!acquireLock()) return 0;
    process.on('exit', releaseLock);
  }

  let fp = computeSourceFingerprint(appDir);
  if (!fp.ok) {
    // 派生源（告警码字典）不是采集产物，缺了可以就地补 —— 先试一次，再判失败。
    // 另外三份来自 eFlow 采集任务，补不出来，直接报「先跑采集」。
    // dry-run 承诺「不落盘」，所以只说明「实际运行会补」，不在这里写文件。
    if (fp.missing === DERIVED_SOURCE.join('/')) {
      if (DRY_RUN) {
        console.log(
          `! [dry-run] 派生规则源缺失：实际运行会先自动生成（${DERIVED_SOURCE.join('/')}），本次不落盘`
        );
      } else {
        const heal = regenerateDerivedSource(appDir);
        if (!heal.ok) {
          console.error(`✗ 派生规则源缺失且无法重建：${heal.error}`);
        } else {
          fp = computeSourceFingerprint(appDir);
        }
      }
    }
  }
  if (!fp.ok) {
    // 缺源文件 = 采集任务可能还没跑过或盘断了。**不改动知识库**：
    // 导出脚本对缺文件会「跳过」，若此时重建索引，
    // 会把已有的那份 md 内容原样留下、却把索引整体重算一遍，得不偿失。
    console.error(`✗ 规则源文件缺失：${fp.missing}`);
    // 分开说：采集源等任务，派生源等生成器 —— 否则运维会去翻不存在的采集任务。
    if (fp.missing === DERIVED_SOURCE.join('/')) {
      console.error(`  这是派生文件（由 app.eflow_tt 现算），可手动补：`);
      console.error(`    cd ${appDir}`);
      console.error(`    python ${DERIVED_GENERATOR.join('/')}`);
    } else {
      console.error('  知识库未改动。请先执行 eFlow 规则采集任务。');
    }
    return 1;
  }

  // ---- 1. 导出（本地、幂等；正文没变的文件不重写，mtime 保持不变）----
  if (DRY_RUN) {
    console.log('\n[1/4] (dry-run) 跳过导出');
  } else {
    console.log('\n[1/4] 导出知识文档…');
    const exportCode = runPy('export-tt-knowledge.py');
    if (exportCode !== 0) {
      console.error(`✗ 导出失败（exit=${exportCode}），知识库未改动`);
      return 1;
    }
  }

  // ---- 2. 知识库正文指纹 ----
  let snap;
  try {
    const files = scanKnowledge(KNOWLEDGE_DIR, ROOT);
    if (!files.length) {
      console.error(`✗ ${KNOWLEDGE_DIR} 下没有可入库的知识文件`);
      return 1;
    }
    snap = { files, hash: hashKnowledge(files, ROOT) };
  } catch (err) {
    console.error(`✗ 读取知识库文件失败（正文哈希算不出来）：${err.message}`);
    return 1;
  }

  const state = readState();
  if (!FORCE && state.knowledgeHash && state.knowledgeHash === snap.hash) {
    // 正文与上次成功同步时一致 —— 绝大多数日子走到这里就结束，完全不碰 Ollama。
    const fresh = checkIndexFresh();
    if (fresh.ok) {
      // 仍然要刷新 syncedAt（不重建索引）。理由：`src/ruleSourceFreshness.js` 拿
      // 「四个规则源 xlsx 的最新 mtime」与这里的 syncedAt 比，判断「规则表是不是比
      // 知识库新」。规则采集每天 04:20 都会重写 xlsx（mtime 必变、正文往往没变），
      // 若跳过时不动 syncedAt，bot 的 ping 会从 04:20 起一直误报「规则表比知识库新」
      // —— 把「没变化」说成「没同步」，正是这条链路要避免的误报。
      writeState({
        ...state,
        knowledgeHash: snap.hash,
        files: snap.files.length,
        sourceFingerprint: fp.fingerprint,
        syncedAt: new Date().toISOString(),
      });
      console.log(`\n✓ 知识库正文未变化，跳过同步（${snap.files.length} 个文件；--force 可强制重建）`);
      return 0;
    }
    console.log('\n! 正文未变化，但索引与磁盘知识不一致，仍需重建：');
    console.log(`  ${JSON.stringify(fresh.diff || fresh.error)}`);
  }

  // ---- 2.5 索引已经是按当前正文建好的？----
  // 上一轮 ingest 跑完、收尾却没走完（被 420s 超时杀掉 / 重启 bot 失败 / 进程被回收）时，
  // 同步状态不会写回，于是每一轮都重算全部向量。实测一次全量约 8 分钟，超过 420s 上限
  // → 又超时 → 又不写状态，形成死循环（2026-12-10 三个任务连续失败正是这个循环）。
  // 索引与磁盘一致（size+mtime 都对得上）就说明当前正文已经入库，跳过重建。
  if (!FORCE) {
    const fresh = checkIndexFresh();
    if (fresh.ok && fresh.meta?.builtAt) {
      if (DRY_RUN) {
        console.log(
          `[dry-run] 索引已是按当前知识库建好的（${fresh.meta.chunks} 块，builtAt ${fresh.meta.builtAt}）：实际运行只补写同步状态，不重建`
        );
        return 0;
      }
      console.log(`索引已是按当前知识库建好的（${fresh.meta.chunks} 块，builtAt ${fresh.meta.builtAt}）`);
      console.log('  上一轮重建已完成但同步状态没写回 → 本轮不重算向量，只补状态');
      if (botStartedAfter(fresh.meta.builtAt)) {
        console.log('  运行中的 bot 启动晚于该索引，已加载同一份，无需重启');
      } else {
        console.log('  重启 bot 以确认加载的是这份索引…');
        const code = restartBot();
        if (code !== 0) {
          console.error(`✗ bot 重启失败（exit=${code}），同步状态未写回；下一轮会重试`);
          return 1;
        }
      }
      writeState({
        knowledgeHash: snap.hash,
        files: snap.files.length,
        sourceFingerprint: fp.fingerprint,
        syncedAt: new Date().toISOString(),
        chunks: fresh.meta?.chunks ?? null,
      });
      console.log('✓ 知识库同步完成（复用已有索引）');
      return 0;
    }
  }

  if (DRY_RUN) {
    console.log('[dry-run] 将执行：ingest → 重启 bot');
    return 0;
  }

  // ---- 3. 预检 Ollama：失败行必须带地址，供 my_app 的 auto_retry 探测门控 ----
  console.log('\n[2/4] 预检 Ollama 嵌入服务…');
  let health;
  try {
    health = await healthCheck();
  } catch (err) {
    // 「不可达或超时」是有意选的措辞：这两个词在 my_app 的
    // backend/services/auto_retry.py::NETWORK_ERROR_KEYS 里，配合地址才会走
    // TCP 探测门控（目标不可达时不消耗重试额度）。node 的 fetch 在连接被拒时
    // 只报一句 `fetch failed`，不含任何网络关键字 —— 实测那样会被归成 unknown，
    // 又退回「1 小时内烧光 2 次额度」的老路。
    console.error(`✗ 索引未重建：Ollama 嵌入服务不可达或超时（${CONFIG.ollamaUrl}）—— ${err.message}`);
    console.error('  知识文档已导出，索引仍是旧版；下一次运行会重试。');
    return 1;
  }
  if (!health.embedModelPresent) {
    // 与「不可达」区分开：端口是通的，重试也不会长出模型，必须人工 ollama pull。
    console.error(`✗ 索引未重建：缺少嵌入模型 ${CONFIG.embedModel}（${CONFIG.ollamaUrl}），请先 ollama pull`);
    return 1;
  }
  console.log(`  ✓ ${CONFIG.embedModel} 就位（${CONFIG.ollamaUrl}）`);

  // ---- 4. 重建索引 ----
  console.log('\n[3/4] 重建索引…');
  const ingestCode = runNpm('ingest');
  if (ingestCode !== 0) {
    // 地址必须留在这一行：它同时是给人看的线索和 auto_retry 的探测目标。
    console.error(`✗ 索引重建失败（exit=${ingestCode}）：Ollama 嵌入服务 ${CONFIG.ollamaUrl} 不可用或超时`);
    console.error('  index.json 可能已损坏，请检查后手动重跑 npm run ingest');
    return 1;
  }

  console.log('\n[4/4] 重启 bot 以加载新索引…');
  const restartCode = restartBot();
  if (restartCode !== 0) {
    console.error(`✗ bot 重启失败（exit=${restartCode}）`);
    console.error('  新索引已写好，但**跑着的进程仍用旧索引**。请手动执行：');
    console.error('    powershell -File autostart.ps1 -Stop');
    console.error('    powershell -File autostart.ps1');
    // 不写指纹：下次运行会重试整个流程
    return 1;
  }

  const fresh = checkIndexFresh();
  if (!fresh.ok) {
    console.warn('! 索引与磁盘知识仍不一致，请人工核对：', JSON.stringify(fresh.diff || fresh.error));
  } else {
    console.log(`✓ 索引新鲜（${fresh.meta?.chunks} 块 / ${fresh.meta?.files} 个文件）`);
  }

  writeState({
    // 决策依据：知识正文哈希（见文件头「判据」）
    knowledgeHash: snap.hash,
    files: snap.files.length,
    // 仅作排查线索：这次重建时源 xlsx 是什么状态
    sourceFingerprint: fp.fingerprint,
    syncedAt: new Date().toISOString(),
    chunks: fresh.meta?.chunks ?? null,
  });
  console.log('\n✓ 知识库同步完成');
  return 0;
}

main()
  .then((code) => process.exit(code))
  .catch((err) => {
    console.error(`\n意外错误：${err.stack || err.message}`);
    process.exit(1);
  });
