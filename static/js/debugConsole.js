/*
 * On-screen debug console for nerdflix.
 *
 * Activation: toggled via the Settings popover ("Enable On-Screen Console"),
 * which sets `localStorage.nerdflixDebug = '1'` and reloads the page.
 *
 * Captures console.log/info/warn/error/debug, window errors, unhandled
 * promise rejections, and <video>/<source> media errors, and renders
 * them into a fixed overlay on the page. Useful for debugging on
 * devices where the browser console is unreachable (smart TVs, game
 * consoles, etc.).
 */
(function () {
  if (window.__nerdflixDebugConsole) return;

  var enabled = false;
  try {
    enabled = window.localStorage && localStorage.getItem('nerdflixDebug') === '1';
  } catch (e) { /* ignore */ }

  if (!enabled) return;
  window.__nerdflixDebugConsole = true;

  // --- Overlay UI --------------------------------------------------------
  var box = document.createElement('div');
  box.id = 'nf-debug-console';
  var compactStyle = [
    'position:fixed', 'left:0', 'right:0', 'bottom:0', 'top:auto', 'max-height:45vh',
    'overflow:auto', 'z-index:2147483647', 'background:rgba(0,0,0,0.85)',
    'color:#0f0', 'font:12px/1.3 monospace', 'padding:6px 8px',
    'border-top:2px solid #0f0', 'white-space:pre-wrap', 'word-break:break-all',
    'pointer-events:auto'
  ].join(';');
  var fullStyle = [
    'position:fixed', 'left:0', 'right:0', 'top:0', 'bottom:0', 'max-height:none',
    'overflow:auto', 'z-index:2147483647', 'background:#fff',
    'color:#000', 'font:20px/1.4 monospace', 'padding:16px 20px',
    'border:none', 'white-space:pre-wrap', 'word-break:break-all',
    'pointer-events:auto'
  ].join(';');
  box.style.cssText = compactStyle;
  var fullscreen = false;

  var header = document.createElement('div');
  header.style.cssText = 'display:flex;gap:8px;margin-bottom:4px;color:#fff;align-items:center';
  header.innerHTML =
    '<b style="flex:1">nerdflix debug</b>' +
    '<button id="nf-dbg-full"  style="background:#222;color:#fff;border:1px solid #555;padding:2px 8px">fullscreen</button>' +
    '<button id="nf-dbg-clear" style="background:#222;color:#fff;border:1px solid #555;padding:2px 8px">clear</button>' +
    '<button id="nf-dbg-hide"  style="background:#222;color:#fff;border:1px solid #555;padding:2px 8px">hide</button>' +
    '<button id="nf-dbg-off"   style="background:#222;color:#fff;border:1px solid #555;padding:2px 8px">disable</button>';
  box.appendChild(header);

  var log = document.createElement('div');
  box.appendChild(log);

  var pending = [];
  function attach() {
    if (!document.body) return setTimeout(attach, 50);
    document.body.appendChild(box);
    document.getElementById('nf-dbg-clear').onclick = function () { log.innerHTML = ''; };
    document.getElementById('nf-dbg-hide').onclick = function () { box.style.display = 'none'; };
    document.getElementById('nf-dbg-off').onclick = function () {
      try { localStorage.removeItem('nerdflixDebug'); } catch (e) {}
      box.remove();
    };
    var fullBtn = document.getElementById('nf-dbg-full');
    fullBtn.onclick = function () {
      fullscreen = !fullscreen;
      box.style.cssText = fullscreen ? fullStyle : compactStyle;
      // Header text needs to be readable in both modes.
      header.style.color = fullscreen ? '#000' : '#fff';
      var btns = header.querySelectorAll('button');
      for (var i = 0; i < btns.length; i++) {
        btns[i].style.background = fullscreen ? '#eee' : '#222';
        btns[i].style.color = fullscreen ? '#000' : '#fff';
        btns[i].style.borderColor = fullscreen ? '#888' : '#555';
        btns[i].style.fontSize = fullscreen ? '18px' : '';
        btns[i].style.padding = fullscreen ? '6px 14px' : '2px 8px';
      }
      fullBtn.textContent = fullscreen ? 'compact' : 'fullscreen';
      // Recolor existing log lines.
      var lines = log.children;
      for (var j = 0; j < lines.length; j++) {
        var lvl = lines[j].dataset.level || 'log';
        lines[j].style.color = fullscreen ? '#000' : (colors[lvl] || '#0f0');
        lines[j].style.borderBottom = fullscreen ? 'none' : '1px solid #111';
      }
      log.scrollTop = log.scrollHeight;
    };
    while (pending.length) log.appendChild(pending.shift());
    log.scrollTop = log.scrollHeight;
  }
  attach();

  // --- Formatting --------------------------------------------------------
  function fmt(a) {
    try {
      if (a instanceof Error) return (a.stack || a.message);
      if (a && a.nodeType === 1) return '<' + a.tagName.toLowerCase() + '>';
      if (typeof a === 'object') {
        var seen = [];
        return JSON.stringify(a, function (k, v) {
          if (v && v.nodeType === 1) return '<' + v.tagName.toLowerCase() + '>';
          if (typeof v === 'function') return '[fn]';
          if (typeof v === 'object' && v !== null) {
            if (seen.indexOf(v) !== -1) return '[circular]';
            seen.push(v);
          }
          return v;
        }, 2);
      }
      return String(a);
    } catch (e) { return '[unserializable]'; }
  }

  var colors = { log: '#0f0', info: '#9cf', warn: '#fc6', error: '#f66', debug: '#aaa' };

  function ts() {
    var d = new Date();
    return d.toISOString().slice(11, 23);
  }

  function emit(level, args) {
    var line = document.createElement('div');
    line.dataset.level = level;
    line.style.color = fullscreen ? '#000' : (colors[level] || '#0f0');
    if (!fullscreen) line.style.borderBottom = '1px solid #111';
    line.style.padding = '1px 0';
    var parts = [];
    for (var i = 0; i < args.length; i++) parts.push(fmt(args[i]));
    line.textContent = '[' + ts() + '] ' + level.toUpperCase() + ' ' + parts.join(' ');

    if (log.parentNode) {
      log.appendChild(line);
      while (log.childNodes.length > 500) log.removeChild(log.firstChild);
      log.scrollTop = log.scrollHeight;
    } else {
      pending.push(line);
      if (pending.length > 500) pending.shift();
    }
  }

  // --- Hook console ------------------------------------------------------
  ['log', 'info', 'warn', 'error', 'debug'].forEach(function (lvl) {
    var orig = console[lvl] ? console[lvl].bind(console) : function () {};
    console[lvl] = function () {
      try { emit(lvl, arguments); } catch (e) {}
      try { orig.apply(console, arguments); } catch (e) {}
    };
  });

  // --- Hook global errors ------------------------------------------------
  window.addEventListener('error', function (e) {
    var where = (e.filename || '?') + ':' + (e.lineno || '?') + ':' + (e.colno || '?');
    emit('error', [(e.message || 'error') + ' @ ' + where, (e.error && e.error.stack) || '']);
  });

  window.addEventListener('unhandledrejection', function (e) {
    var r = e.reason;
    emit('error', ['UnhandledRejection:', (r && (r.stack || r.message)) || r]);
  });

  // --- Hook media errors (video/source) ---------------------------------
  document.addEventListener('error', function (e) {
    var t = e.target;
    if (!t) return;
    if (t.tagName === 'VIDEO' || t.tagName === 'SOURCE') {
      var v = t.tagName === 'VIDEO' ? t : t.parentElement;
      var err = v && v.error;
      var codes = { 1: 'MEDIA_ERR_ABORTED', 2: 'MEDIA_ERR_NETWORK', 3: 'MEDIA_ERR_DECODE', 4: 'MEDIA_ERR_SRC_NOT_SUPPORTED' };
      emit('error', [
        'VIDEO error',
        err ? { code: err.code, name: codes[err.code] || '?', message: err.message } : '(no MediaError)',
        'src=' + (t.currentSrc || t.src || '(none)')
      ]);
    }
  }, true);

  // --- Boot info ---------------------------------------------------------
  emit('info', ['debug console attached', { ua: navigator.userAgent, url: location.href }]);
})();
