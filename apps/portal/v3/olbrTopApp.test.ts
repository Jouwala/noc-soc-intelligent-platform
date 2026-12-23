/**
 * Top APP 卡的 D0 / D7 同档回归测试（2026-12-21，PR #466 独立审核退回项）。
 *
 * trend_91 的 D0 是进行中的当日序列，尾部尚未到的时间档为空。原先把 D0、D7
 * 各自序列的最后一个非空点拿来比，会拿今天当前档去比上周整日末档。这里从
 * 主门户与团队门户的 olbr.js 抽出同索引取值助手，在 vm 里验证：
 * - D7 只读 D0 最新有效点的同一索引，不取自己的最后一个点；
 * - 同档缺值时不回退到其他时刻；
 * - 载入函数确实写回同一组 d0 / d1 / d7。
 *
 * 运行：npm test（已登记到 apps/portal/package.json）。
 */
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const SOURCES = [
  { name: 'olbrportal', file: new URL('./olbrportal/assets/olbr.js', import.meta.url) },
  { name: 'team_portal', file: new URL('./team_portal/assets/olbr.js', import.meta.url) },
];

/** 按大括号配对抽出纯函数源码；只用于下面点名的短函数（内部不含带花括号的字符串/注释）。 */
function extractFunction(source: string, name: string): string {
  const start = source.indexOf(`function ${name}(`);
  assert.notEqual(start, -1, `源码缺少函数 ${name}`);
  const open = source.indexOf('{', start);
  let depth = 0;
  for (let i = open; i < source.length; i += 1) {
    if (source[i] === '{') depth += 1;
    else if (source[i] === '}') {
      depth -= 1;
      if (depth === 0) return source.slice(start, i + 1);
    }
  }
  throw new Error(`函数 ${name} 的大括号未闭合`);
}

function loadHelpers(file: URL) {
  const source = readFileSync(file, 'utf8');
  const context: Record<string, any> = {};
  vm.createContext(context);
  const helpers = ['kbTrendSeries', 'kbTrendNumber', 'kbSameSlotTrendValues']
    .map((name) => extractFunction(source, name))
    .join('\n');
  vm.runInContext(helpers, context, { filename: String(file) });
  return { source, context };
}

for (const { name, file } of SOURCES) {
  test(`${name}：D0/D7 同一时刻索引，D7 不取整日末点`, () => {
    const { context } = loadHelpers(file);
    const series = [
      { name: 'day-0', data: [100, 90, '', ''] },
      { name: 'day-1', data: [110, 95, '', ''] },
      { name: 'day-7', data: [100, 120, 500, 600] },
    ];
    const actual = context.kbSameSlotTrendValues(series);
    assert.equal(actual.d0, 90);
    assert.equal(actual.d1, 95);
    assert.equal(actual.d7, 120);
  });

  test(`${name}：同档 D7 缺失时保持 null，不回退到其他档`, () => {
    const { context } = loadHelpers(file);
    const series = [
      { name: 'D0', data: ['100.5', '90.5', null] },
      { name: 'D1', data: [110, '-', 90] },
      { name: 'D7', data: [100, '', 120] },
    ];
    const actual = context.kbSameSlotTrendValues(series);
    assert.equal(actual.d0, 90.5);
    assert.equal(actual.d1, null);
    assert.equal(actual.d7, null);
  });

  test(`${name}：D0 无有效点时不借用 D7`, () => {
    const { context } = loadHelpers(file);
    const series = [
      { name: 'D0', data: ['', null, '-'] },
      { name: 'D1', data: [110, 105, 100] },
      { name: 'D7', data: [100, 120, 130] },
    ];
    const actual = context.kbSameSlotTrendValues(series);
    assert.equal(actual.d0, null);
    assert.equal(actual.d1, null);
    assert.equal(actual.d7, null);
  });

  test(`${name}：加载函数写回助手返回的同档 d0/d1/d7`, () => {
    const { source } = loadHelpers(file);
    assert.match(source, /var topApp = kbSameSlotTrendValues\(series\)/);
    assert.match(source, /d0: topApp\.d0,\s*d1: topApp\.d1,\s*d7: topApp\.d7/);
    assert.doesNotMatch(source, /kbLatestTrendValue/);
  });
}


const DATA_SOURCES = [
  { name: 'olbrportal', file: new URL('./olbrportal/assets/olbr-data.js', import.meta.url) },
  { name: 'team_portal', file: new URL('./team_portal/assets/olbr-data.js', import.meta.url) },
];

/** 在隔离上下文里加载数据模块（只需要 window.OLBR_DATA 这一个宿主对象）。 */
function loadData(file: URL) {
  const context: Record<string, any> = { window: {} };
  vm.createContext(context);
  vm.runInContext(readFileSync(file, 'utf8'), context, { filename: String(file) });
  return context.window.OLBR_DATA;
}

for (const { name, file } of DATA_SOURCES) {
  test(`${name}：KEYBIZ 顺序为 vip, vipLink, site5g, topApp, dwdm, ipcore`, () => {
    const data = loadData(file);
    assert.deepEqual(Array.from(data.KEYBIZ, (item: any) => item.id), [
      'vip', 'vipLink', 'site5g', 'topApp', 'dwdm', 'ipcore',
    ]);
  });

  test(`${name}：Top APP 标题与说明同步为 9 个 APP，不分页签，页脚保留异常/正常口径`, () => {
    const data = loadData(file);
    assert.equal(data.S.zh['keybiz.topApp'], 'VMAX Top APP 流量');
    assert.equal(data.S.en['keybiz.topApp'], 'VMAX Top APP Traffic');
    assert.match(data.S.zh['keybiz.sub'], /9 个 APP/);
    assert.match(data.S.en['keybiz.sub'], /9 APPs/);
    assert.doesNotMatch(data.S.zh['keybiz.sub'] + data.S.zh['keybiz.topAppTip'], /Video|Social Traffic/);
    assert.doesNotMatch(data.S.en['keybiz.sub'] + data.S.en['keybiz.topAppTip'], /Video|Social Traffic/);
    assert.equal(data.S.zh['keybiz.topAppVideoApps'], '异常 APP');
    assert.equal(data.S.zh['keybiz.topAppSocialApps'], '正常 APP');
    assert.equal(data.S.en['keybiz.topAppVideoApps'], 'Abnormal APPs');
    assert.equal(data.S.en['keybiz.topAppSocialApps'], 'Normal APPs');
  });
}

for (const { name, file } of SOURCES) {
  test(`${name}：Top APP 卡片大数字为 9，不再显示 7+2`, () => {
    const source = readFileSync(file, 'utf8');
    assert.doesNotMatch(source, /value: '7\+2'/);
    assert.equal((source.match(/value: '9'/g) ?? []).length, 2);
  });
}
