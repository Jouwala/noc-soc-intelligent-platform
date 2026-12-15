/**
 * 按站点查 eFlow **实时活动告警** —— 「这个站现在有没有告警 / up 没 up」。
 *
 * ## 为什么单独开一条通道
 *
 * 用户问「*Palm Bay* check if this site is up or not? and if have TT?」「check alarm
 * for site name X form eflow」——问的是**站点的实时告警状态**。改造前这类问题会被
 * 路由到 `query_tickets`（工单统计），而工单统计按站点名匹配≈0 单，于是回一句
 * `tickets: 0`。**「0 张工单」被读成了「站点没告警」——答非所问，而且是个自信的错。**
 *
 * 答案在 eFlow 的活动告警接口里，不在工单表里。所以：
 *   · 工单统计（query_tickets）：回答「多少单 / 有没有单」——**工单**维度；
 *   · 本通道（query_site_alarms）：回答「这个站有没有告警 / 什么告警」——**告警**维度。
 * 两者是**不同的事实**，不能互相顶替。
 *
 * ## 实现方式：走桥接脚本，不直连
 *
 * Node 起子进程跑 `scripts/eflow-live-alarms.py`，它复用 my_app 的
 * `eflow_alarm_service._fetch_alarm_pipeline`（与告警看板/同步任务同一套 payload），
 * 拉当前活动告警后**本地按站名过滤**。凭据只读 my_app 那一份，机器人侧不另存密码
 * （与 eflow-live-tt.py 完全同构）。
 *
 * 为什么不把站点过滤直接下推给 eFlow：仓库里**没有** `/activealarms/table` 带站点
 * 过滤的抓包样例，键名靠猜会 400 或**静默返回空**——后者最危险，会把「查不了」
 * 伪装成「没告警」。活动告警总量很小（实测几十条），拉全量再本地过滤代价可忽略。
 *
 * ## 退出码语义（与脚本严格对齐，绝不混淆「无告警」与「查不了」）
 *   0 有活动告警         → answered，附告警明细
 *   1 站点干净（无活动告警）→ answered，明确说「当前无活动告警」
 *   2 通道不可用（缺解释器）→ 未答，让用户去 eFlow 看板
 *   3 真出错（登录/网络）  → 未答，可重试
 *   4 查无此站           → 未答，提示核对站名
 */
import { execFile } from 'node:child_process';
import { existsSync } from 'node:fs';
import { resolve } from 'node:path';
import { CONFIG, ROOT } from './config.js';
import { resolvePython } from './pythonPath.js';
import { renderSiteInfo } from './siteinfo.js';

const SCRIPT = resolve(ROOT, 'scripts', 'eflow-live-alarms.py');

/** 是否启用（config.json 的 `ttSiteAlarmFallback`，默认开）。关掉则本工具不可用。 */
function enabled() {
  const v = CONFIG.ttSiteAlarmFallback;
  if (v === false || v === 'false' || v === 0 || v === '0') return false;
  if (process.env.TT_SITE_ALARM_FALLBACK === '0' || process.env.TT_SITE_ALARM_FALLBACK === 'false') {
    return false;
  }
  return existsSync(SCRIPT);
}

// my_app 的后端运行环境（含 pandas + sqlalchemy）。与 tt.js 用同一常量约定。
// 解释器解析收在 src/pythonPath.js（便携副本优先用它自带的 runtime）。
const PYTHON = resolvePython();

// 活动告警拉全量（几十条）+ eFlow 登录，实测几秒量级；给宽一点防登录慢。
const TIMEOUT_MS = Number(process.env.TT_SITE_ALARM_TIMEOUT_MS || CONFIG.ttSiteAlarmTimeoutMs || 180000);

/* ------------------------------- 文案 ------------------------------- */

const T = {
  zh: {
    header: (site) => `【${site}】告警状态（eFlow 实时）`,
    hasAlarms: (n) => `站点当前有 ${n} 条活动告警：`,
    clean: (site) => `【${site}】当前**没有**活动告警（eFlow 实时活动告警列表里查无此站）。`,
    siteUnconfirmed: (site) =>
      `暂时无法确认「${site}」是不是有效站点，因此不能判断它当前有没有活动告警；这不代表没有告警。`,
    // 告警块：第一行是「码 + 名 + 级别」，第二行是站点身份，第三行是发生时间与持续。
    title: (a) => {
      const code = a.code ? `${a.code} ` : '';
      const sev = a.severity ? `（${a.severity}）` : '';
      return `- ${code}${a.alarm || '（未知告警）'}${sev}`;
    },
    siteLine: (a) => {
      const bits = [a.site || '—'];
      if (a.site_id) bits.push(`站号 ${a.site_id}`);
      if (a.region) bits.push(a.region);
      return `  站点：${bits.join(' ｜ ')}`;
    },
    timeLine: (a) => {
      const bits = [];
      if (a.raisedText) bits.push(`发生 ${a.raisedText}`);
      if (a.duration) bits.push(`已持续 ${a.duration}`);
      // eFlow 明确给了 clearstate 时必须如实呈现：已清除/未清除是**结论**，不是细节。
      if (a.clearText) bits.push(a.clearText);
      return bits.length ? `  ${bits.join(' ｜ ')}` : '';
    },
    ttLine: (a) => (a.tt ? `  工单：${a.tt}` : '  工单：**尚未建单**'),
    extraLine: (a) => {
      const bits = [];
      if (a.assignDelay) bits.push(`派单时限 ${a.assignDelay}`);
      if (a.hub) bits.push(`Hub 站 ${a.hub}`);
      // link_path 是拓扑链，可能很长；截断以免撑爆聊天窗口。
      if (a.linkPath) bits.push(`链路 ${a.linkPath.length > 60 ? `${a.linkPath.slice(0, 60)}…` : a.linkPath}`);
      return bits.length ? `  ${bits.join(' ｜ ')}` : '';
    },
    region: () => '',
    notFound: (site) =>
      `eFlow 里没找到叫「${site}」的站点。请核对站名拼写（可用站表里的正式英文名）。`,
    unavailable: '我这边连不上 eFlow 查告警，暂时给不了结论，请到 eFlow 告警看板确认。',
    error: (detail) =>
      `查 eFlow 告警时出错了${detail ? `：${detail}` : ''}。请稍后再试。`,
    source: '来源：eFlow 活动告警接口（实时）',
    footer:
      '（只查**当前活动告警**。若这条告警已经恢复，它不在活动列表里，请到 eFlow 历史告警核对；刚发生的告警可能有秒级延迟）',
  },
  en: {
    header: (site) => `Alarm status for ${site} (eFlow live)`,
    hasAlarms: (n) => `The site currently has ${n} active alarm(s):`,
    clean: (site) => `${site} has **no** active alarms right now (not present in the eFlow live active-alarm list).`,
    siteUnconfirmed: (site) =>
      `Could not confirm that "${site}" is a valid site, so I cannot say whether it has active alarms; this does not mean it has none.`,
    title: (a) => {
      const code = a.code ? `${a.code} ` : '';
      const sev = a.severity ? ` (${a.severity})` : '';
      return `- ${code}${a.alarm || '(unknown alarm)'}${sev}`;
    },
    siteLine: (a) => {
      const bits = [a.site || '—'];
      if (a.site_id) bits.push(`site ID ${a.site_id}`);
      if (a.region) bits.push(a.region);
      return `  Site: ${bits.join(' | ')}`;
    },
    timeLine: (a) => {
      const bits = [];
      if (a.raisedText) bits.push(`raised ${a.raisedText}`);
      if (a.duration) bits.push(`for ${a.duration}`);
      if (a.clearText) bits.push(a.clearText);
      return bits.length ? `  ${bits.join(' | ')}` : '';
    },
    ttLine: (a) => (a.tt ? `  TT: ${a.tt}` : '  TT: **no TT yet**'),
    extraLine: (a) => {
      const bits = [];
      if (a.assignDelay) bits.push(`assign limit ${a.assignDelay}`);
      if (a.hub) bits.push(`hub site ${a.hub}`);
      if (a.linkPath) bits.push(`link ${a.linkPath.length > 60 ? `${a.linkPath.slice(0, 60)}…` : a.linkPath}`);
      return bits.length ? `  ${bits.join(' | ')}` : '';
    },
    region: () => '',
    notFound: (site) =>
      `No site named "${site}" found in eFlow. Please check the spelling (use the official site name).`,
    unavailable:
      `I couldn't reach eFlow to check alarms right now, so I can't give a conclusion — please confirm on the eFlow alarm dashboard.`,
    error: (detail) =>
      `Something went wrong checking eFlow alarms${detail ? `: ${detail}` : ''}. Please try again shortly.`,
    source: 'Source: eFlow active-alarm API (live)',
    footer:
      '(Only **currently active** alarms are checked. If this alarm has already cleared it is not in the active list — verify in eFlow history alarms. A just-raised alarm may lag by a few seconds.)',
  },
};

/* ------------------------------ 渲染 ------------------------------ */

/**
 * 把 eFlow 的毫秒时间戳转成本地可读时间（YYYY-MM-DD HH:MM:SS）。
 *
 * 为什么不用 `toISOString()`：它输出 UTC，而现场同事看到的「2026-10-24 10:50:29」
 * 是本机/利比里亚时间。给 UTC 会造成「时间对不上」的误判——用户会以为查错了告警。
 * 时区以运行机器为准，与 eFlow 页面在同一时区打开时即可直接对照。
 */
export function formatRaised(ts) {
  const n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return '';
  const d = new Date(n);
  if (Number.isNaN(d.getTime())) return '';
  const p = (x) => String(x).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

/** 把脚本的原始告警行补成渲染需要的形状。 */
function decorate(a, lang) {
  const clear = Number(a?.clearstate);
  return {
    site: a?.site || '',
    site_id: a?.site_id || '',
    alarm: a?.alarm || '',
    code: a?.code ? String(a.code) : '',
    severity: a?.severity || '',
    duration: a?.duration || '',
    raisedText: formatRaised(a?.raised),
    tt: a?.tt || '',
    region: a?.region || '',
    clearText: Number.isFinite(clear)
      ? clear === 1 || clear === '1'
        ? lang === 'en'
          ? 'cleared'
          : '已清除'
        : a?.clearstate_name || (lang === 'en' ? 'not cleared' : '未清除')
      : '',
    assignDelay: a?.assign_delay || '',
    hub: a?.hub_site_flag || '',
    linkPath: a?.link_path || '',
  };
}

/** 站名比较键：忽略大小写与全部空白（与告警匹配的规范化口径一致）。 */
function siteKey(v) {
  return String(v || '').toLowerCase().replace(/\s+/g, '');
}

/**
 * 站点主数据是否**精确确认**了被问的站点存在。
 *
 * 不能只看 `site_info.found`：site_basic_info 在精确查询无结果时会回退
 * LIKE 模糊查询并返回 found=true。实测查「Mamba」返回记录 Mamba Point /
 * Mamba Point 2，查「Wood Cam」返回 East wood camp / Wood camp / Wood Camp2。
 * 若把这种模糊回填当站点存在，exact 告警 matched=0 时就会误报「没有告警」。
 * 只有某条记录的 site_name 与查询规范化后全等（或纯数字查询时站号全等）
 * 才算确认存在；否则 fail-closed，输出「无法确认」。
 */
function siteInfoConfirmsExact(si, query) {
  if (!si || si.found !== true) return false;
  const records = Array.isArray(si.records) ? si.records : [];
  const target = siteKey(query);
  if (!target) return false;
  const raw = String(query || '').trim();
  return records.some((r) => {
    if (siteKey(r?.site_name) === target) return true;
    return /^\d+$/.test(raw) && String(r?.site_id || '').trim() === raw;
  });
}

/**
 * @param {object} obj   脚本 stdout 的 JSON
 * @param {'zh'|'en'} lang
 * @param {number} code  脚本退出码
 * @param {{includeSiteInfo?:boolean}} [opts] includeSiteInfo=false 只渲染告警，
 *   供其他站点类回答附加时复用，避免把 Basic Info 再贴一遍
 */
function render(obj, lang, code, opts = {}) {
  const t = T[lang] || T.zh;
  const site = obj?.site_query || '';

  if (code === 4) return { answered: false, text: t.notFound(site) };
  if (code === 2) return { answered: false, text: t.unavailable };

  // 站点基本信息（GIS 下钻口径）—— 与告警是不同事实，作为附加块拼在告警正文后。
  // 查询失败/查无此站都由 siteinfo.js 如实标注，不影响告警通道的 answered 判定。
  // 其他站点类回答（属性/电源/工单等）附加告警时传 includeSiteInfo=false：
  // 主回答已经讲了站点本身，这里只补当前告警状态，避免重复贴一遍站点信息。
  const info = opts.includeSiteInfo === false ? '' : renderSiteInfo(obj?.site_info, lang);

  const matched = Number(obj?.matched || 0);
  if (code === 1 || matched === 0) {
    // 「0 条匹配」只有在站点主数据精确确认该站存在时才是「明确无告警」。
    // 桥接脚本目前没有真正给出退出码 4；拼错站名/查无此站会走 matched=0 +
    // code=1，site_info 还可能只有 LIKE 模糊命中的近似站（found=true 也不算数）。
    // 无法精确确认时必须回「无法确认」而不是「没有告警」。
    if (!siteInfoConfirmsExact(obj?.site_info, site)) {
      const text = [t.siteUnconfirmed(site), info, t.footer]
        .filter((x) => x && x.trim())
        .join('\n\n');
      return { answered: false, text };
    }
    // 站点干净：这是**明确结论**（有依据），故 answered=true。
    // 仍然附 footer —— 用户问的可能是**已恢复**的告警，只查活动列表会说成「没有」。
    const text = [t.clean(site), info, t.footer]
      .filter((x) => x && x.trim())
      .join('\n\n');
    return { answered: true, text };
  }

  const alarms = Array.isArray(obj.alarms) ? obj.alarms : [];
  const lines = [t.header(site), t.hasAlarms(matched)];
  for (const raw of alarms.slice(0, 10)) {
    const a = decorate(raw, lang);
    lines.push(t.title(a));
    lines.push(t.siteLine(a));
    const timeLine = t.timeLine(a);
    if (timeLine.trim()) lines.push(timeLine);
    lines.push(t.ttLine(a));
    const extra = t.extraLine(a);
    if (extra.trim()) lines.push(extra);
  }
  if (alarms.length > 10) {
    lines.push(lang === 'en' ? `…and ${alarms.length - 10} more.` : `…还有 ${alarms.length - 10} 条未列出。`);
  }
  lines.push('');
  lines.push(t.source);
  // 站点信息块：与告警来源行之间空一行，聊天窗口里分得清两块。
  if (info) {
    lines.push('');
    lines.push(info);
  }
  lines.push(t.footer);
  return { answered: true, text: lines.join('\n') };
}

/* ------------------------------ 执行 ------------------------------ */

/**
 * @param {string} site  站点名（原始）
 * @param {'zh'|'en'} lang
 * @param {{includeSiteInfo?:boolean, timeoutMs?:number, exact?:boolean}} [opts]
 * @returns {Promise<{text:string, answered:boolean, channel:'sitealarm', stats?:object}>}
 */
export async function querySiteAlarms(site, lang = 'zh', opts = {}) {
  const t = T[lang] || T.zh;
  const q = String(site || '').trim();
  if (!q) {
    return { answered: false, channel: 'sitealarm', text: t.notFound(''), stats: { totalMs: 0 } };
  }
  if (!enabled()) {
    return { answered: false, channel: 'sitealarm', text: t.unavailable, stats: { totalMs: 0 } };
  }

  const t0 = Date.now();
  // 附加查询可以有自己的更短超时（见 tools.js 的站点类回答组合）；显式问
  // 「有没有告警」仍用 TIMEOUT_MS，不受影响。
  const timeoutMs = Number(opts.timeoutMs) > 0 ? Number(opts.timeoutMs) : TIMEOUT_MS;
  const childArgs = [SCRIPT, q, '--json'];
  if (opts.exact) childArgs.push('--exact');
  return new Promise((resolvePromise) => {
    execFile(
      PYTHON,
      childArgs,
      {
        timeout: timeoutMs,
        encoding: 'utf8',
        windowsHide: true,
        maxBuffer: 8 * 1024 * 1024,
        env: {
          ...process.env,
          PYTHONUTF8: '1',
          PYTHONIOENCODING: 'utf-8',
          ...(opts.exact ? { ALARMS_EXACT: '1' } : {}),
        },
      },
      (err, stdout, stderr) => {
        const ms = Date.now() - t0;
        const out = (stdout || '').trim();
        // 退出码：0 有告警 / 1 干净 / 2 不可用 / 3 出错 / 4 无此站。
        // 除 2/3 外都有 stdout JSON。err.code 拿退出码（execFile 在非 0 时也带 stdout）。
        const codeFromErr = typeof err?.code === 'number' ? err.code : null;

        if (out) {
          try {
            const obj = JSON.parse(out);
            const rendered = render(obj, lang, codeFromErr ?? 0, opts);
            return resolvePromise({
              ...rendered,
              channel: 'sitealarm',
              stats: { totalMs: ms, matched: obj?.matched, total_active: obj?.total_active },
            });
          } catch {
            /* 落到下面按失败处理 */
          }
        }

        // 无 stdout：区分「通道不可用」(2) 与「真出错」(3)
        const detail = (stderr || err?.message || '').trim().split('\n').pop() || '';
        if (err?.killed || err?.code === 'ETIMEDOUT' || err?.signal === 'SIGTERM') {
          return resolvePromise({
            answered: false,
            channel: 'sitealarm',
            text: t.unavailable,
            stats: { totalMs: ms, timedOut: true, timeoutMs },
          });
        }
        if (codeFromErr === 2) {
          return resolvePromise({
            answered: false,
            channel: 'sitealarm',
            text: t.unavailable,
            stats: { totalMs: ms },
          });
        }
        return resolvePromise({
          answered: false,
          channel: 'sitealarm',
          text: t.error(detail),
          stats: { totalMs: ms },
        });
      }
    );
  });
}

/**
 * 把实时告警状态附加到**已经答上的站点类回答**末尾。
 *
 * 为什么不复用整段 querySiteAlarms().text：那里为了「问告警」还带 Basic Info，
 * 附加到属性/电源/历史告警等回答时会重复。调用方传 includeSiteInfo=false 的
 * 查询结果即可。本函数只负责组合，不做 I/O，方便离线测试。
 *
 * 三条纪律：
 *   ① 主回答没答上（answered=false）时不追加，不能把失败回答包装成成功；
 *   ② 告警查询失败/超时/查无此站时**如实说未确认**，绝不写成「没有告警」；
 *   ③ 追加后的完整正文必须全量发出去。WhatsApp 默认 maxReplyChars≈1500 从尾部
 *      截断，若不抬高上限，附加在末尾的告警状态反而会被切掉。
 *
 * @param {{answered?:boolean,text?:string,stats?:object,maxReplyChars?:number}} result
 * @param {string} site
 * @param {{answered?:boolean,text?:string,stats?:object}|null} alarmResult
 * @param {'zh'|'en'} lang
 */
export function appendLiveAlarmStatus(result, site, alarmResult, lang = 'zh') {
  if (!result || result.answered !== true) return result;
  const base = String(result.text || '').trim();
  const name = String(site || '').trim();
  if (!base || !name) return result;

  const en = lang === 'en';
  let appendix;
  let alarmStats;
  if (alarmResult && alarmResult.answered === true && String(alarmResult.text || '').trim()) {
    appendix = String(alarmResult.text).trim();
    alarmStats = { ...(alarmResult.stats || {}), answered: true };
  } else {
    const detail = String(alarmResult?.text || '').trim();
    appendix = detail
      ? (en
          ? `Alarm status for ${name} (eFlow live)\nCurrent alarm status **could not be confirmed**; this does not mean the site has no active alarms.\n${detail}`
          : `【${name}】当前告警状态（eFlow 实时）\n当前告警状态**未能确认**，这不代表站点没有活动告警。\n${detail}`)
      : (en
          ? `Alarm status for ${name} (eFlow live)\nLive alarm status is unavailable right now; this does not mean the site has no active alarms.`
          : `【${name}】当前告警状态（eFlow 实时）\n暂时取不到实时告警状态；这不代表站点没有活动告警。`);
    // 失败结果只留下状态与耗时诊断，不把整段错误当正常数据。
    alarmStats = { ...(alarmResult?.stats || {}), answered: false };
  }

  const text = `${base}\n\n${appendix}`;
  return {
    ...result,
    text,
    stats: { ...(result.stats || {}), liveAlarm: alarmStats },
    // 原来的通道上限（如有）和全局默认上限都只增不减；这里至少放到当前完整
    // 正文长度，否则 whatsapp.js 的 truncate 会从尾部切掉刚加上去的告警状态。
    maxReplyChars: Math.max(
      Number(result.maxReplyChars) || 0,
      Number(CONFIG.maxReplyChars) || 0,
      text.length
    ),
  };
}

export const _internal = { enabled, SCRIPT, render };
