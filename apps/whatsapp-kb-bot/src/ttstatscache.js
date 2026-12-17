/**
 * 工单统计查询的短 TTL 缓存 + 单飞 + 陈旧结果兜底。
 *
 * 背景（2026-12-16）：`how many TT today?` 曾因 my_app 后端周期预热/镜像
 * 抢占资源，HTTP 查询超过 15s 后落到又慢又旧的本地 SQLite 副本，用户等了 38s。
 * 这里给助手统计查询留一份「最近一次成功结果」：
 *   - TTL 内直接复用（默认 5s，秒级数据可接受的短缓存）；
 *   - 同一 key 并发只发一次请求（单飞）；
 *   - TTL 过期后先等实时查询最多 waitMs（默认 800ms）；还没回来但旧结果
 *     未超过 staleMs（默认 120s）时立即返回旧结果，后台请求继续更新缓存；
 *   - 实时查询失败时，只要旧结果未过期就返回旧结果，不再落到旧 SQLite 副本。
 */
export class StatsTtlCache {
  constructor({
    ttlMs = 5000,
    staleMs = 120000,
    waitMs = 800,
    now = Date.now,
    setTimer = setTimeout,
    clearTimer = clearTimeout,
  } = {}) {
    this.ttlMs = Math.max(0, Number(ttlMs) || 0);
    this.staleMs = Math.max(0, Number(staleMs) || 0);
    this.waitMs = Math.max(0, Number(waitMs) || 0);
    this.now = now;
    this.setTimer = setTimer;
    this.clearTimer = clearTimer;
    this.entries = new Map();
    this.inflight = new Map();
  }

  _staleResult(entry) {
    return {
      data: entry.data,
      cached: true,
      stale: true,
      ageMs: Math.max(0, this.now() - entry.at),
    };
  }

  /**
   * @param {string} key
   * @param {() => Promise<any>} loader
   * @returns {Promise<{data:any,cached:boolean,stale:boolean,ageMs:number}>}
   */
  async get(key, loader) {
    if (this.ttlMs <= 0 && this.staleMs <= 0) {
      return { data: await loader(), cached: false, stale: false, ageMs: 0 };
    }
    const now = this.now();
    let entry = this.entries.get(key);
    if (entry && this.ttlMs > 0 && now - entry.at <= this.ttlMs) {
      return { data: entry.data, cached: true, stale: false, ageMs: Math.max(0, now - entry.at) };
    }
    if (entry && now - entry.at > this.staleMs) {
      this.entries.delete(key);
      entry = undefined;
    }

    let pending = this.inflight.get(key);
    if (!pending) {
      const fetched = Promise.resolve()
        .then(loader)
        .then((data) => {
          this.entries.set(key, { data, at: this.now() });
          return data;
        });
      const tracked = fetched.finally(() => {
        if (this.inflight.get(key) === tracked) this.inflight.delete(key);
      });
      this.inflight.set(key, tracked);
      tracked.catch(() => {}); // 超时返回旧结果后，后台失败不能成为 unhandled rejection
      pending = tracked;
    }

    if (!entry) return { data: await pending, cached: false, stale: false, ageMs: 0 };

    let timer;
    const outcome = await Promise.race([
      pending.then(
        (data) => ({ kind: 'fresh', data }),
        (error) => ({ kind: 'error', error })
      ),
      new Promise((resolve) => {
        timer = this.setTimer(() => resolve({ kind: 'timeout' }), this.waitMs);
      }),
    ]);
    if (timer !== undefined) this.clearTimer(timer);

    if (outcome.kind === 'fresh') {
      return { data: outcome.data, cached: false, stale: false, ageMs: 0 };
    }
    if (outcome.kind === 'error') {
      if (this.now() - entry.at <= this.staleMs) return this._staleResult(entry);
      throw outcome.error;
    }
    // 等待期间也可能跨过 stale 上限；此时不能再把旧值交给用户，继续等待
    // 同一个实时请求，让调用方拿到新值或真实错误。
    if (this.now() - entry.at <= this.staleMs) return this._staleResult(entry);
    return { data: await pending, cached: false, stale: false, ageMs: 0 };
  }

  clear() {
    this.entries.clear();
    this.inflight.clear();
  }
}
