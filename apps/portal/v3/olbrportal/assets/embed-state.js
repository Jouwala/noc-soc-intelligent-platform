/* 内嵌内容的可见状态：保留门户的延迟加载/回收策略，不让空 iframe 成为无提示白块。 */
(function () {
  'use strict';
  var records = new WeakMap();
  var SLOW_MS = 30000;

  function isBlank(frame) {
    var src = frame.getAttribute('src');
    return !src || src === 'about:blank';
  }

  function clearWait(record) {
    window.clearTimeout(record.timer);
    record.timer = null;
    if (record.contentObserver) record.contentObserver.disconnect();
    record.contentObserver = null;
  }

  function setPhase(record, phase) {
    var frame = record.frame;
    var labels = record.options.labels();
    var focused = record.box.contains(document.activeElement);
    record.phase = phase;
    record.box.dataset.phase = phase;
    frame.inert = phase !== 'ready';
    frame.setAttribute('aria-busy', phase === 'loading' ? 'true' : 'false');
    if (phase === 'ready') {
      // 只把焦点交给用户主动进入的内容；后台加载完成不抢走其他控件的焦点。
      if (focused) frame.focus();
      record.box.hidden = true;
      return;
    }
    record.box.hidden = false;
    record.title.textContent = frame.title;
    record.message.setAttribute('aria-live', 'off');
    if (phase === 'slow' || phase === 'error') {
      var rect = record.box.getBoundingClientRect();
      if (rect.bottom > 0 && rect.top < window.innerHeight)
        record.message.setAttribute('aria-live', 'polite');
    }
    record.message.textContent = phase === 'loading' ? labels.loading :
      phase === 'slow' ? labels.slow : phase === 'error' ? labels.error : '';
    record.progress.hidden = phase !== 'loading';
    record.progress.setAttribute('aria-label', labels.loading);
    record.button.textContent = (phase === 'slow' || phase === 'error' ? labels.retry : labels.load) +
      (frame.title ? ' · ' + frame.title : '');
    record.button.setAttribute('aria-disabled', phase === 'loading' ? 'true' : 'false');
  }

  function begin(record) {
    clearWait(record);
    if (isBlank(record.frame)) { setPhase(record, 'idle'); return; }
    setPhase(record, 'loading');
    record.timer = window.setTimeout(function () {
      if (!record.frame.isConnected) {
        record.sourceObserver.disconnect();
        clearWait(record);
        records.delete(record.frame);
        return;
      }
      // 慢加载不等于请求失败；不自动重试或取消仍在进行的子页面。
      setPhase(record, 'slow');
    }, SLOW_MS);
  }

  function ready(record) {
    if (isBlank(record.frame)) { begin(record); return; }
    var doc;
    try {
      doc = record.frame.contentDocument;
      // 新 iframe 的初始 about:blank 也会发 load，不能把它当作业务内容就绪。
      if (doc && doc.URL === 'about:blank') return;
    } catch (error) {
      // 跨域嵌入只能依赖真正的 load 事件，不能读取其子文档。
      doc = null;
    }
    var root = doc && (doc.getElementById('root') || doc.body);
    if (root && !root.hasChildNodes()) {
      if (!record.contentObserver) {
        record.contentObserver = new MutationObserver(function () {
          if (root.hasChildNodes()) ready(record);
        });
        record.contentObserver.observe(root, { childList: true, subtree: true });
      }
      return;
    }
    clearWait(record);
    setPhase(record, 'ready');
  }

  function prepare(frame, options) {
    var record = records.get(frame);
    if (record) {
      record.options = options;
      if (record.phase !== 'ready') setPhase(record, record.phase);
      return;
    }
    var box = document.createElement('div');
    box.className = 'embed-state';
    var title = document.createElement('p');
    title.className = 'embed-state-title';
    var message = document.createElement('p');
    message.className = 'embed-state-message';
    message.setAttribute('role', 'status');
    message.setAttribute('aria-live', 'off');
    var progress = document.createElement('progress');
    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'gb';
    box.append(title, message, progress, button);
    // 不移动 iframe 节点：移动已加载 iframe 会丢失其浏览上下文和用户输入。
    frame.parentNode.insertBefore(box, frame);
    record = { frame: frame, box: box, title: title, message: message,
      progress: progress, button: button, options: options, phase: '',
      timer: null, contentObserver: null, sourceObserver: null };
    records.set(frame, record);
    box.addEventListener('pointerdown', function (event) {
      // 防止父面板旧的 pointerdown 激活器和按钮 click 各发一次加载。
      event.stopPropagation();
    });
    button.addEventListener('click', function (event) {
      event.preventDefault();
      event.stopPropagation();
      if (record.phase === 'loading') return;
      record.options.activate();
    });
    frame.addEventListener('load', function () { ready(record); });
    frame.addEventListener('error', function () {
      if (isBlank(frame)) { begin(record); return; }
      clearWait(record);
      setPhase(record, 'error');
    });
    record.sourceObserver = new MutationObserver(function () { begin(record); });
    record.sourceObserver.observe(frame, { attributes: true, attributeFilter: ['src'] });
    begin(record);
  }

  // 地图的语言切换只刷新标题、不重建 iframe，状态文案也要就地更新。
  new MutationObserver(function () {
    document.querySelectorAll('.canvas iframe').forEach(function (frame) {
      var record = records.get(frame);
      if (record && record.phase !== 'ready') setPhase(record, record.phase);
    });
  }).observe(document.documentElement, { attributes: true, attributeFilter: ['lang'] });

  window.OLBR_EMBED_STATE = Object.freeze({ prepare: prepare });
}());
