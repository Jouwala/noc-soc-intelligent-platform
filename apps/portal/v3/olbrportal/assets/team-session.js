/* ============================================================================
   team-session.js —— 门户页的 my_app 会话预热与 401 自愈
   ----------------------------------------------------------------------------
   2026-12-14：本文件从 v3/team_portal/assets/ 提到 v3/olbrportal/assets/，
   成为 v3 主门户与五个团队门户共用的共享资产（sync_team_assets.py 复制）。
   文件名沿用历史名称，避免 team_portal 已缓存的 index.html 引用 404。

   背景
   ----
   门户页的数据全部来自 **my_app 后端**（QC 汇总、KPI 指标、报告表、看板目录），
   这些接口要求 `myapp_session` Cookie；门户自己的登录态则是另一个 HttpOnly
   Cookie `olbr_token`。两者独立：
     · 在 /uniplam/ 登录后拿到的是 olbr_token，myapp_session 还不存在；
     · myapp_session 也会在 8 小时滑动窗口后过期，或在新 origin 上从未种下；
     · 同一主机的不同 origin（http://127.0.0.1、https://localhost、
       https://192.168.100.20）各有自己的 Cookie 罐，不能互相补位。
   此前只有团队门户会换会话，且还依赖 localStorage 里的旧 token；主门户
   /v3/olbrportal/ 在「有 olbr_token、没有 myapp_session」时 probe() 仍判已
   登录，于是首屏所有 /api/* 都是 401（表现为「数据库统计不可用: HTTP 401」）。

   2026-12-09 门户会话已迁到 HttpOnly Cookie，后端 /api/auth/portal-login
   在 body 没有 token 时直接读 olbr_token。本模块因此：
     · 不再读 localStorage 的 token（那份副本可能已过期，塞进 body 反而会
       覆盖仍然有效的 Cookie）；
     · 统一 POST {} 让后端用 Cookie 换 myapp_session（幂等、并发去重、超时）；
     · retryOn401() 包住 olbr.js 的 api()：401 时强制换一次会话再重试一次，
       重试仍失败才把错误交给调用方显示错误态（不会无限重试）。

   对外只暴露 window.OLBR_SESSION = { ensure, retryOn401, isReady }。
   加载顺序：必须在 assets/olbr.js 之前（两处 index.html 都已按此顺序）。
   ========================================================================== */
(function () {
  'use strict';

  /** 用当前门户 HttpOnly Cookie 换 myapp_session Cookie（my_app 后端接口）。 */
  var PORTAL_LOGIN_URL = '/api/auth/portal-login';

  /** 单次换会话的超时（毫秒）：门户/后端挂住时不能让首屏一直等。 */
  var TIMEOUT_MS = 8000;

  /** 换会话请求去重：同一时刻多个调用共享一个 Promise。 */
  var inFlight = null;
  /** 上一次是否换成功；只用于普通 ensure() 的短路，强制重试 ensure(true) 不受限。 */
  var sessionOk = false;

  /**
   * 建立/续期 myapp_session。
   * @param {boolean=} force 为 true 时即使上次成功也重新换一次（401 自愈用）。
   * @returns {Promise<{ok: boolean, reason?: string, status?: number}>}
   */
  function ensure(force) {
    if (sessionOk && !force) return Promise.resolve({ ok: true });
    if (inFlight) return inFlight;

    var timer = null;
    var controller = null;
    try {
      if (typeof AbortController === 'function') {
        controller = new AbortController();
        timer = setTimeout(function () {
          if (controller) controller.abort();
        }, TIMEOUT_MS);
      }
    } catch (e) { /* 没有 AbortController 时仍发请求，只是没有客户端超时 */ }

    var opts = /** @type {RequestInit} */ ({
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      /* 空 JSON 对象：后端读不到 body token 时自动回落到 olbr_token Cookie。
         绝不把 localStorage 里的旧 token 塞进这里（会顶掉仍然有效的 Cookie）。 */
      body: '{}'
    });
    if (controller) opts.signal = controller.signal;

    var req;
    try {
      req = fetch(PORTAL_LOGIN_URL, opts);
    } catch (e) {
      if (timer) clearTimeout(timer);
      return Promise.resolve({ ok: false, reason: (e && e.message) || String(e), status: 0 });
    }

    inFlight = req.then(function (r) {
      if (!r.ok) {
        var err = new Error('HTTP ' + r.status);
        /** @type {any} */ (err).status = r.status;
        throw err;
      }
      return r.json().catch(function () { return {}; });
    }).then(function () {
      sessionOk = true;
      return { ok: true };
    }).catch(function (e) {
      sessionOk = false;
      return {
        ok: false,
        reason: (e && e.message) || String(e),
        status: (e && e.status) || 0
      };
    }).then(function (out) {
      if (timer) clearTimeout(timer);
      inFlight = null;
      return out;
    });

    return inFlight;
  }

  /* bfcache 护栏：前进/后退恢复页面时页面脚本不会重跑，强制按当前门户
     会话换一次 myapp_session；换不到就重载，让登录门禁重新裁决。 */
  window.addEventListener('pageshow', function (e) {
    if (!e || !e.persisted) return;
    ensure(true).then(function (r) { if (!r.ok) location.reload(); });
  });

  /**
   * 给只读 GET 取数函数包一层 401 自愈。
   * @param {(url: string) => Promise<any>} fn 原始取数函数（错误文案约定含 'HTTP 401'）
   * @returns {(url: string) => Promise<any>}
   */
  function retryOn401(fn) {
    return function (u) {
      return fn(u).catch(function (err) {
        if (!err || String(err.message || '').indexOf('HTTP 401') === -1) throw err;
        /* 只在明确的 HTTP 401 时自愈；换会话失败或二次仍 401 都把错误
           抛回调用方，由各卡片/面板显示错误态，不无限重试。 */
        return ensure(true).then(function (res) {
          if (!res.ok) throw err;
          return fn(u);
        });
      });
    };
  }

  window.OLBR_SESSION = {
    ensure: ensure,
    retryOn401: retryOn401,
    /** 测试/调试用：当前是否已持有 myapp_session */
    isReady: function () { return sessionOk; }
  };
})();
