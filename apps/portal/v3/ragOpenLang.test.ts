/**
 * RAG（Open WebUI）新窗口打开的语言贯通回归测试（2026-12-14）。
 *
 * 背景：v3 的 `#qaOpen` 与 MsPortal 查看器的外部打开按钮原先直接用目录原始
 * URL（存量仍是 https://192.168.100.27/）。这条直连既绕过 .20:9443 反代，又
 * 不带 Open WebUI 认的 ?lang=，英文门户点开落到本 origin 的 localStorage.locale /
 * 浏览器语言，界面是中文。修复后内嵌 iframe 与新窗口共用统一出口：
 * https://192.168.100.20:9443/?lang=en|zh，中英文都显式传递。
 *
 * 静态壳没有模块导出，这里从源码抽出几个纯函数，在 vm 里用假 state 验证返回值；
 * 另用源码断言守住「调用点真的用了助手，而不是退回原始 URL」。
 *
 * 运行：npm test（已登记到 apps/portal/package.json）。
 */
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const RAG_EXIT = 'https://192.168.100.20:9443/';
const OLD_RAG_URLS = [
  'https://192.168.100.27/',
  'https://192.168.100.27:8443/',
  'http://192.168.100.27:3000/',
  'https://192.168.100.20:9443/',
  'https://192.168.100.20:9443/?lang=old',
];

const OLBR_SOURCES = [
  { name: 'v3', file: new URL('./olbrportal/assets/olbr.js', import.meta.url) },
  { name: 'v4', file: new URL('../v4/olbrportal/assets/olbr.js', import.meta.url) },
];

const VIEWER_FILE = new URL('../MsPortal/assets/viewer.js', import.meta.url);

/** 按大括号配对抽出函数源码；只用于本测试点名的几个短函数（内部不含带花括号的字符串/注释）。 */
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

function loadOlbrHelpers(file: URL) {
  const source = readFileSync(file, 'utf8');
  const context: any = { state: { lang: 'en' } };
  vm.createContext(context);
  /* 真实的 langVal() 定义在 v3/v4 文件别处；测试只给它一个同口径的替身。 */
  vm.runInContext(
    'function langVal() { return state.lang === "en" ? "en" : "zh"; }',
    context,
  );
  const helpers = ['isRagUrl', 'ragSrc', 'qaOpenSrc']
    .map((name) => extractFunction(source, name))
    .join('\n');
  vm.runInContext(helpers, context, { filename: String(file) });
  return { source, context };
}

function loadViewerHelper() {
  const source = readFileSync(VIEWER_FILE, 'utf8');
  const context: any = { LANG: 'en' };
  vm.createContext(context);
  const helper = extractFunction(source, 'externalOpenSrc');
  vm.runInContext(helper, context, { filename: String(VIEWER_FILE) });
  return { source, context };
}

for (const { name, file } of OLBR_SOURCES) {
  test(`${name}：RAG 新窗口与内嵌共用 .20:9443 出口，并显式带当前语言`, () => {
    const { source, context } = loadOlbrHelpers(file);

    for (const lang of ['en', 'zh']) {
      context.state.lang = lang;
      const expected = `${RAG_EXIT}?lang=${lang}`;
      assert.equal(context.ragSrc(), expected, `${name}/${lang} ragSrc`);
      for (const raw of OLD_RAG_URLS) {
        const tab = { key: 'rag', item: { url: raw } };
        assert.equal(context.qaOpenSrc(tab), expected, `${name}/${lang} qaOpenSrc(${raw})`);
      }
    }

    assert.equal(context.qaOpenSrc(null), '#');
    assert.equal(context.qaOpenSrc({ key: 'rag', item: {} }), '#');
    assert.equal(context.isRagUrl(''), false);
    /* 非 RAG 页签保持目录原 URL：my_app 新窗口要完整页，不能带 embed / maponly。 */
    for (const raw of [
      '/myapp/?page=olibTopo&view=physical',
      '/myapp/?page=tables&table=master_site_db',
      '/myapp/?page=eflow_qa',
      'https://example.com/board',
    ]) {
      assert.equal(context.qaOpenSrc({ item: { url: raw } }), raw, `${name} 非 RAG 原样`);
    }

    /* 调用点真的用了助手：锚点不能退回 cur.item.url。 */
    assert.match(source, /id="qaOpen" href="' \+ esc\(qaOpenSrc\(cur\)\)/);
    assert.match(source, /if \(u && isRagUrl\(u\)\) return ragSrc\(\);/);
    /* 旧实现只在英文时带参数；现在中英文都必须经过 ragSrc()。 */
    assert.doesNotMatch(source, /state\.lang === 'en' \? '\?lang=en' : ''/);
  });
}

test('Viewer：外部打开按钮与重载按钮对 RAG 都走 .20:9443 + ?lang=，其它外链原样', () => {
  const { source, context } = loadViewerHelper();

  for (const lang of ['en', 'zh']) {
    context.LANG = lang;
    const expected = `${RAG_EXIT}?lang=${lang}`;
    for (const raw of OLD_RAG_URLS) {
      assert.equal(context.externalOpenSrc(raw), expected, `viewer/${lang} ${raw}`);
    }
  }

  context.LANG = 'en';
  assert.equal(context.externalOpenSrc(''), '');
  assert.equal(context.externalOpenSrc(undefined), '');
  /* 第三方系统不认识 lang，不能顺手加参数（UME 等还按 URL 做校验）。 */
  for (const raw of [
    'https://10.100.28.27:28001/api/oauth2/v1/authorize?scope=user.login',
    'https://example.com/path?a=1',
  ]) {
    assert.equal(context.externalOpenSrc(raw), raw, '非 RAG 外链原样');
  }

  assert.match(source, /phBtn\.href = externalOpenSrc\(it\.url\);/);
  const calls = source.match(/openExternal\(externalOpenSrc\(current\.url\)\)/g) ?? [];
  assert.equal(calls.length, 2, 'reloadBtn 与 openBtn 两处都要走 externalOpenSrc');
  assert.doesNotMatch(source, /phBtn\.href = it\.url\s*;/);
});
