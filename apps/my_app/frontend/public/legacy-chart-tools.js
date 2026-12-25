/* legacy-chart-tools.js —— 遗留静态页图表卡统一工具栏（最大化 / 复制图表图片）。
 *
 * 用法（ECharts 页面最省事）：
 *   <link rel="stylesheet" href="./legacy-chart-tools.css">
 *   <script src="./legacy-chart-tools.js"></script>
 *   <script>
 *     LegacyChartTools.observeECharts({
 *       container: function(dom) { return dom.closest('.panel'); },
 *       header: function(container) { return container.querySelector('.panel-title'); },
 *       filter: function(dom) { return dom.offsetWidth >= 160; },
 *     });
 *   </script>
 *
 * Chart.js / 自绘 Canvas 用 LegacyChartTools.attach({ chartDom, container, header,
 * getChart/getCanvas/onResize, background, title, labels })。attach 通过
 * `chartDom.__lctAttached` 防重复；动态重渲染的页面用 observeECharts / 重新调用 attach。
 */
(function (global) {
  'use strict';
  var doc = global.document;
  var EN = {
    group: 'Chart actions', maximize: 'Maximize', restore: 'Restore',
    maximizeLabel: 'Maximize {{title}}', copy: 'Copy chart image',
    copyLabel: 'Copy chart image: {{title}}', copied: 'Chart image copied',
    copyFail: 'Copy failed. Please try again.',
  };
  var ZH = {
    group: '图表操作', maximize: '最大化', restore: '还原',
    maximizeLabel: '最大化 {{title}}', copy: '复制图表图片',
    copyLabel: '复制图表图片：{{title}}', copied: '已复制图表图片',
    copyFail: '复制失败，请重试',
  };
  var activeHandle = null;

  function resolve(value, arg) {
    return typeof value === 'function' ? value(arg) : value;
  }
  function format(template, title) {
    return String(template || '').replace(/\{\{title\}\}/g, title || '');
  }
  function isZh() {
    return String(doc.documentElement.lang || '').toLowerCase().indexOf('zh') === 0;
  }
  function cssVar(name) {
    try { return getComputedStyle(doc.documentElement).getPropertyValue(name).trim(); }
    catch (e) { return ''; }
  }
  function isOpaqueColor(color) {
    var s = String(color || '').trim().toLowerCase();
    if (!s || s === 'transparent' || s === 'inherit' || s === 'initial') return false;
    if (s.charAt(0) === '#') {
      var h = s.slice(1);
      if (h.length === 3 || h.length === 6) return true;
      if (h.length === 4) return h.charAt(3) === 'f';
      if (h.length === 8) return h.slice(6) === 'ff';
      return false;
    }
    var m = s.match(/^rgba?\(([^)]+)\)$/);
    if (!m) return false;
    var parts = m[1].replace('/', ' ').split(/[,\s]+/).filter(Boolean);
    return parts.length < 4 ? true : parseFloat(parts[3]) >= 1;
  }
  function defaultBackground(container) {
    var panel = cssVar('--panel') || cssVar('--surface-bg');
    if (isOpaqueColor(panel)) return panel;
    if (container) {
      var bg = getComputedStyle(container).backgroundColor;
      if (isOpaqueColor(bg)) return bg;
    }
    /* 旧玻璃主题的 --panel 是 rgba(255,255,255,.68) 这类半透明值，不能直接当导出底色；
     * 半透明一律退回不透明实色，确保复制图片 alpha 恒为 255。 */
    return doc.documentElement.getAttribute('data-theme') === 'light' ? '#ffffff' : '#08122c';
  }
  function pixelRatioFor(width) {
    width = Number(width) || 600;
    return Math.max(2, Math.min(4, Math.ceil(1200 / Math.max(1, width))));
  }
  function dataUrlToBlob(dataUrl) {
    var parts = String(dataUrl || '').split(',');
    if (parts.length !== 2 || !/^data:image\/png;base64$/i.test(parts[0])) {
      throw new Error('invalid chart PNG data URL');
    }
    var bin = atob(parts[1]);
    var bytes = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new Blob([bytes], { type: 'image/png' });
  }
  function canvasToPngDataUrl(canvas, bg) {
    if (!canvas || !canvas.width || !canvas.height) throw new Error('chart canvas empty');
    var c = doc.createElement('canvas');
    c.width = canvas.width;
    c.height = canvas.height;
    var ctx = c.getContext('2d');
    ctx.fillStyle = bg || '#ffffff';
    ctx.fillRect(0, 0, c.width, c.height);
    ctx.drawImage(canvas, 0, 0);
    return c.toDataURL('image/png');
  }
  function copyPng(dataUrl) {
    if (!global.navigator || !global.navigator.clipboard
        || typeof global.navigator.clipboard.write !== 'function'
        || typeof global.ClipboardItem === 'undefined') {
      return Promise.reject(new Error('clipboard image API unavailable'));
    }
    return global.navigator.clipboard.write([
      new global.ClipboardItem({ 'image/png': dataUrlToBlob(dataUrl) }),
    ]);
  }
  function defaultContainer(chartDom) {
    return chartDom.closest('.card, .panel, .probe-card, .t5-card, .radar-item, .ind-card') || chartDom.parentElement;
  }
  function defaultHeader(container) {
    return container.querySelector('.ph, .p-head, .panel-title, .pc-title, .t5-name, .radar-name, .card-head, .ind-title, h3') || null;
  }
  function resizeSoon(opts, chartDom, isMax) {
    var run = function () {
      try {
        if (opts.onResize) { opts.onResize(chartDom, isMax); return; }
        var chart = resolve(opts.getChart, chartDom);
        if (chart && typeof chart.resize === 'function') chart.resize();
      } catch (e) { /* 过渡期间图表可能已销毁 */ }
    };
    global.requestAnimationFrame(function () {
      global.requestAnimationFrame(run);
      global.setTimeout(run, 120);
    });
  }
  function attach(opts) {
    opts = opts || {};
    var chartDom = typeof opts.chartDom === 'string' ? doc.getElementById(opts.chartDom) : resolve(opts.chartDom);
    if (!chartDom || !chartDom.parentElement || chartDom.__lctAttached) return chartDom && chartDom.__lctHandle || null;
    var overlay = resolve(opts.overlay, chartDom);
    var container = resolve(opts.container, chartDom) || defaultContainer(chartDom);
    if (!container) return null;
    if (!overlay && container.querySelector('.lct-tools')) {
      chartDom.__lctAttached = true;
      return null;
    }
    var header = null;
    if (overlay) {
      /* 一卡多图（如探针卡的柱状图 + 折线图）：不能挤进同一个卡头，把每个图表
       * 包进自己的轻量壳，工具以右上角浮层展示，最大化也只放大这一张图。 */
      container = doc.createElement('div');
      container.className = 'lct-chart-shell';
      chartDom.parentNode.insertBefore(container, chartDom);
      container.appendChild(chartDom);
    } else {
      header = resolve(opts.header, container) || defaultHeader(container);
      if (!header) {
        header = doc.createElement('div');
        header.className = 'lct-created-header';
        container.insertBefore(header, container.firstChild);
      }
    }
    var labels = Object.assign({}, isZh() ? ZH : EN,
      typeof opts.labels === 'function' ? opts.labels() : (opts.labels || {}));
    var title = resolve(opts.title, container)
      || ((header && header.textContent) || '').replace(/\s+/g, ' ').trim() || (isZh() ? '图表' : 'Chart');
    if (header) header.classList.add('lct-header');
    chartDom.classList.add('lct-chart-target');
    var wraps = [];
    for (var p = chartDom.parentElement; p && p !== container; p = p.parentElement) {
      p.classList.add('lct-flex-wrap');
      wraps.push(p);
    }
    var tools = doc.createElement('div');
    tools.className = 'lct-tools';
    tools.setAttribute('role', 'group');
    tools.setAttribute('aria-label', labels.group);
    var tip = doc.createElement('span');
    tip.className = 'lct-feedback';
    tip.setAttribute('role', 'status');
    tip.setAttribute('aria-live', 'polite');
    var maxBtn = doc.createElement('button');
    maxBtn.type = 'button';
    maxBtn.className = 'lct-btn lct-btn-max';
    maxBtn.title = labels.maximize;
    maxBtn.setAttribute('aria-label', format(labels.maximizeLabel, title));
    maxBtn.setAttribute('aria-pressed', 'false');
    maxBtn.textContent = '⛶';
    var copyBtn = doc.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'lct-btn lct-btn-copy';
    copyBtn.title = labels.copy;
    copyBtn.setAttribute('aria-label', format(labels.copyLabel, title));
    copyBtn.textContent = '⧉';
    tools.appendChild(tip);
    tools.appendChild(maxBtn);
    tools.appendChild(copyBtn);
    if (overlay) {
      tools.classList.add('lct-tools--overlay');
      container.appendChild(tools);
    } else {
      header.appendChild(tools);
    }

    var isMax = false;
    var feedbackTimer = 0;
    var copyJob = 0;
    var savedAncestors = [];
    function neutralizeContainingBlock() {
      /* backdrop-filter / transform / filter 等会让 position:fixed 相对该祖先定位。
       * 最大化期间临时清掉，还原时逐元素恢复原始内联 style（SOC 雷达卡位于
       * backdrop-filter 的 .panel 内就是这种情形）。 */
      savedAncestors = [];
      for (var p = container.parentElement; p && p !== doc.body && p !== doc.documentElement; p = p.parentElement) {
        var s = getComputedStyle(p);
        var needs = s.transform !== 'none' || s.translate !== 'none' || s.rotate !== 'none'
          || s.scale !== 'none' || s.perspective !== 'none' || s.filter !== 'none'
          || s.backdropFilter !== 'none' || /(layout|paint|strict|content)/.test(s.contain || '')
          || (s.willChange && s.willChange !== 'auto');
        if (!needs) continue;
        savedAncestors.push({ el: p, style: p.getAttribute('style') });
        p.style.setProperty('transform', 'none', 'important');
        p.style.setProperty('translate', 'none', 'important');
        p.style.setProperty('rotate', 'none', 'important');
        p.style.setProperty('scale', 'none', 'important');
        p.style.setProperty('perspective', 'none', 'important');
        p.style.setProperty('filter', 'none', 'important');
        p.style.setProperty('backdrop-filter', 'none', 'important');
        p.style.setProperty('-webkit-backdrop-filter', 'none', 'important');
        p.style.setProperty('contain', 'none', 'important');
        p.style.setProperty('will-change', 'auto', 'important');
      }
    }
    function restoreContainingBlock() {
      savedAncestors.forEach(function (item) {
        if (item.style === null) item.el.removeAttribute('style');
        else item.el.setAttribute('style', item.style);
      });
      savedAncestors = [];
    }
    function clearFeedback() {
      if (feedbackTimer) { global.clearTimeout(feedbackTimer); feedbackTimer = 0; }
      tip.textContent = '';
      tip.classList.remove('show', 'err');
      copyBtn.textContent = '⧉';
      copyBtn.classList.remove('is-ok', 'is-err');
    }
    function showFeedback(ok) {
      clearFeedback();
      tip.textContent = ok ? labels.copied : labels.copyFail;
      tip.classList.toggle('err', !ok);
      tip.classList.add('show');
      copyBtn.textContent = ok ? '✓' : '!';
      copyBtn.classList.toggle('is-ok', ok);
      copyBtn.classList.toggle('is-err', !ok);
      feedbackTimer = global.setTimeout(clearFeedback, 2000);
    }
    function setMax(on) {
      if (on === isMax) return;
      if (on && activeHandle && activeHandle !== handle) activeHandle.restore();
      if (on) neutralizeContainingBlock();
      isMax = on;
      container.classList.toggle('lct-max', on);
      if (activeHandle === handle || on) activeHandle = on ? handle : (activeHandle === handle ? null : activeHandle);
      maxBtn.textContent = on ? '🗗' : '⛶';
      maxBtn.title = on ? labels.restore : labels.maximize;
      maxBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
      if (!on) restoreContainingBlock();
      resizeSoon(opts, chartDom, on);
    }
    function restore() {
      if (!isMax) return;
      setMax(false);
      global.requestAnimationFrame(function () { try { maxBtn.focus(); } catch (e) {} });
    }
    function buildDataUrl() {
      var bg = resolve(opts.background, container) || defaultBackground(container);
      return Promise.resolve().then(function () {
        if (opts.getDataUrl) return resolve(opts.getDataUrl, chartDom);
        var chart = resolve(opts.getChart, chartDom);
        if (chart && typeof chart.getDataURL === 'function') {
          var w = typeof chart.getWidth === 'function' ? chart.getWidth() : 600;
          return chart.getDataURL({ type: 'png', pixelRatio: pixelRatioFor(w), backgroundColor: bg });
        }
        var canvas = resolve(opts.getCanvas, chartDom) || chartDom.querySelector('canvas');
        return canvasToPngDataUrl(canvas, bg);
      });
    }
    function handleCopy() {
      var job = ++copyJob;
      clearFeedback();
      buildDataUrl().then(copyPng).then(function () {
        if (copyJob === job) showFeedback(true);
      }, function (err) {
        if (copyJob !== job) return;
        if (global.console) console.warn('copy chart', err);
        showFeedback(false);
      });
    }
    maxBtn.addEventListener('click', function (ev) {
      if (ev && ev.stopPropagation) ev.stopPropagation();
      if (isMax) restore(); else setMax(true);
    });
    copyBtn.addEventListener('click', function (ev) {
      if (ev && ev.stopPropagation) ev.stopPropagation();
      handleCopy();
    });
    var handle = {
      chartDom: chartDom, container: container, header: header, tools: tools, button: maxBtn,
      setMax: setMax, restore: restore, copy: handleCopy,
    };
    chartDom.__lctAttached = true;
    chartDom.__lctHandle = handle;
    return handle;
  }
  function enhanceAll(specs) {
    var out = [];
    (specs || []).forEach(function (spec) {
      var dom = typeof spec.chartDom === 'string' ? doc.getElementById(spec.chartDom) : resolve(spec.chartDom);
      if (!dom) return;
      var merged = Object.assign({}, spec, { chartDom: dom });
      var h = attach(merged);
      if (h) out.push(h);
    });
    return out;
  }
  function enhanceECharts(root, opts) {
    opts = opts || {};
    var scope = typeof root === 'string' ? doc.querySelector(root) : (root || doc);
    if (!scope || !scope.querySelectorAll) return [];
    var echarts = global.echarts;
    if (!echarts || typeof echarts.getInstanceByDom !== 'function') return [];
    var nodes = scope.querySelectorAll('[_echarts_instance_]');
    var out = [];
    Array.prototype.forEach.call(nodes, function (dom) {
      if (dom.__lctAttached) {
        /* 页面切语言时可能重写标题栏 innerHTML（如 cxo_dashboard 的 h3#mapTitle），
         * 把挂进去的工具按钮一起冲掉；检测到旧标题节点已脱离或不再含工具就重新挂。 */
        var old = dom.__lctHandle;
        if (old && old.header && (!old.header.isConnected || !old.header.contains(old.tools))) {
          dom.__lctAttached = false;
        } else {
          return;
        }
      }
      if (opts.filter && !opts.filter(dom)) return;
      var inst = echarts.getInstanceByDom(dom);
      if (!inst) return;
      var config = Object.assign({}, opts, {
        chartDom: dom,
        getChart: function () { return echarts.getInstanceByDom(dom); },
      });
      delete config.root;
      var h = attach(config);
      if (h) out.push(h);
    });
    return out;
  }
  /**
   * 自绘 SVG + HTML 轴标签/图例的页面（ip-trace）没有 ECharts/Chart.js 的导出 API。
   * 这里把根容器内的 SVG 图片逐张栅格化到同尺寸 canvas，再按原 DOM 位置重绘
   * 可见文字与少量色块（图例线段），生成不透明的 PNG 图片；工具栏本身不进入图片。
   * 得到的不是浏览器截图：不包含边框/渐变底，但保留了图表、轴标签、图例与统计值。
   */
  function loadSvgImage(svg) {
    return new Promise(function (resolve, reject) {
      var clone = svg.cloneNode(true);
      clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
      var rect = svg.getBoundingClientRect();
      if (!clone.getAttribute('width')) clone.setAttribute('width', String(rect.width || 300));
      if (!clone.getAttribute('height')) clone.setAttribute('height', String(rect.height || 200));
      var xml = new XMLSerializer().serializeToString(clone);
      var img = new Image();
      img.onload = function () { resolve(img); };
      img.onerror = function () { reject(new Error('SVG image load failed')); };
      img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(xml);
    });
  }
  function captureDomToPng(root, opts) {
    opts = opts || {};
    return new Promise(function (resolvePromise, rejectPromise) {
      var rr = root.getBoundingClientRect();
      if (!rr.width || !rr.height) { rejectPromise(new Error('chart container is empty')); return; }
      var ratio = opts.pixelRatio || pixelRatioFor(rr.width);
      var canvas = doc.createElement('canvas');
      canvas.width = Math.max(1, Math.round(rr.width * ratio));
      canvas.height = Math.max(1, Math.round(rr.height * ratio));
      var ctx = canvas.getContext('2d');
      if (!ctx) { rejectPromise(new Error('canvas 2d unavailable')); return; }
      ctx.fillStyle = resolve(opts.background) || defaultBackground(root);
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.scale(ratio, ratio);
      var svgs = Array.prototype.slice.call(root.querySelectorAll('svg'));
      var jobs = svgs.map(function (svg) {
        var br = svg.getBoundingClientRect();
        if (br.width < 1 || br.height < 1) return Promise.resolve();
        return loadSvgImage(svg).then(function (img) {
          ctx.drawImage(img, br.left - rr.left, br.top - rr.top, br.width, br.height);
        });
      });
      Promise.all(jobs).then(function () {
        // 图例线段等小色块：只画很小的非透明背景块，避免把整张卡背景覆盖掉。
        if (opts.colorSelector) {
          Array.prototype.forEach.call(root.querySelectorAll(opts.colorSelector), function (el) {
            var r = el.getBoundingClientRect();
            var bg = getComputedStyle(el).backgroundColor;
            if (r.width >= 2 && r.width <= 40 && r.height >= 1 && r.height <= 12
                && bg && bg !== 'rgba(0, 0, 0, 0)' && bg !== 'transparent') {
              ctx.fillStyle = bg;
              ctx.fillRect(r.left - rr.left, r.top - rr.top, r.width, r.height);
            }
          });
        }
        // 按原位置重绘可见文字（HTML 轴标签 / 图例 / 标题 / 统计值）；跳过工具栏与 SVG 内文字。
        var walker = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
          acceptNode: function (node) {
            var p = node.parentElement;
            if (!p || !node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
            if (p.closest('.lct-tools') || p.closest('svg') || p.closest('script, style')) return NodeFilter.FILTER_REJECT;
            var cs = getComputedStyle(p);
            if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return NodeFilter.FILTER_REJECT;
            if ((cs.fontFamily || '').indexOf('Material Symbols') >= 0) return NodeFilter.FILTER_REJECT;
            return NodeFilter.FILTER_ACCEPT;
          },
        });
        var node;
        while ((node = walker.nextNode())) {
          var p = node.parentElement;
          var cs = getComputedStyle(p);
          var text = node.nodeValue.trim();
          var range = doc.createRange();
          range.selectNodeContents(node);
          var rects = range.getClientRects();
          ctx.font = [cs.fontStyle, cs.fontWeight, cs.fontSize, cs.fontFamily].join(' ');
          ctx.fillStyle = cs.color;
          ctx.textBaseline = 'middle';
          for (var i = 0; i < rects.length; i++) {
            var tr = rects[i];
            if (tr.width < 1 || tr.height < 1) continue;
            ctx.fillText(text, tr.left - rr.left, tr.top - rr.top + tr.height / 2);
          }
        }
        resolvePromise(canvas.toDataURL('image/png'));
      }).catch(rejectPromise);
    });
  }
  var escapeBound = false;
  function bindEscape() {
    if (escapeBound) return;
    escapeBound = true;
    doc.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape' && activeHandle) activeHandle.restore();
    });
  }
  bindEscape();
  global.LegacyChartTools = {
    attach: attach,
    enhanceAll: enhanceAll,
    enhanceECharts: enhanceECharts,
    captureDomToPng: captureDomToPng,
    copyPng: copyPng,
    dataUrlToBlob: dataUrlToBlob,
    canvasToPngDataUrl: canvasToPngDataUrl,
    defaultBackground: defaultBackground,
    pixelRatioFor: pixelRatioFor,
    restoreMax: function () { if (activeHandle) activeHandle.restore(); },
    observeECharts: function (opts) {
      opts = opts || {};
      var root = resolve(opts.root) || doc.body;
      var scheduled = 0;
      function run() {
        scheduled = 0;
        enhanceECharts(root, opts);
      }
      function schedule() {
        if (scheduled) return;
        scheduled = global.setTimeout(run, 60);
      }
      run();
      if (global.MutationObserver) new global.MutationObserver(schedule).observe(root, { childList: true, subtree: true });
      global.addEventListener('resize', schedule);
      return { run: run, schedule: schedule };
    },
  };
})(window);
