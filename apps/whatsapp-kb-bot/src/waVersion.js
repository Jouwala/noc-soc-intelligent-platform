/**
 * 解析本次连接要用的 WhatsApp Web 版本。
 *
 * 出码依赖握手被接受。`fetchLatestBaileysVersion()` 读的是 GitHub master 上的
 * `baileys-version.json`，经常落后于 web.whatsapp.com 的 client_revision。
 * 版本过旧时服务端直接回 **405**，`connection.update` 里永远没有 `qr`，
 * 设置页就停在「正在生成二维码」。
 *
 * 2026-12-01 实测：Baileys 公布 `[2, 3000, 1043857760]`，
 * 网页 `sw.js` 已是 `[2, 3000, 1056658690]`。两个进程都在 405 里空转，码出不来。
 *
 * 优先网页实时版本；取不到再退回 Baileys 公布的版本（它自己还有一份内置兜底）。
 */
import { fetchLatestBaileysVersion, fetchLatestWaWebVersion } from 'baileys';

/**
 * 纯选择，便于离线单测。不发网络请求。
 * @param {{ version?: number[], isLatest?: boolean } | null | undefined} web
 * @param {{ version?: number[], isLatest?: boolean } | null | undefined} bundled
 * @returns {{ version: number[] | undefined, source: 'web' | 'baileys' | 'baileys-fallback' | 'default' }}
 */
export function pickWaVersion(web, bundled) {
  const ok = (v) => Array.isArray(v) && v.length === 3 && v.every((n) => Number.isInteger(n));
  if (web?.isLatest && ok(web.version)) return { version: web.version, source: 'web' };
  if (ok(bundled?.version)) {
    return { version: bundled.version, source: bundled.isLatest ? 'baileys' : 'baileys-fallback' };
  }
  return { version: undefined, source: 'default' };
}

/**
 * @param {(line: string) => void} [log]
 * @returns {Promise<number[] | undefined>}
 */
export async function resolveWaVersion(log = () => {}) {
  const web = await fetchLatestWaWebVersion().catch((error) => ({
    version: undefined,
    isLatest: false,
    error,
  }));
  const bundled = await fetchLatestBaileysVersion().catch(() => ({
    version: undefined,
    isLatest: false,
  }));
  const picked = pickWaVersion(web, bundled);
  const label = picked.version ? picked.version.join('.') : '库默认';
  if (picked.source === 'web') {
    log(`[版本] WhatsApp Web ${label}`);
  } else {
    log(`[版本] 取不到 WhatsApp Web 实时版本，退回 ${picked.source} ${label}`);
  }
  return picked.version;
}
