#!/usr/bin/env node
/**
 * 站点类回答附加实时告警状态（**纯离线** —— 不联网、不查库）。
 *   node scripts/test-sitealarm-appendix.mjs
 *
 * 需求：用户问站点属性 / 供电 / 历史告警 / WO / 可用率时，
 * 回答末尾也要能看到这个站**当前**有没有活动告警。
 *
 * 锁住四条纪律：
 *   ① 只在主回答已答上时附加；主回答失败不包装成成功；
 *   ② 附加告警查询失败/超时只能写「未能确认」，绝不能写成「没有告警」；
 *   ③ 附加段不重复贴 Basic Info（主回答已经讲了站点本身）；
 *   ④ 追加到末尾的告警不能被 WhatsApp 的 maxReplyChars 截断。
 */
import { CONFIG } from '../src/config.js';
import {
  appendLiveAlarmStatus,
  _internal as siteAlarmInternal,
} from '../src/sitealarms.js';
import {
  alarmAppendixSiteFor,
  alarmSiteForDomainData,
  alarmSiteForAttributeData,
} from '../src/tools.js';

CONFIG.toolsEnabled = false; // 本文件只测纯函数和路由白名单，禁止触发真实查询

let pass = 0;
let fail = 0;

function check(cond, label, detail = '') {
  if (cond) {
    pass++;
    console.log(`  ✓ ${label}`);
  } else {
    fail++;
    console.log(`  ✗ ${label}${detail ? `\n      ${detail}` : ''}`);
  }
}

console.log('='.repeat(50));
console.log('站点类回答附加实时告警状态测试（离线）');
console.log('='.repeat(50));

const SAMPLE_INFO = {
  found: true,
  source: 'live',
  records: [{ site_name: 'Wood Camp', site_id: '1001', region: 'Bong' }],
};

console.log('\n[1] 附加模式不重复贴站点 Basic Info');
{
  const clean = {
    site_query: 'Wood Camp',
    matched: 0,
    total_active: 4,
    alarms: [],
    site_info: SAMPLE_INFO,
  };
  const full = siteAlarmInternal.render(clean, 'zh', 1, {});
  const appendix = siteAlarmInternal.render(clean, 'zh', 1, { includeSiteInfo: false });
  check(full.text.includes('站点信息（Basic Info'), '默认仍带 Basic Info（显式提问行为不变）', full.text);
  check(!appendix.text.includes('站点信息（Basic Info'), '附加模式不重复贴 Basic Info', appendix.text);
  check(appendix.text.includes('当前**没有**活动告警'), '附加模式仍明确给出「当前无活动告警」', appendix.text);
  check(appendix.answered === true, '明确无告警是已答上的结论');

  const active = {
    site_query: 'Wood Camp',
    matched: 1,
    total_active: 4,
    alarms: [{
      code: '9920', alarm: 'Site down', severity: 'Critical', site: 'Wood Camp',
      site_id: '1001', raised: 1792839029000, clearstate: 0, tt: '',
    }],
    site_info: SAMPLE_INFO,
  };
  const en = siteAlarmInternal.render(active, 'en', 0, { includeSiteInfo: false });
  check(en.text.includes('Alarm status for Wood Camp (eFlow live)') && en.text.includes('9920'),
    '英文附加模式保留告警码与实时状态标题', en.text);
  check(!en.text.includes('Site info (Basic Info'), '英文附加模式同样不重复 Basic Info', en.text);
}

console.log('\n[2] 附加到已答上的站点类回答末尾，且不被截断');
{
  const base = {
    answered: true,
    channel: 'siteattr',
    text: '【Wood Camp】站点属性\nVIP：否\n来源：my_app 站点属性接口（实时）',
    stats: { source: 'http', totalMs: 120 },
  };
  const alarm = {
    answered: true,
    channel: 'sitealarm',
    text: '【Wood Camp】告警状态（eFlow 实时）\n站点当前有 1 条活动告警：\n- 9920 Site down（Critical）',
    stats: { totalMs: 321, matched: 1, total_active: 7 },
  };
  const combined = appendLiveAlarmStatus(base, 'Wood Camp', alarm, 'zh');
  check(combined.text.startsWith(base.text) && combined.text.includes(alarm.text),
    '主回答在前、实时告警在后，原文不改写', combined.text);
  check(combined.answered === true, '主回答 answered 保持 true');
  check(combined.channel === 'siteattr', '主回答通道不被告警通道覆盖');
  check(combined.stats?.source === 'http' && combined.stats?.totalMs === 120, '主回答 stats 保留');
  check(combined.stats?.liveAlarm?.answered === true && combined.stats?.liveAlarm?.matched === 1,
    '告警结果写入 stats.liveAlarm 供诊断', JSON.stringify(combined.stats));
  check(combined.maxReplyChars >= combined.text.length,
    'maxReplyChars 覆盖完整正文（否则末尾告警会被 WhatsApp 截掉）',
    `${combined.maxReplyChars} vs ${combined.text.length}`);

  // 实际截断逻辑与 whatsapp.js 的 truncate 同口径：len <= max 时原样返回。
  const emitted = combined.text.length <= combined.maxReplyChars
    ? combined.text
    : combined.text.slice(0, combined.maxReplyChars - 1) + '…';
  check(emitted.includes('9920 Site down') && emitted.includes('告警状态（eFlow 实时）'),
    '按该上限发送时告警段完整保留');

  const cleanAlarm = { answered: true, text: '【Wood Camp】当前**没有**活动告警（eFlow 实时活动告警列表里查无此站）。', stats: {} };
  const cleanCombined = appendLiveAlarmStatus(base, 'Wood Camp', cleanAlarm, 'zh');
  check(cleanCombined.text.includes('当前**没有**活动告警'), '明确无告警时如实告知无活动告警');
  check(cleanCombined.stats?.liveAlarm?.answered === true, '无告警（answered=true）与查不到区分开');

  const baseWithBiggerCap = { ...base, maxReplyChars: 99999 };
  check(appendLiveAlarmStatus(baseWithBiggerCap, 'Wood Camp', alarm, 'zh').maxReplyChars === 99999,
    '原有更大的 maxReplyChars 只增不减');
}

console.log('\n[3] 告警查询失败 / 超时 / 缺结果：如实说未确认，绝不说没告警');
{
  const base = { answered: true, channel: 'power', text: '【Wood Camp】供电状态\n市电：正常' };
  const failed = appendLiveAlarmStatus(base, 'Wood Camp', {
    answered: false,
    text: '我这边连不上 eFlow 查告警，暂时给不了结论，请到 eFlow 告警看板确认。',
    stats: { totalMs: 88 },
  }, 'zh');
  check(failed.text.includes(base.text), '告警失败不丢主回答');
  check(failed.text.includes('未能确认') && failed.text.includes('不代表站点没有活动告警'),
    '失败时明确标「未能确认，不代表没有告警」', failed.text);
  check(!failed.text.includes('当前**没有**活动告警'), '失败不得渲染成无告警结论');
  check(failed.answered === true, '附加段失败不把主回答改成失败');
  check(failed.stats?.liveAlarm?.answered === false, 'stats 标明告警段未确认');
  check(failed.maxReplyChars >= failed.text.length, '失败说明也不会被截断');

  const missing = appendLiveAlarmStatus(base, 'Wood Camp', null, 'zh');
  check(missing.text.includes('暂时取不到实时告警状态；这不代表站点没有活动告警'),
    '完全拿不到告警结果时也有明确未确认说明', missing.text);
  check(missing.answered === true && missing.stats?.liveAlarm?.answered === false,
    '缺结果不影响主回答成功状态，但告警段标记失败');

  const enFailed = appendLiveAlarmStatus(base, 'Wood Camp', { answered: false, text: 'I could not reach eFlow.' }, 'en');
  check(enFailed.text.includes('could not be confirmed') && enFailed.text.includes('does not mean the site has no active alarms'),
    '英文失败说明同样不把查不到说成无告警', enFailed.text);
}

console.log('\n[4] 主回答没答上时不附加');
{
  const failedMain = { answered: false, channel: 'siteattr', text: '暂时查不到「Wood Camp」的站点属性。' };
  const out = appendLiveAlarmStatus(
    failedMain, 'Wood Camp', { answered: true, text: '【Wood Camp】告警状态（eFlow 实时）' }, 'zh'
  );
  check(out === failedMain, '主回答 answered=false → 原样返回，不包装成成功');
  check(!out.text.includes('告警状态（eFlow 实时）'), '主回答失败时不混入另一条事实');

  const empty = { answered: true, text: '   ' };
  check(appendLiveAlarmStatus(empty, 'Wood Camp', null, 'zh') === empty, '空主回答不附加');
  check(appendLiveAlarmStatus({ answered: true, text: 'ok' }, '', null, 'zh')?.text === 'ok', '空站名不附加');
}

console.log('\n[5] 只有明确锁定到站点的工具才走附加白名单');
{
  const allowed = [
    'query_site_attribute', 'query_power',
    'query_alarm_history', 'query_wo', 'query_site_availability',
  ];
  for (const tool of allowed) {
    check(alarmAppendixSiteFor({ tool, args: { site: '  Wood Camp  ' } }) === 'Wood Camp',
      `${tool} 带站点 → 附加`, JSON.stringify(alarmAppendixSiteFor({ tool, args: { site: 'Wood Camp' } })));
  }
  const excluded = [
    'query_site_alarms', // 本身就是告警回答，不重复
    'query_tickets',      // LIKE 模糊汇总多个站，无单一实际命中站可对齐；不自动附加
    'query_vmax_cca', 'query_data', 'query_warehouse', 'query_task_stats',
    'lookup_alarm_code', 'analyze_ticket', 'search_knowledge',
  ];
  for (const tool of excluded) {
    check(alarmAppendixSiteFor({ tool, args: { site: 'Wood Camp' } }) === '',
      `${tool} 不在附加白名单`);
  }
  check(alarmAppendixSiteFor({ tool: 'query_power', args: {} }) === '', '缺站名不附加（不猜站）');
  check(alarmAppendixSiteFor(null) === '', '空调用不附加');
}

console.log('\n[6] 告警必须跟主回答实际命中的站走，模糊匹配不能张冠李戴');
{
  // 真实测试发现：问「Mamba Point 站电源状态怎么样？」，供电库没有精确匹配、
  // 只模糊匹配到 Mamba point 2。若按题面把 Mamba Point 的告警贴上去，就会让
  // 读者以为这是 Mamba point 2 的告警。
  const fuzzyPower = { rows: [{ name: 'Mamba point 2', connectivity: 'online' }] };
  check(alarmSiteForDomainData('power', fuzzyPower, 'Mamba Point') === null,
    '供电只有模糊站（Mamba point 2）→ 跳过告警附加，不贴到另一个站后面');

  const exactPower = { rows: [{ name: 'Mamba Point' }, { name: 'Mamba Point 2' }] };
  check(alarmSiteForDomainData('power', exactPower, 'mamba point') === 'Mamba Point',
    '供电同时有精确和模糊 → 只按精确命中的正式站名附加');
  check(alarmSiteForDomainData('power', { rows: [] }, 'Cico') === 'Cico',
    '供电查到了该站但当前无读数（空行）→ 仍可附加该站告警');

  check(alarmSiteForDomainData('alarm-history', { rows: [{ site_name: 'Mamba Point' }] }, 'Mamba Point') === 'Mamba Point',
    '历史告警精确命中 → 按返回行里的站名附加');
  check(alarmSiteForDomainData('alarm-history', { rows: [{ site_name: 'Mamba Point 2' }] }, 'Mamba Point') === null,
    '历史告警只有模糊站 → 跳过附加');
  check(alarmSiteForDomainData('alarm-history', { rows: [] }, 'Mamba Point') === 'Mamba Point',
    '历史告警无记录（空行）→ 仍附加该站当前告警');

  check(alarmSiteForDomainData('wo', { rows: [{ site_name: 'Cico' }] }, 'cico') === 'Cico',
    'WO 精确命中（大小写不同）→ 使用返回的正式站名');
  check(alarmSiteForDomainData('wo', { rows: [{ site_name: 'Cico 2' }] }, 'Cico') === null,
    'WO 只有模糊站 → 跳过附加');
  check(alarmSiteForDomainData('site-availability', { found: true, site: 'Wood Camp' }, 'wood camp') === 'Wood Camp',
    '可用率找到站点 → 使用返回的正式站名');
  check(alarmSiteForDomainData('site-availability', { found: false }, 'Wood Camp') === 'Wood Camp',
    '可用率无该站记录 → 告警状态仍可按请求站名附加');

  // 站点属性：后端的 site 是请求原文，site_name 才是实际命中行；只模糊命中
  // 到 Mamba point 2 时，不能按请求原文 Mamba Point 去附加告警。
  const fuzzyAttr = { found: true, site: 'Mamba Point', site_name: 'Mamba point 2' };
  check(alarmSiteForAttributeData(fuzzyAttr, 'Mamba Point') === null,
    '站点属性只模糊命中 Mamba point 2 → 跳过附加，不能把 Mamba Point 告警贴上去');
  const exactAttr = { found: true, site: 'mamba point', site_name: 'Mamba Point' };
  check(alarmSiteForAttributeData(exactAttr, 'mamba point') === 'Mamba Point',
    '站点属性精确命中（仅大小写不同）→ 用返回的正式站名查告警');
  check(alarmSiteForAttributeData({ found: false }, 'Nope Town') === null,
    '站点属性查无此站 → 跳过附加');
  check(alarmSiteForAttributeData({ found: true, site_name: '' }, 'Nope Town') === null,
    '站点属性缺实际站名 → 不凭题面猜站');

  // 查无此站：桥接没有稳定的退出码 4，必须由 site_info.found 守住结论。
  const unknown = siteAlarmInternal.render({
    site_query: 'NotARealSiteXYZ', matched: 0, total_active: 7,
    alarms: [], site_info: { found: false, source: 'live', records: [] },
  }, 'zh', 1, { includeSiteInfo: false });
  check(unknown.answered === false, '查无此站（site_info.found=false + matched=0）→ 未确认，不是已答上的无告警');
  check(unknown.text.includes('暂时无法确认') && unknown.text.includes('不代表没有告警'),
    '查无此站文案明确说无法确认', unknown.text);
  check(!unknown.text.includes('当前**没有**活动告警'), '查无此站不得输出「没有活动告警」');

  const noSiteInfo = siteAlarmInternal.render({
    site_query: 'Some Site', matched: 0, total_active: 7, alarms: [],
  }, 'zh', 1, { includeSiteInfo: false });
  check(noSiteInfo.answered === false, '站点存在性无法确认（无 site_info）→ 也不报无告警');

  // 真实接口验证：site_basic_info 精确查不到会回退 LIKE，found=true 但记录全是近似站。
  const fuzzySiteInfo = siteAlarmInternal.render({
    site_query: 'Mamba', matched: 0, total_active: 7, alarms: [],
    site_info: {
      found: true, source: 'live',
      records: [{ site_name: 'Mamba Point', site_id: '5096' }, { site_name: 'Mamba Point 2', site_id: '4246' }],
    },
  }, 'zh', 1, { includeSiteInfo: false });
  check(fuzzySiteInfo.answered === false && fuzzySiteInfo.text.includes('暂时无法确认'),
    'found=true 但记录只有近似站（Mamba Point / Mamba Point 2）→ 精确存在未确认，不报无告警', fuzzySiteInfo.text);
  check(!fuzzySiteInfo.text.includes('当前**没有**活动告警'), '模糊记录不能当作站点存在的证据');

  const reallyClean = siteAlarmInternal.render({
    site_query: 'Wood Camp', matched: 0, total_active: 7, alarms: [],
    site_info: { found: true, source: 'live', records: [{ site_name: 'Wood camp' }] },
  }, 'zh', 1, { includeSiteInfo: false });
  check(reallyClean.answered === true && reallyClean.text.includes('当前**没有**活动告警'),
    '站点主数据确认存在 + matched=0 → 才可明确说无活动告警');
}

console.log(`\n${'='.repeat(50)}`);
console.log(`通过 ${pass} 项，失败 ${fail} 项`);
process.exit(fail ? 1 : 0);
