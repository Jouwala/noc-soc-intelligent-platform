/**
 * v3 门户 my_app 会话预热 + 401 自愈回归测试（2026-12-14）。
 *
 * 背景：/v3/olbrportal/ 在「有 olbr_token、没有/过期 myapp_session」的 origin
 * 上首屏所有 /api/* 都是 401（数据库统计不可用: HTTP 401）。共享脚本
 * assets/team-session.js 必须只用 HttpOnly Cookie 换 myapp_session，不能
 * 再读 localStorage 旧 token；api() 的 401 只能重试一次。
 *
 * 运行：npm test（已登记到 apps/portal/package.json）。
 */
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const SESSION_PATH = new URL('./olbrportal/assets/team-session.js', import.meta.url);
const sessionSource = readFileSync(SESSION_PATH, 'utf8');

interface FakeResponse {
  ok: boolean;
  status: number;
  json: () => Promise<unknown>;
}

function response(status: number, body: unknown = {}): FakeResponse {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  };
}

function loadSession(handler: (url: string, init: any) => Promise<FakeResponse>) {
  const calls: Array<{ url: string; init: any }> = [];
  const listeners = new Map<string, (...args: any[]) => void>();
  let reloads = 0;
  let localStorageTouched = false;

  const sandbox: any = {
    window: {
      addEventListener(event: string, fn: (...args: any[]) => void) {
        listeners.set(event, fn);
      },
    },
    fetch(url: string, init: any) {
      calls.push({ url, init });
      return handler(url, init);
    },
    AbortController,
    setTimeout,
    clearTimeout,
    location: {
      reload() {
        reloads += 1;
      },
    },
    localStorage: {
      getItem() {
        localStorageTouched = true;
        return 'stale-local-storage-token';
      },
      setItem() {
        localStorageTouched = true;
      },
      removeItem() {
        localStorageTouched = true;
      },
    },
    console,
    Promise,
  };
  const context = vm.createContext(sandbox);
  vm.runInContext(sessionSource, context, { filename: 'team-session.js' });
  const session = sandbox.window.OLBR_SESSION;
  assert.ok(session, '脚本必须导出 window.OLBR_SESSION');
  return {
    session,
    calls,
    listeners,
    get reloads() {
      return reloads;
    },
    get localStorageTouched() {
      return localStorageTouched;
    },
  };
}

test('ensure() 只用 HttpOnly Cookie 换会话：POST {}、并发去重、成功后可幂等复用', async () => {
  let release!: (value: FakeResponse) => void;
  const h = loadSession(
    () =>
      new Promise<FakeResponse>((resolve) => {
        release = resolve;
      }),
  );

  const first = h.session.ensure();
  const second = h.session.ensure(true);
  assert.equal(h.calls.length, 1, '并发调用（含 force）只能发一次请求');

  release(response(200));
  const results = await Promise.all([first, second]);
  assert.equal(results[0].ok, true);
  assert.equal(results[1].ok, true);
  assert.equal(h.session.isReady(), true);
  assert.equal(h.localStorageTouched, false, '不能读取 localStorage 的旧门户 token');

  const call = h.calls[0];
  assert.equal(call.url, '/api/auth/portal-login');
  assert.equal(call.init.method, 'POST');
  assert.equal(call.init.credentials, 'same-origin');
  assert.equal(call.init.body, '{}');
  assert.equal(call.init.headers['Content-Type'], 'application/json');
  assert.equal(call.init.headers.Authorization, undefined, '不要带 Bearer 旧 token');
  assert.ok(call.init.signal, '请求应带可中止 signal（8s 超时）');

  assert.equal((await h.session.ensure()).ok, true);
  assert.equal(h.calls.length, 1, '已成功且非 force 时不再换会话');
});

test('ensure() 失败时返回 ok:false，后续允许重试并恢复', async () => {
  let status = 503;
  const h = loadSession(async () => response(status));
  assert.equal((await h.session.ensure()).ok, false);
  assert.equal(h.session.isReady(), false);
  assert.equal(h.calls.length, 1);

  status = 200;
  assert.equal((await h.session.ensure()).ok, true);
  assert.equal(h.session.isReady(), true);
  assert.equal(h.calls.length, 2);
});

test('api() 包装遇到 HTTP 401：换一次会话后重试一次并返回结果', async () => {
  const h = loadSession(async () => response(200, { metrics: {} }));
  let dataCalls = 0;
  const wrapped = h.session.retryOn401(async (url: string) => {
    dataCalls += 1;
    if (dataCalls === 1) throw new Error('HTTP 401');
    return { url, data: true };
  });

  assert.deepEqual(await wrapped('/api/portal-qc/summary'), {
    url: '/api/portal-qc/summary',
    data: true,
  });
  assert.equal(dataCalls, 2, '401 后只重试一次');
  assert.equal(h.calls.length, 1, '重试前必须强制换一次 myapp_session');
  assert.equal(h.calls[0].url, '/api/auth/portal-login');
});

test('非 401 错误不换会话、不重试', async () => {
  const h = loadSession(async () => response(200));
  let dataCalls = 0;
  const wrapped = h.session.retryOn401(async () => {
    dataCalls += 1;
    throw new Error('HTTP 503');
  });
  await assert.rejects(() => wrapped('/api/portal-qc/summary'), /HTTP 503/);
  assert.equal(dataCalls, 1);
  assert.equal(h.calls.length, 0);
});

test('重试后仍为 401：不再无限重试，原样抛给调用方', async () => {
  const h = loadSession(async () => response(200));
  let dataCalls = 0;
  const wrapped = h.session.retryOn401(async () => {
    dataCalls += 1;
    throw new Error('HTTP 401');
  });
  await assert.rejects(() => wrapped('/api/portal-qc/summary'), /HTTP 401/);
  assert.equal(dataCalls, 2);
  assert.equal(h.calls.length, 1, '每次包装调用只允许换一次会话');
});

test('换不到会话时 401 直接抛出，不拿原请求再打一次', async () => {
  const h = loadSession(async () => response(400));
  let dataCalls = 0;
  const wrapped = h.session.retryOn401(async () => {
    dataCalls += 1;
    throw new Error('HTTP 401');
  });
  await assert.rejects(() => wrapped('/api/portal-qc/summary'), /HTTP 401/);
  assert.equal(dataCalls, 1);
  assert.equal(h.calls.length, 1);
});

test('bfcache 恢复：强制换会话失败才重载页面', async () => {
  let status = 200;
  const h = loadSession(async () => response(status));
  const pageshow = h.listeners.get('pageshow');
  assert.ok(pageshow, '必须监听 pageshow');
  pageshow({ persisted: true });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(h.reloads, 0);
  assert.equal(h.calls.length, 1);

  status = 401;
  pageshow({ persisted: true });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(h.reloads, 1);
});

test('主门户与团队门户都在 olbr.js 之前加载共享会话脚本', () => {
  for (const rel of ['./olbrportal/index.html', './team_portal/index.html']) {
    const html = readFileSync(new URL(rel, import.meta.url), 'utf8');
    const sessionAt = html.indexOf('<script src="assets/team-session.js"></script>');
    const olbrAt = html.indexOf('<script src="assets/olbr.js"></script>');
    assert.ok(sessionAt >= 0, `${rel} 缺少 assets/team-session.js`);
    assert.ok(olbrAt > sessionAt, `${rel} 的 team-session.js 必须排在 olbr.js 之前`);
  }
});

test('上游 olbr.js 的 api()/boot() 使用共享会话能力', () => {
  const olbr = readFileSync(new URL('./olbrportal/assets/olbr.js', import.meta.url), 'utf8');
  assert.match(olbr, /retryOn401\(apiRaw\)\(u\)/);
  assert.match(olbr, /SESSION\.ensure\(\)/);
  assert.match(olbr, /Promise\.all\(\[probe\(\), warm\]\)/);
});
