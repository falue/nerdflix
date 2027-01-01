// Screensaver: a looping fireplace or a slideshow of captured stills or the titles'
// artwork (setting `screensaverType`), laid over the current page, so closing it
// returns to exactly where you were (a playing video is paused). Opened by the idle timer and the
// `activate_screensaver` shortcut (keyboard.js) or the settings menu.
//
// Keys while open (they never reach the page underneath):
//   Stills, art: ← / →  previous / next     Space  pause / resume     Enter  open the title's page
//                Delete delete the still
//   Fireplace:   M  sound on / off
//   Any other key (Esc, a remote's Back, ...) closes it
(() => {
  const ICONS = '/static/images/allWebPlayer-icons';
  const IDLE_MS = 1500; // no mouse/key activity before the chrome fades

  let root = null;    // overlay element while open
  let cleanup = null; // tears down timers and listeners

  function transcodeBase() {
    return window.TRANSCODE_SERVER_URL || `http://${window.location.hostname}:6375`;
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

  async function open() {
    if (root) return;
    if (window.UserSettings && UserSettings.whenReady) await UserSettings.whenReady();
    const settings = getPlayerSettings();
    const type = settings.screensaverType;
    const slides = type === 'art' ? await loadArt() : type === 'stills' ? await loadStills() : [];
    const fire = slides.length ? null : await loadFire();
    if (root) return; // opened again while waiting
    document.querySelectorAll('video').forEach((video) => video.pause());

    root = document.createElement('div');
    root.className = 'stills-screensaver is-idle';
    root.innerHTML = `
      <div class="stills-top">
        <button type="button" class="stills-nav-btn" data-action="fullscreen" aria-label="Toggle fullscreen"><img src="${ICONS}/fullscreen-alt.svg" alt=""></button>
        <button type="button" class="stills-nav-btn" data-action="close" aria-label="Close"><img src="${ICONS}/xmark-small.svg" alt=""></button>
      </div>`;
    document.body.appendChild(root);

    const fullscreenImg = root.querySelector('[data-action="fullscreen"] img');
    // actions: data-action -> function; keys: () => {key: function}; optional: stop (teardown),
    // closeOnExit (leaving fullscreen closes: the browser keeps Esc for itself there)
    const content = slides.length ? showSlides(settings, slides, type === 'stills') : showFireplace(fire);
    const actions = { close, fullscreen: toggleFullscreen, ...content.actions };
    let idleTimer = null;
    let wasFullscreen = false;

    function toggleFullscreen() {
      wasFullscreen = false; // left with the button: stay open
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      else root.requestFullscreen().catch(() => {});
    }

    function markActive() {
      root.classList.remove('is-idle');
      clearTimeout(idleTimer);
      idleTimer = setTimeout(() => root && root.classList.add('is-idle'), IDLE_MS);
    }

    function onClick(e) {
      const button = e.target.closest('[data-action]');
      if (button) actions[button.dataset.action]();
    }

    // Capture phase on window: runs before every page shortcut, which all
    // listen in the bubble phase, so keys stay inside the screensaver.
    function onKey(e) {
      e.stopImmediatePropagation();
      if (e.type !== 'keydown') return;
      markActive();
      if (['Shift', 'Control', 'Alt', 'Meta'].includes(e.key)) return;
      e.preventDefault();
      (content.keys()[e.key] || close)();
    }

    function onFullscreenChange() {
      if (wasFullscreen && !document.fullscreenElement && content.closeOnExit) {
        close();
        return;
      }
      wasFullscreen = document.fullscreenElement === root;
      fullscreenImg.src = `${ICONS}/${document.fullscreenElement ? 'fullscreen-exit-alt' : 'fullscreen-alt'}.svg`;
    }

    root.addEventListener('click', onClick);
    ['mousemove', 'mousedown', 'wheel', 'touchstart'].forEach((evt) => root.addEventListener(evt, markActive, { passive: true }));
    window.addEventListener('keydown', onKey, true);
    window.addEventListener('keyup', onKey, true);
    document.addEventListener('fullscreenchange', onFullscreenChange);

    cleanup = () => {
      content.stop?.();
      clearTimeout(idleTimer);
      window.removeEventListener('keydown', onKey, true);
      window.removeEventListener('keyup', onKey, true);
      document.removeEventListener('fullscreenchange', onFullscreenChange);
      if (document.fullscreenElement === root) document.exitFullscreen().catch(() => {});
    };
  }

  // One half-hour loop in parts: those the server has, or only the beginning of the
  // first one (scripts/fireplace.py)
  async function loadFire() {
    return (await (await fetch('/api/fireplace')).json()).map((name) => `/static/video/${name}`);
  }

  // parts are played in a ring
  function showFireplace(parts) {
    root.querySelector('.stills-top').insertAdjacentHTML('afterbegin',
      `<button type="button" class="stills-nav-btn" data-action="sound" aria-label="Sound on / off"><img src="${ICONS}/speaker-xmark.svg" alt=""></button>`);
    // One plays on top while the other already loads the next part
    const videos = [0, 1].map(() => {
      const video = document.createElement('video');
      video.className = 'fireplace';
      video.preload = 'auto';
      video.muted = true; // browsers block autoplay with sound
      video.playsInline = true;
      video.addEventListener('timeupdate', () => {
        if (!nextChosen && video === videos[0] && video.duration - video.currentTime < 20) chooseNext();
      });
      video.addEventListener('ended', playNext);
      return video;
    });
    root.prepend(videos[1], videos[0]);
    let playing = parts[0];
    let nextChosen = false;
    videos[0].src = playing;
    play(videos[0]);

    function play(video) {
      video.play().catch((e) => console.warn('Fireplace failed to play:', e));
    }

    // Shortly before the end, as the server may have more parts by then
    async function chooseNext() {
      nextChosen = true;
      const [current, next] = videos;
      parts = await loadFire().catch(() => parts);
      const index = parts.indexOf(playing);
      playing = parts[(index + 1) % parts.length];
      // Not in the list anymore: it was the beginning, the first part goes on where that ends
      next.src = index < 0 ? `${playing}#t=${current.duration}` : playing;
    }

    function playNext() {
      videos.reverse();
      nextChosen = false;
      play(videos[0]);
      videos[0].style.zIndex = 0;
      videos[1].style.zIndex = -1;
    }

    // Only allowed right after a click or key, so not when the idle timer opened it
    root.requestFullscreen().catch(() => {});

    const sound = () => {
      const muted = !videos[0].muted;
      videos.forEach((video) => { video.muted = muted; });
      root.querySelector('[data-action="sound"] img').src = `${ICONS}/speaker-${muted ? 'xmark' : 'wave-2'}.svg`;
    };
    return { actions: { sound }, keys: () => ({ m: sound, M: sound }), closeOnExit: true };
  }

  async function loadStills() {
    const stills = JSON.parse(await UserSettings.refresh('capturedStills') || '[]');
    // Older stills were saved with the host of the device they were captured on
    const path = (url) => url?.replace(/^https?:\/\/[^/]+/, '');
    return stills.map((still) => ({ ...still, url: path(still.url), pageUrl: path(still.pageUrl) }));
  }

  async function loadArt() {
    try {
      return await (await fetch('/api/art')).json();
    } catch (e) {
      console.warn('Artwork failed to load:', e);
      return [];
    }
  }

  // slides: [{url, title, year, pageUrl, ...}]; areStills: they can be deleted
  function showSlides(settings, slides, areStills) {
    root.insertAdjacentHTML('beforeend', `
      <div class="stills-gallery"><img alt=""><img alt=""></div>
      <div class="stills-overlay">
        <div>
          <button type="button" class="stills-nav-btn" data-action="prev" aria-label="Previous image"><img src="${ICONS}/caret-left.svg" alt=""></button>
          <button type="button" class="stills-nav-btn" data-action="pause" aria-label="Pause"><img src="${ICONS}/media-pause.svg" alt=""></button>
          <button type="button" class="stills-nav-btn" data-action="next" aria-label="Next image"><img src="${ICONS}/caret-right.svg" alt=""></button>
          <div class="stills-info"></div>
        </div>
        <div class="stills-counter"></div>
      </div>`);

    const gallery = root.querySelector('.stills-gallery');
    const imgs = Array.from(gallery.querySelectorAll('img'));
    const info = root.querySelector('.stills-info');
    const counter = root.querySelector('.stills-counter');
    const pauseImg = root.querySelector('[data-action="pause"] img');

    const autoAdvanceMs = Math.max(500, settings.stillsAutoAdvanceDelay || 4500);
    // Zoom lasts exactly one slide, so the image reaches its end scale as it is swapped out
    root.style.setProperty('--kb-duration', `${autoAdvanceMs}ms`);
    if (settings.kenBurns) imgs.forEach((el) => el.classList.add('ken-burns'));

    let index = Math.floor(Math.random() * slides.length);
    let active = 0;       // which of the two <img> is visible
    let showCount = 0;    // alternates the Ken Burns direction
    let navHistory = [index];
    let historyPos = 0;
    let shuffleQueue = [];
    let isPaused = false;
    let autoAdvanceTimer = null;

    function renderInfo(item) {
      const link = (href, text) => {
        const a = document.createElement('a');
        a.href = href;
        a.textContent = text;
        return a;
      };
      const label = buildLabel(item);
      const seek = Number.isFinite(Number(item.seekTime)) ? formatTime(item.seekTime) : '';
      info.innerHTML = `<div class="title">${areStills ? ' <button type="button" class="stills-delete" data-action="delete" aria-label="Delete this still" title="Delete this still">✕</button>' : ''}</div>`;
      info.firstElementChild.prepend(item.pageUrl ? link(item.pageUrl, label) : label);
      if (!item.cinematographer && !seek) return;
      const meta = info.appendChild(document.createElement('div'));
      meta.className = 'meta';
      if (item.cinematographer) meta.append('DOP: ', link(`/index.html?q=${encodeURIComponent(item.cinematographer)}`, item.cinematographer));
      if (seek) meta.append(item.cinematographer ? ` @ ${seek}` : seek);
    }

    function show(i) {
      const item = slides[i];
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
        console.warn('Slide failed to load:', item.url);
        advance();
      };
      nextImg.src = item.url;
      renderInfo(item);
      counter.textContent = `${i + 1} / ${slides.length}`;
    }

    // Shuffle bag: every still once per cycle in random order, never the
    // just-shown one first.
    function buildShuffleQueue(excludeIndex) {
      const bag = slides.map((_, i) => i).filter((i) => i !== excludeIndex);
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
        if (slides.length <= 1) return;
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
      const item = slides[index];
      if (!window.confirm('Delete this still?')) return;
      if (item.relativePath) {
        const url = `${transcodeBase()}/delete-still/${item.relativePath.split('/').map(encodeURIComponent).join('/')}`;
        try {
          const res = await fetch(url, { method: 'DELETE' });
          if (!res.ok) console.warn('delete-still failed', res.status);
        } catch (e) {
          console.warn('delete-still error', e);
        }
      }
      slides = slides.filter((slide) => slide.relativePath !== item.relativePath);
      const saved = JSON.parse(await UserSettings.refresh('capturedStills') || '[]');
      UserSettings.setItem('capturedStills', JSON.stringify(saved.filter((still) => still.relativePath !== item.relativePath)));
      if (!slides.length) {
        close();
        return;
      }
      // Indices shifted: restart history and the shuffle bag from here
      if (index >= slides.length) index = 0;
      navHistory = [index];
      historyPos = 0;
      buildShuffleQueue(index);
      show(index);
      scheduleAutoAdvance();
    }

    const actions = {
      prev: () => { retreat(); scheduleAutoAdvance(); },
      next: () => { advance(); scheduleAutoAdvance(); },
      pause: () => setPaused(!isPaused),
      delete: deleteCurrent,
    };

    gallery.addEventListener('click', actions.next);

    buildShuffleQueue(index);
    show(index);
    scheduleAutoAdvance();

    return {
      actions,
      keys: () => ({
        ArrowLeft: actions.prev,
        ArrowRight: actions.next,
        ' ': actions.pause,
        ...(areStills && { Delete: deleteCurrent }),
        Enter: slides[index].pageUrl && (() => { window.location.href = slides[index].pageUrl; }),
      }),
      stop: () => clearTimeout(autoAdvanceTimer),
    };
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
