// Stills screensaver: a fullscreen slideshow of captured stills laid over the
// current page, so closing it returns to exactly where you were (a playing video
// is paused). Opened by the idle timer and the `activate_screensaver` shortcut
// (keyboard.js) or the settings menu.
//
// Keys while open (they never reach the page underneath):
//   Esc / x  close          ← / →  previous / next     Space  pause / resume
//   Enter    open the still's page                     Delete delete the still
(() => {
  const ICONS = '/static/images/allWebPlayer-icons';
  const IDLE_MS = 1500; // no mouse/key activity before the chrome fades

  let root = null;    // overlay element while open
  let cleanup = null; // tears down timers and listeners

  function transcodeBase() {
    return window.TRANSCODE_SERVER_URL || `http://${window.location.hostname}:9090`;
  }

  function formatTime(sec) {
    const s = Math.floor(Number(sec) || 0);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const pad = (n) => String(n).padStart(2, '0');
    return h > 0 ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`;
  }

  function buildLabel(item) {
    const parts = [];
    if (item.title) parts.push(item.title);
    if (item.year) parts.push(`(${item.year})`);
    if (item.season != null && item.episode != null) {
      parts.push(`S${String(item.season).padStart(2, '0')}E${String(item.episode).padStart(2, '0')}`);
    }
    if (item.episodeTitle) parts.push(`— ${item.episodeTitle}`);
    return parts.join(' ') || 'Untitled';
  }

  function saveStillKeyLabel() {
    const binding = typeof getKeymap === 'function' ? getKeymap().save_still : null;
    if (!binding) return 's';
    const key = binding.value === ' ' ? 'Space' : String(binding.value).replace('Arrow', '');
    const mods = (binding.modifiers || []).join('+');
    return mods ? `${mods}+${key}` : key;
  }

  async function open() {
    if (root) return;
    if (window.UserSettings && UserSettings.whenReady) await UserSettings.whenReady();
    if (root) return; // opened again while waiting
    document.querySelectorAll('video').forEach((video) => video.pause());

    root = document.createElement('div');
    root.className = 'stills-screensaver is-idle';
    root.innerHTML = `
      <div class="stills-top">
        <button type="button" class="stills-nav-btn" data-action="fullscreen" aria-label="Toggle fullscreen"><img src="${ICONS}/fullscreen-alt.svg" alt=""></button>
        <button type="button" class="stills-nav-btn" data-action="close" aria-label="Close"><img src="${ICONS}/xmark-small.svg" alt=""></button>
      </div>
      <div class="stills-gallery"><img alt=""><img alt=""></div>
      <div class="stills-overlay">
        <div>
          <button type="button" class="stills-nav-btn" data-action="prev" aria-label="Previous still"><img src="${ICONS}/caret-left.svg" alt=""></button>
          <button type="button" class="stills-nav-btn" data-action="pause" aria-label="Pause"><img src="${ICONS}/media-pause.svg" alt=""></button>
          <button type="button" class="stills-nav-btn" data-action="next" aria-label="Next still"><img src="${ICONS}/caret-right.svg" alt=""></button>
          <div class="stills-info"></div>
        </div>
        <div class="stills-counter"></div>
      </div>
      <div class="stills-empty" hidden>
        <h2>No captured stills yet</h2>
        <p>Open a movie or episode and press <kbd>${saveStillKeyLabel()}</kbd> while watching to capture a still.</p>
      </div>`;
    document.body.appendChild(root);

    const gallery = root.querySelector('.stills-gallery');
    const imgs = Array.from(gallery.querySelectorAll('img'));
    const info = root.querySelector('.stills-info');
    const counter = root.querySelector('.stills-counter');
    const overlay = root.querySelector('.stills-overlay');
    const empty = root.querySelector('.stills-empty');
    const pauseImg = root.querySelector('[data-action="pause"] img');
    const fullscreenImg = root.querySelector('[data-action="fullscreen"] img');

    const raw = JSON.parse(UserSettings.getItem('capturedStills') || '[]');
    const stills = Array.isArray(raw) ? raw.slice() : [];

    const settings = typeof getPlayerSettings === 'function' ? getPlayerSettings() : null;
    const autoAdvanceMs = Math.max(500, (settings && settings.stillsAutoAdvanceDelay) || 4500);
    // Zoom lasts exactly one slide, so the image reaches its end scale as it is swapped out
    root.style.setProperty('--kb-duration', `${autoAdvanceMs}ms`);
    if (settings && settings.kenBurns) imgs.forEach((el) => el.classList.add('ken-burns'));

    let index = Math.floor(Math.random() * stills.length);
    let active = 0;       // which of the two <img> is visible
    let showCount = 0;    // alternates the Ken Burns direction
    let navHistory = [index];
    let historyPos = 0;
    let shuffleQueue = [];
    let isPaused = false;
    let autoAdvanceTimer = null;
    let idleTimer = null;

    function showEmpty() {
      gallery.hidden = true;
      overlay.hidden = true;
      empty.hidden = false;
      clearTimeout(autoAdvanceTimer);
    }

    function renderInfo(item) {
      const label = buildLabel(item);
      const link = item.pageUrl ? `<a href="${item.pageUrl}">${label}</a>` : label;
      const dop = item.cinematographer
        ? `DOP: <a href="/index.html?q=${encodeURIComponent(item.cinematographer)}">${item.cinematographer}</a> @`
        : '';
      const seek = Number.isFinite(Number(item.seekTime)) ? formatTime(item.seekTime) : '';
      const meta = [dop, seek].filter(Boolean).join(' ');
      info.innerHTML = `<div class="title">${link} <button type="button" class="stills-delete" data-action="delete" aria-label="Delete this still" title="Delete this still">✕</button></div>`
        + (meta ? `<div class="meta">${meta}</div>` : '');
    }

    function show(i) {
      const item = stills[i];
      const next = 1 - active;
      const nextImg = imgs[next];
      const currentImg = imgs[active];
      nextImg.classList.toggle('kb-reverse', (showCount++ % 2) === 1);
      nextImg.onload = () => {
        nextImg.classList.add('is-visible');
        currentImg.classList.remove('is-visible');
        active = next;
      };
      nextImg.onerror = () => {
        console.warn('Still failed to load:', item.url);
        advance();
      };
      nextImg.src = item.url;
      renderInfo(item);
      counter.textContent = `${i + 1} / ${stills.length}`;
    }

    // Shuffle bag: every still once per cycle in random order, never the
    // just-shown one first.
    function buildShuffleQueue(excludeIndex) {
      const bag = stills.map((_, i) => i).filter((i) => i !== excludeIndex);
      for (let i = bag.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [bag[i], bag[j]] = [bag[j], bag[i]];
      }
      shuffleQueue = bag;
    }

    function advance() {
      if (historyPos < navHistory.length - 1) {
        index = navHistory[++historyPos];
      } else {
        if (stills.length <= 1) return;
        if (!shuffleQueue.length) buildShuffleQueue(index);
        index = shuffleQueue.shift();
        navHistory.push(index);
        historyPos = navHistory.length - 1;
      }
      show(index);
    }

    function retreat() {
      if (historyPos <= 0) return;
      index = navHistory[--historyPos];
      show(index);
    }

    function scheduleAutoAdvance() {
      clearTimeout(autoAdvanceTimer);
      if (isPaused) return;
      autoAdvanceTimer = setTimeout(() => { advance(); scheduleAutoAdvance(); }, autoAdvanceMs);
    }

    function setPaused(paused) {
      isPaused = paused;
      root.classList.toggle('stills-paused', paused);
      pauseImg.src = `${ICONS}/${paused ? 'media-play' : 'media-pause'}.svg`;
      if (paused) clearTimeout(autoAdvanceTimer);
      else scheduleAutoAdvance();
    }

    async function deleteCurrent() {
      const item = stills[index];
      if (!item || !window.confirm('Delete this still?')) return;
      if (item.relativePath) {
        const url = `${transcodeBase()}/delete-still/${item.relativePath.split('/').map(encodeURIComponent).join('/')}`;
        try {
          const res = await fetch(url, { method: 'DELETE' });
          if (!res.ok) console.warn('delete-still failed', res.status);
        } catch (e) {
          console.warn('delete-still error', e);
        }
      }
      const key = item.relativePath || item.url;
      for (let i = stills.length - 1; i >= 0; i--) {
        if ((stills[i].relativePath || stills[i].url) === key) stills.splice(i, 1);
      }
      UserSettings.setItem('capturedStills', JSON.stringify(stills));
      UserSettings.flushAll();
      if (!stills.length) {
        showEmpty();
        return;
      }
      // Indices shifted: restart history and the shuffle bag from here
      if (index >= stills.length) index = 0;
      navHistory = [index];
      historyPos = 0;
      buildShuffleQueue(index);
      show(index);
      scheduleAutoAdvance();
    }

    function toggleFullscreen() {
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      else root.requestFullscreen().catch(() => {});
    }

    function markActive() {
      root.classList.remove('is-idle');
      clearTimeout(idleTimer);
      idleTimer = setTimeout(() => root && root.classList.add('is-idle'), IDLE_MS);
    }

    const actions = {
      close,
      fullscreen: toggleFullscreen,
      prev: () => { retreat(); scheduleAutoAdvance(); },
      next: () => { advance(); scheduleAutoAdvance(); },
      pause: () => setPaused(!isPaused),
      delete: deleteCurrent,
    };

    function onClick(e) {
      const button = e.target.closest('[data-action]');
      if (button) {
        actions[button.dataset.action]();
      } else if (!e.target.closest('a') && e.target.closest('.stills-gallery') && stills.length) {
        actions.next();
      }
    }

    // Capture phase on window: runs before every page shortcut, which all
    // listen in the bubble phase, so keys stay inside the screensaver.
    function onKey(e) {
      e.stopImmediatePropagation();
      if (e.type !== 'keydown') return;
      markActive();
      const hasStills = stills.length > 0;
      const handlers = {
        Escape: close,
        x: close,
        X: close,
        ArrowLeft: hasStills && actions.prev,
        ArrowRight: hasStills && actions.next,
        ' ': hasStills && actions.pause,
        Delete: hasStills && deleteCurrent,
        Enter: hasStills && stills[index].pageUrl && (() => { window.location.href = stills[index].pageUrl; }),
      };
      const handler = handlers[e.key];
      if (handler) {
        e.preventDefault();
        handler();
      }
    }

    function onFullscreenChange() {
      fullscreenImg.src = `${ICONS}/${document.fullscreenElement ? 'fullscreen-exit-alt' : 'fullscreen-alt'}.svg`;
    }

    root.addEventListener('click', onClick);
    ['mousemove', 'mousedown', 'wheel', 'touchstart'].forEach((evt) => root.addEventListener(evt, markActive, { passive: true }));
    window.addEventListener('keydown', onKey, true);
    window.addEventListener('keyup', onKey, true);
    document.addEventListener('fullscreenchange', onFullscreenChange);

    cleanup = () => {
      clearTimeout(autoAdvanceTimer);
      clearTimeout(idleTimer);
      window.removeEventListener('keydown', onKey, true);
      window.removeEventListener('keyup', onKey, true);
      document.removeEventListener('fullscreenchange', onFullscreenChange);
      if (document.fullscreenElement === root) document.exitFullscreen().catch(() => {});
    };

    if (!stills.length) {
      showEmpty();
      return;
    }
    buildShuffleQueue(index);
    show(index);
    scheduleAutoAdvance();
  }

  function close() {
    if (!root) return;
    cleanup();
    root.remove();
    root = null;
    cleanup = null;
  }

  window.Screensaver = { open, close, isOpen: () => root !== null };
})();
