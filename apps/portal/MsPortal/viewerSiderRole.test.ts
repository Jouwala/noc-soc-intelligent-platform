/**
 * MsPortal 查看器侧栏角色门禁回归测试（2026-12-24）。
 *
 * 要求：admin 默认收起、可以点开；非 admin 的侧栏与折叠按钮都不渲染。
 * 静态壳没有模块导出：这里从 viewer.js 抽出 isAdminRole/applySiderRole，
 * 在 vm 里用假 DOM 验证角色分支；再用源码断言守住 HTML 初始隐藏与
 * 「鉴权完成后才应用角色」的调用顺序（否则非 admin 会闪一下目录）。
 *
 * 运行：npm test（已登记到 apps/portal/package.json）。
 */
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const VIEWER_HTML = new URL('./viewer.html', import.meta.url);
const VIEWER_JS = new URL('./assets/viewer.js', import.meta.url);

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

function runApply(role: unknown) {
  const source = readFileSync(VIEWER_JS, 'utf8');
  const bodyClasses = new Set(['sb-collapsed']);
  const makeEl = () => {
    const attrs: Record<string, string> = { hidden: '' };
    return {
      attrs,
      removeAttribute(k: string) { delete attrs[k]; },
      setAttribute(k: string, v: string) { attrs[k] = v; },
    };
  };
  const sidebar = makeEl();
  const toggle = makeEl();
  const context: any = {
    portalUser: role === undefined ? null : { role },
    document: {
      body: { classList: { add(c: string) { bodyClasses.add(c); } } },
      getElementById(id: string) {
        if (id === 'sidebar') return sidebar;
        if (id === 'toggleSb') return toggle;
        throw new Error(`unexpected id ${id}`);
      },
    },
  };
  vm.createContext(context);
  const code = [extractFunction(source, 'isAdminRole'), extractFunction(source, 'applySiderRole'), 'applySiderRole();'].join('\n');
  vm.runInContext(code, context, { filename: String(VIEWER_JS) });
  return {
    sidebarHidden: Object.prototype.hasOwnProperty.call(sidebar.attrs, 'hidden'),
    toggleHidden: Object.prototype.hasOwnProperty.call(toggle.attrs, 'hidden'),
    collapsed: bodyClasses.has('sb-collapsed'),
  };
}

test('viewer：admin 默认收起，侧栏与折叠按钮可用（不写 localStorage）', () => {
  const r = runApply('admin');
  assert.equal(r.sidebarHidden, false);
  assert.equal(r.toggleHidden, false);
  assert.equal(r.collapsed, true);
});

test('viewer：非 admin 侧栏与折叠按钮都保持 hidden', () => {
  for (const role of ['viewer', 'Admin', '', null, undefined]) {
    const r = runApply(role as any);
    assert.equal(r.sidebarHidden, true, `role=${String(role)} 侧栏应隐藏`);
    assert.equal(r.toggleHidden, true, `role=${String(role)} 折叠按钮应隐藏`);
    assert.equal(r.collapsed, true);
  }
});

test('viewer：角色信息回来前 HTML 初始就隐藏，不闪目录', () => {
  const html = readFileSync(VIEWER_HTML, 'utf8');
  assert.match(html, /<body class="sb-collapsed">/);
  assert.match(html, /<aside id="sidebar" hidden>/);
  assert.match(html, /id="toggleSb"[^>]*\bhidden\b/);
  assert.match(html, /#sidebar\[hidden\],\s*#toggleSb\[hidden\]\s*\{\s*display:\s*none\s*!important;\s*\}/);
  assert.match(html, /body\.sb-collapsed #sidebar\s*\{\s*margin-left:/);
});

test('viewer：鉴权完成后立即应用角色，折叠按钮只切换收起态', () => {
  const source = readFileSync(VIEWER_JS, 'utf8');
  const resolved = source.indexOf('resolveIdentity().then(function (idn)');
  assert.notEqual(resolved, -1);
  const after = source.slice(resolved);
  assert.ok(after.indexOf('applySiderRole();') !== -1);
  assert.ok(after.indexOf('applySiderRole();') < after.indexOf('showAuthGate()'), '应在未登录分支之前应用角色');
  assert.match(source, /classList\.toggle\('sb-collapsed'\)/);
  assert.doesNotMatch(source, /localStorage\.setItem\([^)]*collapsed/i);
});
