#!/usr/bin/env node
/**
 * WhatsApp 客户端版本选择（src/waVersion.js）的离线单测。
 *
 * 2026-12-01：用 Baileys 仓库里的旧版本握手会被 405，二维码永远不出现。
 * 必须优先 web.whatsapp.com 的实时 client_revision。
 */
import { pickWaVersion } from '../src/waVersion.js';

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

const web = { version: [2, 3000, 1056658690], isLatest: true };
const old = { version: [2, 3000, 1043857760], isLatest: true };
const stale = { version: [2, 3000, 1], isLatest: false };

const preferWeb = pickWaVersion(web, old);
check(preferWeb.source === 'web' && preferWeb.version[2] === 1056658690, '网页版本可用时不用 Baileys 旧号');

const fallback = pickWaVersion({ isLatest: false, version: web.version }, old);
check(fallback.source === 'baileys' && fallback.version[2] === 1043857760, '网页抓取失败时退回 Baileys 公布版本');

const bundledFallback = pickWaVersion(null, stale);
check(bundledFallback.source === 'baileys-fallback', 'Baileys 也不是最新公布值时仍用其内置号，并标明兜底');

const nothing = pickWaVersion({ isLatest: false }, { version: 'nope' });
check(nothing.source === 'default' && nothing.version === undefined, '两边都没有合法三元组时交给库默认');

const badLen = pickWaVersion({ isLatest: true, version: [2, 3000] }, old);
check(badLen.source === 'baileys', '长度不对的网页版本不采用');

console.log(`\n${pass} passed, ${fail} failed`);
if (fail) process.exit(1);
