/**
 * Baileys 多文件凭据存储的原子写版本。
 *
 * 为什么不用库自带的 `useMultiFileAuthState`（2026-12-28 事故）：
 *   它写 `creds.json` 用的是 `writeFile(filePath, ...)` —— 先以 'w' 截断原文件再写。
 *   看门狗在凭据更新（`creds.update` → `saveCreds`）的瞬间强杀进程，就会留下一个
 *   0 字节的 `creds.json`；之后每次重连都拿不到有效凭据，握手超时 code=408，
 *   账号看起来「还在掉线」，实际是凭据已被写坏。
 *
 * 这里做三件事（接口与 `useMultiFileAuthState(folder)` 完全一致）：
 *   1. 所有 JSON（creds 与各 key 文件）先写同目录临时文件，再 `rename` 原子替换；
 *   2. 每次写 creds 前，把「当前这份能解析的 creds」备份到 `creds.json.bak`；
 *   3. 启动时若 `creds.json` 空/损坏，自动从 `creds.json.bak` 恢复；
 *      损坏的原文件改名保留为 `creds.json.corrupt-<时间戳>` 作为证据；
 *      没有可用备份时按首次登录处理（需要重新扫码），不再拿着坏凭据空转。
 *
 * 注意：`creds.json.bak` 与 `creds.json` 含会话密钥，严禁入库（`data/` 已被 gitignore）。
 */
import { BufferJSON, initAuthCreds, proto } from 'baileys';
import { mkdir, readFile, unlink, writeFile, rename } from 'node:fs/promises';
import { basename, join } from 'node:path';

/** 与 Baileys 的 fixFileName 保持一致：/ → __，: → -。 */
export function fixAuthFileName(file) {
  return file?.replace(/\//g, '__')?.replace(/:/g, '-');
}

/**
 * 解析并校验 creds 文本；空串、截断、非对象、缺关键密钥字段一律返回 null，不抛异常。
 *
 * 不能只判「是 JSON 对象」：Disk 上出现 `{}`（例如进程在截断后又被写回空对象）
 * 时若不判无效，就会拿它当有效 creds 继续握手，并在下一次 saveCreds 前把
 * 好的 `creds.json.bak` 覆盖成 `{}`，自愈网被毒化（Muse 1 审核 2026-12-28）。
 * 有效凭据必须至少带噪声密钥、签名身份密钥的私钥部分和 registrationId。
 */
export function parseCredsText(text) {
  if (typeof text !== 'string' || !text.trim()) return null;
  try {
    const data = JSON.parse(text, BufferJSON.reviver);
    if (!data || typeof data !== 'object' || Array.isArray(data)) return null;
    const valid =
      data.noiseKey &&
      typeof data.noiseKey === 'object' &&
      data.noiseKey.private &&
      data.signedIdentityKey &&
      typeof data.signedIdentityKey === 'object' &&
      data.signedIdentityKey.private &&
      Number.isFinite(data.registrationId);
    return valid ? data : null;
  } catch {
    return null;
  }
}

async function writeAtomic(filePath, text) {
  const tmp = `${filePath}.${process.pid}.${Date.now()}.${Math.random().toString(36).slice(2)}.tmp`;
  try {
    await writeFile(tmp, text, 'utf8');
    // rename 覆盖目标：同分区原子替换，强杀最多丢掉这一次写入，不会留下半截文件。
    await rename(tmp, filePath);
  } catch (err) {
    await unlink(tmp).catch(() => {});
    throw err;
  }
}

export async function useAtomicMultiFileAuthState(folder, { log = () => {} } = {}) {
  await mkdir(folder, { recursive: true });

  // 每个文件一条串行队列：同一进程里并发 saveCreds / keys.set 不会互相穿插。
  const tails = new Map();
  const withLock = (filePath, fn) => {
    const prev = tails.get(filePath) || Promise.resolve();
    const run = prev.then(fn, fn);
    tails.set(filePath, run.catch(() => {}));
    return run;
  };

  const credsPath = join(folder, 'creds.json');
  const backupPath = join(folder, 'creds.json.bak');

  /** 把当前仍可解析的 creds.json 备份到 .bak（坏了就不覆盖旧备份）。 */
  async function backupCurrentCreds() {
    const current = await readFile(credsPath, 'utf8').catch(() => null);
    if (current === null || !parseCredsText(current)) return;
    await writeAtomic(backupPath, current);
  }

  async function writeData(data, file) {
    const filePath = join(folder, fixAuthFileName(file));
    return withLock(filePath, async () => {
      const text = JSON.stringify(data, BufferJSON.replacer);
      if (file === 'creds.json') {
        // 备份是 best-effort：失败只记日志，绝不能阻断主凭据写入。
        // 否则磁盘/权限瞬时错误会让 Baileys 的 saveCreds 抛出，拖垮守护进程。
        try {
          await backupCurrentCreds();
        } catch (err) {
          log(`! 备份 creds.json.bak 失败（继续写入主文件）：${err?.message || err}`);
        }
        await writeAtomic(filePath, text);
        return;
      }
      await writeAtomic(filePath, text);
    });
  }

  async function readData(file) {
    const filePath = join(folder, fixAuthFileName(file));
    return withLock(filePath, async () => {
      try {
        return JSON.parse(await readFile(filePath, 'utf8'), BufferJSON.reviver);
      } catch {
        return null;
      }
    });
  }

  async function removeData(file) {
    const filePath = join(folder, fixAuthFileName(file));
    return withLock(filePath, async () => {
      await unlink(filePath).catch(() => {});
    });
  }

  // 启动：读 creds；损坏则先尝试 .bak，恢复不了就按首次登录（等待扫码）。
  let creds = null;
  const credsText = await readFile(credsPath, 'utf8').catch(() => null);
  if (credsText !== null) {
    creds = parseCredsText(credsText);
    if (!creds) {
      const corruptPath = `${credsPath}.corrupt-${Date.now()}`;
      await rename(credsPath, corruptPath).catch(() => {});
      log(`! creds.json 无法解析（${credsText.length} 字节），已另存为 ${basename(corruptPath)}`);
    }
  } else {
    log('! creds.json 不存在，尝试从 .bak 恢复或按首次登录处理');
  }

  if (!creds) {
    const backupText = await readFile(backupPath, 'utf8').catch(() => null);
    const backup = backupText ? parseCredsText(backupText) : null;
    if (backup) {
      creds = backup;
      await writeAtomic(credsPath, backupText);
      log('✓ creds.json 已从 creds.json.bak 恢复');
    }
  }
  if (!creds) creds = initAuthCreds();

  return {
    state: {
      creds,
      keys: {
        get: async (type, ids) => {
          const data = {};
          await Promise.all(
            ids.map(async (id) => {
              let value = await readData(`${type}-${id}.json`);
              if (type === 'app-state-sync-key' && value) {
                value = proto.Message.AppStateSyncKeyData.fromObject(value);
              }
              data[id] = value;
            }),
          );
          return data;
        },
        set: async (data) => {
          const tasks = [];
          for (const category in data) {
            for (const id in data[category]) {
              const value = data[category][id];
              const file = `${category}-${id}.json`;
              tasks.push(value ? writeData(value, file) : removeData(file));
            }
          }
          await Promise.all(tasks);
        },
      },
    },
    saveCreds: async () => writeData(creds, 'creds.json'),
  };
}
