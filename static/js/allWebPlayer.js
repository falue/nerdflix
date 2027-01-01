(() => {
  const TRANSCODE_BASE = window.TRANSCODE_SERVER_URL || `http://${window.location.hostname}:6375`;
  const GET_SUBTITLES_VALUE = 'get-subtitles';
  // Each page gets its own HLS encoder run, so viewers don't restart each other's
  const VIEWER_ID = Math.random().toString(36).slice(2, 12);
  let hlsStarted = false;
  // Leaving the page stops this viewer's encoder runs right away
  window.addEventListener('pagehide', () => {
    if (hlsStarted) navigator.sendBeacon(`${TRANSCODE_BASE}/hls-stop?viewer=${VIEWER_ID}`);
  });
  const seekDebounceTimers = new WeakMap();
  const playerStates = new WeakMap();
  const subtitleCueOffsetState = new WeakMap();
  const HLS_QUALITY_STORAGE_KEY = 'nerdflix:hls-quality';
  const HLS_QUALITY_OPTIONS = [
    { value: 'auto',   label: 'Auto (recommended)' },
    { value: 'low',    label: 'Low (smaller, faster)' },
    { value: 'high',   label: 'High' },
    { value: 'source', label: 'Source (near-lossless)' },
  ];
  const HLS_QUALITY_VALUES = new Set(HLS_QUALITY_OPTIONS.map((o) => o.value));

  // Aspect ratio override storage (per-movie via tmdbId)
  const ASPECT_RATIO_STORAGE_KEY = 'aspect_ratio';
  const ASPECT_RATIO_OPTIONS = [
    { value: 'auto', label: 'Auto (default)' },
    { value: '16/9', label: '16:9 (Widescreen)' },
    { value: '4/3', label: '4:3 (Standard)' },
    { value: '21/9', label: '21:9 (Ultrawide)' },
    { value: '2.35/1', label: '2.35:1 (CinemaScope)' },
    { value: '2.39/1', label: '2.39:1 (Anamorphic)' },
    { value: '1/1', label: '1:1 (Square)' },
    { value: '3/2', label: '3:2 (Photo)' },
    { value: '9/16', label: '9:16 (Vertical)' },
  ];
  const ASPECT_RATIO_VALUES = new Set(ASPECT_RATIO_OPTIONS.map((o) => o.value));

  function getStoredAspectRatio(tmdbId) {
    if (!tmdbId) return 'auto';
    try {
      const stored = UserSettings.getItem(ASPECT_RATIO_STORAGE_KEY);
      if (!stored) return 'auto';
      const data = JSON.parse(stored);
      const value = data[tmdbId];
      return ASPECT_RATIO_VALUES.has(value) ? value : 'auto';
    } catch (_e) {
      return 'auto';
    }
  }

  function setStoredAspectRatio(tmdbId, value) {
    if (!tmdbId) return;
    try {
      let data = {};
      const stored = UserSettings.getItem(ASPECT_RATIO_STORAGE_KEY);
      if (stored) {
        data = JSON.parse(stored);
      }
      if (ASPECT_RATIO_VALUES.has(value) && value !== 'auto') {
        data[tmdbId] = value;
      } else {
        delete data[tmdbId];
      }
      UserSettings.setItem(ASPECT_RATIO_STORAGE_KEY, JSON.stringify(data));
    } catch (_e) {}
  }

  // The sizes are in allWebPlayer.css
  function applyAspectRatio(video, aspectRatio) {
    const override = aspectRatio !== 'auto';
    video.classList.toggle('has-aspect-ratio', override);
    video.style.setProperty('--aspect-ratio', override ? aspectRatio : '');
  }

  // Picture salvage by the media server, per movie or series: {tmdbId: level}
  const SALVAGE_STORAGE_KEY = 'picture_salvage';
  const SALVAGE_LEVELS = ['off', 'low', 'mid', 'high'];

  // Audio track chosen per media file: {decoded video path: stream index}
  const AUDIO_TRACK_STORAGE_KEY = 'audio_track';
  // Audio offset per media file: {decoded video path: milliseconds}
  const AUDIO_OFFSET_STORAGE_KEY = 'audio_offset';

  function getAudioTrackEntry(video) {
    return decodeURIComponent(video.dataset.videoPath || getVideoPath(video));
  }

  function getStoredHlsQuality() {
    try {
      const v = UserSettings.getItem(HLS_QUALITY_STORAGE_KEY);
      return HLS_QUALITY_VALUES.has(v) ? v : 'auto';
    } catch (_e) {
      return 'auto';
    }
  }
  function setStoredHlsQuality(value) {
    try {
      if (HLS_QUALITY_VALUES.has(value)) {
        UserSettings.setItem(HLS_QUALITY_STORAGE_KEY, value);
      }
    } catch (_e) {}
  }
  const HLS_JS_URL = '/static/vendor/hls.js/hls.min.js';
  let hlsLibraryPromise = null;
  const DEFAULT_CONTROLS_LAYOUT = [
    'play',
    'seekBack30',
    'seekBack5',
    'seekForward5',
    'seekForward30',
    'volume',
    'audioTrack',
    'subtitles',
    'time',
    'seekBar',
    'endTime',
    'fullscreen',
    'settings',
  ];

  const defaultOptions = {
    swapPosterOnSeek: true,
    parentClasses: '',
    parentStyle: '',
    disableFullscreen: false,
    showMediaTitle: false,
    startTime: null,
    audioStream: null,
    subtitleStream: null,
    subtitleFile: '',
    preferredAudioLanguages: [],
    controls: DEFAULT_CONTROLS_LAYOUT.slice(),
    controlsHideDelay: 1500,
    onTimeUpdate: null,
    onEnded: null,
    onSelectSubtitleTrack: null,
    onChooseAudio: null,
    // Adds a "Get new subtitles…" entry to the subtitle menu; called with the video
    onGetSubtitles: null,
    // Save-still feature (opt-in). When enabled, the global keyboard
    // shortcut `save_still` (default: "s") will capture a full-resolution
    // JPEG from the current playback position and POST it to the transcode
    // server's /save-still endpoint, which writes it to
    //   user/<saveStillFolder>/stills/<file>.jpg
    // `saveStillFolder` is REQUIRED when `enableSaveStill` is true.
    // `onSaveStill` is invoked with a metadata payload after a successful
    // save (see keyboard.js saveStillFromPlayer).
    enableSaveStill: false,
    saveStillFolder: '',
    onSaveStill: null,
  };

  function normalizeControlsLayout(value) {
    let items = value;
    if (typeof items === 'string') {
      items = items.split(',');
    }
    if (!Array.isArray(items)) {
      return [];
    }
    return items
      .map((entry) => (typeof entry === 'string' ? entry.trim() : ''))
      .filter(Boolean);
  }

  function parseBooleanOption(value, fallbackValue) {
    if (typeof value === 'boolean') {
      return value;
    }
    if (typeof value !== 'string' || value.trim() === '') {
      return fallbackValue;
    }

    const normalized = value.trim().toLowerCase();
    if (['true', '1', 'yes', 'on'].includes(normalized)) {
      return true;
    }
    if (['false', '0', 'no', 'off'].includes(normalized)) {
      return false;
    }
    return fallbackValue;
  }

  function resolveHandler(handlerValue) {
    if (typeof handlerValue === 'function') {
      return handlerValue;
    }
    if (typeof handlerValue !== 'string' || handlerValue.trim() === '') {
      return null;
    }

    const resolved = window[handlerValue.trim()];
    return typeof resolved === 'function' ? resolved : null;
  }

  function getDatasetOptions(video) {
    const datasetOptions = {
      swapPosterOnSeek: parseBooleanOption(video.dataset.awpSwapPosterOnSeek, defaultOptions.swapPosterOnSeek),
      parentClasses: video.dataset.awpParentClasses || '',
      parentStyle: video.dataset.awpParentStyle || '',
      disableFullscreen: parseBooleanOption(video.dataset.awpDisableFullscreen, defaultOptions.disableFullscreen),
      showMediaTitle: parseBooleanOption(video.dataset.awpShowMediaTitle, defaultOptions.showMediaTitle),
      audioStream: video.dataset.awpAudioStream,
      subtitleStream: video.dataset.awpSubtitleStream,
      subtitleFile: video.dataset.awpSubtitleFile || '',
      preferredAudioLanguages: video.dataset.awpPreferredAudioLanguages || '',
      onTimeUpdate: resolveHandler(video.dataset.awpOnTimeupdate),
      onEnded: resolveHandler(video.dataset.awpOnEnded),
      onSelectSubtitleTrack: resolveHandler(video.dataset.awpOnSelectSubtitleTrack),
      onChooseAudio: resolveHandler(video.dataset.awpOnChooseAudio),
      enableSaveStill: parseBooleanOption(video.dataset.awpEnableSaveStill, defaultOptions.enableSaveStill),
      saveStillFolder: video.dataset.awpSaveStillFolder || '',
      onSaveStill: resolveHandler(video.dataset.awpOnSaveStill),
    };
    if (typeof video.dataset.awpControls === 'string') {
      datasetOptions.controls = video.dataset.awpControls;
    }
    return datasetOptions;
  }

  function parseOptionalStreamIndex(value) {
    if (value === null || value === undefined || value === '') {
      return null;
    }

    const parsed = Number(value);
    if (!Number.isInteger(parsed) || parsed < 0) {
      return null;
    }

    return parsed;
  }

  function resolveConfiguredStartTime(mergedOptions) {
    if (mergedOptions.startTime !== null && mergedOptions.startTime !== undefined) {
      const explicit = Number(mergedOptions.startTime);
      if (Number.isFinite(explicit)) {
        return Math.max(0, explicit);
      }
    }
    const progressStartTime = Number(window.mediaProgressStartTime);
    if (Number.isFinite(progressStartTime) && progressStartTime > 0) {
      return Math.max(0, progressStartTime);
    }
    return null;
  }

  function normalizeOptions(video, options = {}) {
    const datasetOptions = getDatasetOptions(video);
    const mergedOptions = {
      ...defaultOptions,
      ...datasetOptions,
      ...options,
    };

    mergedOptions.swapPosterOnSeek = parseBooleanOption(mergedOptions.swapPosterOnSeek, defaultOptions.swapPosterOnSeek);
    mergedOptions.disableFullscreen = parseBooleanOption(mergedOptions.disableFullscreen, defaultOptions.disableFullscreen);
    mergedOptions.showMediaTitle = parseBooleanOption(mergedOptions.showMediaTitle, defaultOptions.showMediaTitle);
    mergedOptions.parentClasses = typeof mergedOptions.parentClasses === 'string' ? mergedOptions.parentClasses : '';
    mergedOptions.parentStyle = typeof mergedOptions.parentStyle === 'string' ? mergedOptions.parentStyle : '';
    mergedOptions.startTime = resolveConfiguredStartTime(mergedOptions);
    mergedOptions.audioStream = parseOptionalStreamIndex(mergedOptions.audioStream);
    mergedOptions.subtitleStream = parseOptionalStreamIndex(mergedOptions.subtitleStream);
    mergedOptions.subtitleFile = typeof mergedOptions.subtitleFile === 'string' ? mergedOptions.subtitleFile.trim() : '';
    // Array or comma separated string, in order of preference; empty entries are dropped
    const preferredAudioLanguages = mergedOptions.preferredAudioLanguages;
    mergedOptions.preferredAudioLanguages = (Array.isArray(preferredAudioLanguages) ? preferredAudioLanguages : String(preferredAudioLanguages || '').split(','))
      .map(getLanguageKey)
      .filter(Boolean);
    mergedOptions.controls = normalizeControlsLayout(mergedOptions.controls);
    const parsedHideDelay = Number(mergedOptions.controlsHideDelay);
    mergedOptions.controlsHideDelay = Number.isFinite(parsedHideDelay) && parsedHideDelay >= 0
      ? parsedHideDelay
      : defaultOptions.controlsHideDelay;
    mergedOptions.onTimeUpdate = resolveHandler(mergedOptions.onTimeUpdate);
    mergedOptions.onEnded = resolveHandler(mergedOptions.onEnded);
    mergedOptions.onSelectSubtitleTrack = resolveHandler(mergedOptions.onSelectSubtitleTrack);
    mergedOptions.onChooseAudio = resolveHandler(mergedOptions.onChooseAudio);
    mergedOptions.onGetSubtitles = resolveHandler(mergedOptions.onGetSubtitles);
    mergedOptions.enableSaveStill = parseBooleanOption(mergedOptions.enableSaveStill, defaultOptions.enableSaveStill);
    mergedOptions.saveStillFolder = typeof mergedOptions.saveStillFolder === 'string' ? mergedOptions.saveStillFolder.trim() : '';
    mergedOptions.onSaveStill = resolveHandler(mergedOptions.onSaveStill);
    if (mergedOptions.enableSaveStill && !mergedOptions.saveStillFolder) {
      console.error('AllWebPlayer: `enableSaveStill` is true but `saveStillFolder` is empty. Disabling save-still for this player.');
      mergedOptions.enableSaveStill = false;
    }

    return mergedOptions;
  }

  function normalizeLanguageTag(language) {
    if (typeof language !== 'string') {
      return '';
    }
    return language.trim().toLowerCase().split(/[-_]/)[0];
  }

  // ISO 639-2 codes (B and T) of common languages to ISO 639-1, as TMDB uses
  const ISO639_2_TO_1 = {
    eng: 'en', ita: 'it', ger: 'de', deu: 'de', fre: 'fr', fra: 'fr', spa: 'es', por: 'pt',
    rus: 'ru', jpn: 'ja', chi: 'zh', zho: 'zh', kor: 'ko', ara: 'ar', hin: 'hi', swe: 'sv',
    nor: 'no', nob: 'nb', nno: 'nn', dan: 'da', fin: 'fi', dut: 'nl', nld: 'nl', pol: 'pl',
    tur: 'tr', tha: 'th', cze: 'cs', ces: 'cs', slo: 'sk', slk: 'sk', hun: 'hu', rum: 'ro',
    ron: 'ro', bul: 'bg', hrv: 'hr', srp: 'sr', slv: 'sl', est: 'et', lav: 'lv', lit: 'lt',
    gre: 'el', ell: 'el', heb: 'he', ukr: 'uk', cat: 'ca', ice: 'is', isl: 'is', per: 'fa',
    fas: 'fa', vie: 'vi', ind: 'id', may: 'ms', msa: 'ms', tam: 'ta', tel: 'te', ben: 'bn',
  };

  // Comparable language code: "eng", "en-US" and "en" all give "en"
  function getLanguageKey(language) {
    const tag = normalizeLanguageTag(language);
    return ISO639_2_TO_1[tag] || tag;
  }

  function getSelectedStreamParams(state, { excludeSubtitles = false } = {}) {
    const params = new URLSearchParams();
    if (!state) {
      return params;
    }
    if (Number.isInteger(state.selectedAudioStream) && state.selectedAudioStream >= 0) {
      params.set('audio', String(state.selectedAudioStream));
    }
    if (state.audioOffset) {
      params.set('ao', String(state.audioOffset));
    }
    if (state.salvage) {
      params.set('salvage', state.salvage);
    }
    if (!excludeSubtitles) {
      if (Number.isInteger(state.selectedSubtitleStream) && state.selectedSubtitleStream >= 0) {
        params.set('sub', String(state.selectedSubtitleStream));
      }
      if (state.selectedSubtitleFile) {
        params.set('subfile', state.selectedSubtitleFile);
      }
    }
    return params;
  }

  function normalizeSubtitleFilePath(src) {
    if (typeof src !== 'string') {
      return '';
    }

    const trimmed = src.trim();
    if (!trimmed) {
      return '';
    }

    try {
      const resolvedUrl = new URL(trimmed, window.location.href);
      return decodeURIComponent(resolvedUrl.pathname);
    } catch (error) {
      return decodeURIComponent(trimmed);
    }
  }

  function collectSubtitleTrackSources(video) {
    const trackElements = Array.from(video.querySelectorAll('track[kind="subtitles"], track[kind="captions"]'));
    const tracks = trackElements.map((track, index) => ({
      index,
      src: normalizeSubtitleFilePath(track.getAttribute('src') || ''),
      lang: track.getAttribute('srclang') || 'und',
      label: track.getAttribute('label') || track.getAttribute('srclang') || `Track ${index + 1}`,
    })).filter((track) => Boolean(track.src));
    return tracks;
  }

  // Codecs beyond AAC, MP3 and H.264 this browser plays over HLS; the server passes them
  // through untouched. From MPEG-TS, hls.js takes no E-AC-3, the browser's own player no HEVC.
  // Emptied when the browser cannot play them after all.
  const passthrough = (() => {
    const mediaSource = window.ManagedMediaSource || window.MediaSource;  // with it hls.js plays
    const plays = (type) => Boolean(mediaSource
      ? mediaSource.isTypeSupported(type)
      : document.createElement('video').canPlayType(type));
    return {
      ac: [['ac3', 'ac-3'], ...(mediaSource ? [] : [['eac3', 'ec-3']])]
        .filter(([, codec]) => plays(`audio/mp4; codecs="${codec}"`))
        .map(([name]) => name)
        .join(','),
      vc: mediaSource && plays('video/mp4; codecs="hvc1.2.4.L153.B0"') ? 'hevc' : '',  // 10 bit, 4K
    };
  })();

  function setPassthroughParams(params) {
    Object.entries(passthrough).filter(([, codecs]) => codecs).forEach(([name, codecs]) => params.set(name, codecs));
  }

  function buildProbeUrl(videoPath, state) {
    const params = getSelectedStreamParams(state);
    setPassthroughParams(params);
    const query = params.toString();
    return `${TRANSCODE_BASE}/probe/${videoPath}${query ? `?${query}` : ''}`;
  }

  function buildPlaybackUrl(video) {
    const state = playerStates.get(video);
    const videoPath = video.dataset.videoPath || getVideoPath(video);
    const params = getSelectedStreamParams(state);
    const query = params.toString();
    return `${TRANSCODE_BASE}/${videoPath}${query ? `?${query}` : ''}`;
  }

  function buildHlsPlaybackUrl(video) {
    const state = playerStates.get(video);
    const videoPath = video.dataset.videoPath || getVideoPath(video);
    const params = getSelectedStreamParams(state, { excludeSubtitles: true });
    const quality = state && HLS_QUALITY_VALUES.has(state.hlsQuality) ? state.hlsQuality : 'auto';
    if (quality !== 'auto') {
      params.set('q', quality);
    }
    setPassthroughParams(params);
    params.set('viewer', VIEWER_ID);
    hlsStarted = true;
    const query = params.toString();
    return `${TRANSCODE_BASE}/hls/${videoPath}${query ? `?${query}` : ''}`;
  }

  function buildSubtitleVttUrl(video, streamIndex) {
    const videoPath = video.dataset.videoPath || getVideoPath(video);
    return `${TRANSCODE_BASE}/subtitles/${videoPath}?stream=${streamIndex}`;
  }


  function shouldUseSegmentedPlayback(video) {
    const mode = String(video.dataset.playbackMode || '').trim().toLowerCase();
    return mode === 'transcode_audio' || mode === 'transcode_full';
  }

  async function ensureHlsLibrary() {
    if (window.Hls) {
      return window.Hls;
    }
    if (hlsLibraryPromise) {
      return hlsLibraryPromise;
    }
    hlsLibraryPromise = new Promise((resolve, reject) => {
      const existingScript = document.querySelector(`script[data-allwebplayer-hls="1"]`);
      if (existingScript) {
        existingScript.addEventListener('load', () => resolve(window.Hls || null), { once: true });
        existingScript.addEventListener('error', () => reject(new Error('Failed to load HLS playback library')), { once: true });
        return;
      }
      const script = document.createElement('script');
      script.src = HLS_JS_URL;
      script.async = true;
      script.dataset.allwebplayerHls = '1';
      script.addEventListener('load', () => {
        if (window.Hls) {
          resolve(window.Hls);
          return;
        }
        reject(new Error('HLS playback library loaded but window.Hls is unavailable'));
      }, { once: true });
      script.addEventListener('error', () => reject(new Error('Failed to load HLS playback library')), { once: true });
      document.head.appendChild(script);
    }).catch((error) => {
      hlsLibraryPromise = null;
      throw error;
    });
    return hlsLibraryPromise;
  }

  function destroyHlsInstance(state) {
    if (!state?.hlsInstance) {
      return;
    }
    try {
      state.hlsInstance.destroy();
    } catch (error) {
    }
    state.hlsInstance = null;
  }

  function attachHlsNativeSubtitle(video) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    if (!shouldUseSegmentedPlayback(video)) {
      if (state.hlsNativeSubtitleTrack) {
        try { state.hlsNativeSubtitleTrack.track.mode = 'disabled'; } catch (e) {}
        try { state.hlsNativeSubtitleTrack.remove(); } catch (e) {}
        state.hlsNativeSubtitleTrack = null;
        state.hlsNativeSubtitleUrl = null;
        if (state.hlsNativeSubtitleBlobUrl) {
          URL.revokeObjectURL(state.hlsNativeSubtitleBlobUrl);
          state.hlsNativeSubtitleBlobUrl = null;
        }
      }
      return;
    }

    // Remove any <track> elements not managed by us (e.g. from the HTML template)
    // so the browser cannot auto-enable them alongside our managed track.
    Array.from(video.querySelectorAll('track')).forEach((el) => {
      if (el !== state.hlsNativeSubtitleTrack) {
        try { el.track.mode = 'disabled'; } catch (e) {}
        try { el.remove(); } catch (e) {}
      }
    });

    const streamIndex = state.selectedSubtitleStream;
    let vttUrl = null;
    if (Number.isInteger(streamIndex) && streamIndex >= 0) {
      vttUrl = buildSubtitleVttUrl(video, streamIndex);
    } else if (state.selectedSubtitleFile) {
      try {
        vttUrl = new URL(state.selectedSubtitleFile, window.location.href).href;
      } catch (e) {}
    }

    if (state.hlsNativeSubtitleUrl === vttUrl) {
      applySubtitleOffset(video);
      return;
    }

    if (state.hlsNativeSubtitleTrack) {
      try { state.hlsNativeSubtitleTrack.track.mode = 'disabled'; } catch (e) {}
      try { state.hlsNativeSubtitleTrack.remove(); } catch (e) {}
      state.hlsNativeSubtitleTrack = null;
      if (state.hlsNativeSubtitleBlobUrl) {
        URL.revokeObjectURL(state.hlsNativeSubtitleBlobUrl);
        state.hlsNativeSubtitleBlobUrl = null;
      }
    }
    state.hlsNativeSubtitleUrl = vttUrl;

    if (!vttUrl) {
      return;
    }

    const trackEl = document.createElement('track');
    trackEl.kind = 'subtitles';
    trackEl.label = 'Subtitles';
    video.appendChild(trackEl);
    state.hlsNativeSubtitleTrack = trackEl;

    // Fetch the VTT via JS (CORS fetch works) then hand the track a blob: URL
    // to avoid browsers blocking cross-origin <track src> loading.
    fetch(vttUrl)
      .then((r) => r.ok ? r.text() : Promise.reject(r.status))
      .then((text) => {
        if (state.hlsNativeSubtitleTrack !== trackEl) {
          return;
        }
        const blob = new Blob([text], { type: 'text/vtt; charset=utf-8' });
        if (state.hlsNativeSubtitleBlobUrl) {
          URL.revokeObjectURL(state.hlsNativeSubtitleBlobUrl);
        }
        state.hlsNativeSubtitleBlobUrl = URL.createObjectURL(blob);
        trackEl.src = state.hlsNativeSubtitleBlobUrl;
        trackEl.track.mode = 'showing';
        trackEl.addEventListener('load', () => {
          applySubtitleOffset(video);
        }, { once: true });
      })
      .catch(() => {});
  }


  function markPlaybackReady(video) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }
    state.isAttachingPlayback = false;
    state.lastAttachErrorAt = 0;
  }

  function setLoading(video, isLoading) {
    const state = playerStates.get(video);
    if (!state) return;
    state.container.classList.toggle('loading', isLoading);
  }

  async function attachPlaybackSource(video, sourceUrl, preservePlayState = false, startTime = null) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    const attachKey = `${sourceUrl}|${preservePlayState ? 'play' : 'pause'}`;
    if (state.attachInFlightPromise && state.attachRequestKey === attachKey) {
      return state.attachInFlightPromise;
    }
    // Same source already attached: just move the playhead.
    if (!state.isAttachingPlayback && state.currentPlaybackUrl === sourceUrl) {
      if (Number.isFinite(startTime) && Math.abs((video.currentTime || 0) - startTime) > 0.35) {
        video.currentTime = startTime;
      }
      if (preservePlayState && video.paused) {
        video.play().catch(() => {});
      }
      return;
    }

    state.damagedAt = null;
    state.lastBufferedStart = null;
    state.container.classList.add('loading');
    state.isAttachingPlayback = true;
    state.attachRequestKey = attachKey;
    state.attachGeneration = (state.attachGeneration || 0) + 1;
    const attachGeneration = state.attachGeneration;
    // Where to start: the requested time, else the top (keep position when preserving play state)
    const target = Number.isFinite(startTime) ? Math.max(0, startTime) : (preservePlayState ? null : 0);

    const finishAttach = async () => {
      state.attachInFlightPromise = null;
      if (state.attachGeneration === attachGeneration) {
        markPlaybackReady(video);
      }
    };

    state.attachInFlightPromise = (async () => {
      clearError(video);

      // HLS through hls.js wherever Media Source works: its error recovery
      // (segment retries, reload after a server restart) is what this player
      // relies on. The browser's own HLS player only where hls.js cannot run
      // (iPhone/iPad Safari); recent Chrome claims native HLS too.
      const segmented = shouldUseSegmentedPlayback(video);
      const Hls = segmented ? await ensureHlsLibrary().catch(() => null) : null;
      const useHlsJs = Boolean(Hls && Hls.isSupported());

      // Direct play and native HLS: the element loads the URL itself.
      if (!segmented || (!useHlsJs && video.canPlayType('application/vnd.apple.mpegurl'))) {
        destroyHlsInstance(state);
        state.currentPlaybackUrl = sourceUrl;
        if ((video.currentSrc || video.src || video.getAttribute('src') || '') !== sourceUrl) {
          video.src = sourceUrl;
          video.load();
        }
        video.addEventListener('loadedmetadata', () => {
          if (state.attachGeneration !== attachGeneration) {
            return;
          }
          if (Number.isFinite(target)) {
            video.currentTime = target;
          }
          if (preservePlayState) {
            video.play().catch(() => {});
          }
          applySubtitleOffset(video);
        }, { once: true });
        return;
      }

      if (!useHlsJs) {
        throw new Error('This browser does not support segmented HLS playback for transcoded media');
      }

      destroyHlsInstance(state);
      const hls = new Hls({
        enableWorker: true,
        lowLatencyMode: false,
        autoStartLoad: false,
        backBufferLength: 90,
        maxBufferLength: 60,
        maxMaxBufferLength: 120,
        manifestLoadingMaxRetry: 4,
        levelLoadingMaxRetry: 4,
        fragLoadingMaxRetry: 8,
        fragLoadingRetryDelay: 300,
        maxFragLookUpTolerance: 0,  // else a seek to just before the end of a segment only loads the next one
      });
      state.hlsInstance = hls;
      state.currentPlaybackUrl = sourceUrl;

      // Forward HLS.js diagnostics to the debug overlay (only when it is active).
      if (window.__nerdflixDebugConsole) {
        hls.on(Hls.Events.ERROR, (_e, data) => {
          const fn = data?.fatal ? console.error : console.warn;
          fn('HLS', {
            fatal: !!data?.fatal,
            type: data?.type,
            details: data?.details,
            reason: data?.reason,
            url: data?.url || data?.frag?.url,
            response: data?.response && { code: data.response.code, text: data.response.text },
          });
        });
        hls.on(Hls.Events.MANIFEST_PARSED, (_e, data) => {
          console.info('HLS manifest parsed', { levels: (data?.levels || []).map((l) => ({ bitrate: l.bitrate, codecs: l.codecs, w: l.width, h: l.height })) });
        });
        hls.on(Hls.Events.LEVEL_LOADED, (_e, data) => {
          console.info('HLS level loaded', { live: data?.details?.live, totalduration: data?.details?.totalduration, fragments: data?.details?.fragments?.length });
        });
        hls.on(Hls.Events.FRAG_LOADED, (_e, data) => {
          console.info('HLS frag loaded', { sn: data?.frag?.sn, url: data?.frag?.url });
        });
        hls.on(Hls.Events.BUFFER_CODECS, (_e, data) => {
          console.info('HLS buffer codecs', data);
        });
        hls.on(Hls.Events.MEDIA_ATTACHED, () => console.info('HLS media attached'));
      }

      // As in the playlist: hls.js moves its own fragment times once they are loaded
      hls.on(Hls.Events.LEVEL_LOADED, (_event, data) => {
        state.segmentStarts = data.details.fragments.map((fragment) => fragment.start);
      });

      hls.on(Hls.Events.FRAG_BUFFERED, (_event, data) => {
        state.lastBufferedStart = state.segmentStarts[data.frag.sn];
        skipTinyGap(video);
        checkForHole(video);
      });

      let hlsMediaErrorCount = 0;
      hls.on(Hls.Events.ERROR, async (_event, data) => {
        if (state.attachGeneration !== attachGeneration) {
          return;
        }
        if (data?.response?.code === 410) {
          leaveForGoneSource(video);
          return;
        }
        // The server can't decode this segment: play up to it, then ask
        if (data?.response?.code === 422) {
          hls.stopLoad();
          state.damagedAt = state.segmentStarts[data.frag.sn];
          // Already out of picture? (the part before it may still be on its way into the buffer)
          setTimeout(() => {
            if (state.attachGeneration === attachGeneration && state.damagedAt !== null && video.readyState < 3) {
              handleDamage(video);
            }
          }, 500);
          return;
        }
        // video.error: the video's own error handler takes over
        if (!data?.fatal || video.error) {
          return;
        }
        if (data.type === Hls.ErrorTypes.NETWORK_ERROR) {
          if (data.response?.code === 404) {
            // Stream is gone (server restart or long idle): a fresh playlist recreates it.
            state.currentPlaybackUrl = '';
            attachPlaybackSource(video, sourceUrl, !video.paused, video.currentTime).catch(() => {});
            return;
          }
          try {
            hls.startLoad();
            return;
          } catch (error) {
          }
        }
        if (data.type === Hls.ErrorTypes.MEDIA_ERROR) {
          if (convertUnplayable(video, !video.paused)) {
            return;
          }
          hlsMediaErrorCount += 1;
          if (hlsMediaErrorCount === 1) {
            try {
              hls.recoverMediaError();
              return;
            } catch (error) {
            }
          } else if (hlsMediaErrorCount === 2) {
            try {
              hls.swapAudioCodec();
              hls.recoverMediaError();
              return;
            } catch (error) {
            }
          }
        }
        state.lastAttachErrorAt = Date.now();
        await showServerOrMediaError(video, 'Segmented playback failed. Try seeking to a different position.', new Error(data.details || 'HLS playback failed'));
      });

      hls.attachMedia(video);
      hls.on(Hls.Events.MEDIA_ATTACHED, () => {
        if (state.attachGeneration !== attachGeneration) {
          return;
        }
        hls.loadSource(sourceUrl);
      });
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        if (state.attachGeneration !== attachGeneration) {
          return;
        }
        const startAt = Number.isFinite(target) ? target : (video.currentTime || 0);
        hls.startLoad(startAt);
        video.currentTime = startAt;
        if (preservePlayState) {
          video.play().catch(() => {});
        }
        applySubtitleOffset(video);
      });
    })();

    try {
      await state.attachInFlightPromise;
    } finally {
      await finishAttach();
    }
  }

  function formatBitrate(bitrate) {
    const numericBitrate = Number(bitrate);
    if (!Number.isFinite(numericBitrate) || numericBitrate <= 0) {
      return 'unknown';
    }
    if (numericBitrate >= 1000000) {
      return `${(numericBitrate / 1000000).toFixed(2)} Mbps`;
    }
    if (numericBitrate >= 1000) {
      return `${Math.round(numericBitrate / 1000)} kbps`;
    }
    return `${Math.round(numericBitrate)} bps`;
  }

  function formatNumber(value, fractionDigits = 2) {
    const numericValue = Number(value);
    if (!Number.isFinite(numericValue)) {
      return 'unknown';
    }
    return numericValue.toFixed(fractionDigits);
  }

  function formatFileSize(bytes) {
    const numericBytes = Number(bytes);
    if (!Number.isFinite(numericBytes) || numericBytes <= 0) {
      return 'unknown';
    }
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let value = numericBytes;
    let unitIndex = 0;
    while (value >= 1024 && unitIndex < units.length - 1) {
      value /= 1024;
      unitIndex += 1;
    }
    return `${value.toFixed(value >= 10 || unitIndex === 0 ? 0 : 1)} ${units[unitIndex]}`;
  }

  function escapeHtml(value) {
    return String(value ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function getModeToneClass(mode) {
    const normalized = String(mode || '').trim().toLowerCase();
    if (!normalized) {
      return '';
    }
    if (normalized === 'direct') {
      return 'toneGood';
    }
    if (normalized === 'transcode_audio') {
      return 'toneWarn';
    }
    if (normalized === 'transcode_full') {
      return 'toneBad';
    }
    return 'toneWarn';
  }

  function getCompressionToneClass(compressionPercent) {
    const numeric = Number(compressionPercent);
    if (!Number.isFinite(numeric)) {
      return '';
    }
    if (numeric < 0) {
      return 'toneWarn2';
    }
    if (numeric >= 70) {
      return 'toneGood';
    }
    if (numeric >= 40) {
      return 'toneWarn';
    }
    if (numeric <= 80) {
      return 'toneWarn2';
    }
    return 'toneBad';
  }

  function renderDebugSection(title, rows) {
    const items = rows
      .map(({ label, value, valueClass = '' }) => {
        const extraValueClass = valueClass ? ` ${String(valueClass)}` : '';
        return `<div class="debugRow"><span class="debugLabel">${escapeHtml(label)}</span><span class="debugValue${extraValueClass}">${escapeHtml(value)}</span></div>`;
      })
      .join('');
    return `<section class="debugSection"><h4>${escapeHtml(title)}</h4>${items}</section>`;
  }

  function renderComparisonCard(title, leftValue, rightValue) {
    return `<section class="comparisonCard"><h4>${escapeHtml(title)}</h4><div class="comparisonValues"><div class="comparisonValue"><span class="comparisonSide">Original</span><strong>${escapeHtml(leftValue)}</strong></div><div class="comparisonValue"><span class="comparisonSide">Delivered</span><strong>${escapeHtml(rightValue)}</strong></div></div></section>`;
  }

  function renderDebugInfo(video) {
    const state = playerStates.get(video);
    if (!state || !state.debugContent) {
      return;
    }

    const debug = state.debugInfo;
    if (!debug) {
      state.debugContent.innerHTML = '<div class="debugEmpty">Debug info unavailable.</div>';
      return;
    }

    const source = debug.source || {};
    const delivery = debug.delivery || {};
    const comparison = debug.comparison || {};
    const currentDisplayTime = getDisplayCurrentTime(video);

    const numericCompressionPercent = Number(comparison.compression_percent);
    const hasCompressionPercent = Number.isFinite(numericCompressionPercent);
    const compressionLabel = hasCompressionPercent
      ? (numericCompressionPercent < 0 ? 'Bitrate increase' : 'Compression')
      : 'Compression';
    const compressionPercentLabel = hasCompressionPercent
      ? `${formatNumber(Math.abs(numericCompressionPercent), 2)}%`
      : 'unknown';
    const compressionDetailsLabel = hasCompressionPercent
      ? `${numericCompressionPercent < 0 ? 'Expansion' : 'Compression'} ${formatNumber(Math.abs(numericCompressionPercent), 2)}%`
      : 'unknown';

    if (!state.isDebugExpanded) {
      const deliveredVideoBitrateLabel = comparison.delivered_video_bitrate_label || formatBitrate(delivery.video_bitrate);

      const modeToneClass = getModeToneClass(video.dataset.playbackMode || delivery.mode);
      const compressionToneClass = getCompressionToneClass(comparison.compression_percent);

      const compactSection = renderDebugSection('Now playing', [
        { label: 'Mode', value: delivery.label || delivery.mode || 'unknown', valueClass: modeToneClass },
        { label: compressionLabel, value: compressionPercentLabel, valueClass: compressionToneClass },
        { label: 'Maxrate', value: formatBitrate(delivery.video_maxrate) },
        { label: 'Video bitrate', value: comparison.source_video_bitrate_label || formatBitrate(source.video_bitrate) },
        { label: 'Target v.bitrate', value: deliveredVideoBitrateLabel },
        { label: 'Container', value: source.container || 'unknown' },
        { label: 'Resolution', value: source.width && source.height ? `${source.width}×${source.height}` : 'unknown' },
        { label: 'Audio bitrate', value: formatBitrate(source.audio_bitrate) },
        { label: 'Delivered a.bitrate', value: formatBitrate(delivery.audio_bitrate) },
      ]);

      state.debugContent.innerHTML = compactSection;
      return;
    }

    const comparisonGrid = `<section class="debugSection"><h4>Comparison</h4><div class="comparisonGrid">${[
      renderComparisonCard('Container', source.container || 'unknown', delivery.output_container || 'unknown'),
      renderComparisonCard('Video codec', source.video_codec || 'unknown', delivery.video_codec || 'unknown'),
      renderComparisonCard('Audio codec', source.audio_codec || 'unknown', delivery.audio_codec || 'unknown'),
      renderComparisonCard('Video bitrate', comparison.source_video_bitrate_label || formatBitrate(source.video_bitrate), comparison.delivered_video_bitrate_label || formatBitrate(delivery.video_bitrate)),
      renderComparisonCard('Audio bitrate', formatBitrate(source.audio_bitrate), formatBitrate(delivery.audio_bitrate)),
      renderComparisonCard('Subtitle handling', 'Native/original timing', delivery.subtitle_burned ? `Burned (${delivery.subtitle_source || 'unknown'})` : 'Not burned'),
    ].join('')}</div></section>`;

    const sourceSection = renderDebugSection('Original file', [
      { label: 'Container', value: source.container || 'unknown' },
      { label: 'Video', value: source.video_codec || 'unknown' },
      { label: 'Audio', value: source.audio_codec || 'unknown' },
      { label: 'Resolution', value: source.width && source.height ? `${source.width}×${source.height}` : 'unknown' },
      { label: 'FPS', value: Number.isFinite(Number(source.fps)) ? formatNumber(source.fps, 3) : 'unknown' },
      { label: 'Video bitrate', value: comparison.source_video_bitrate_label || formatBitrate(source.video_bitrate) },
      { label: 'Overall bitrate', value: formatBitrate(source.overall_bitrate) },
      { label: 'File size', value: formatFileSize(source.size_bytes) },
    ]);

    const deliverySection = renderDebugSection('Delivered stream', [
      { label: 'Mode', value: delivery.label || delivery.mode || 'unknown', valueClass: getModeToneClass(video.dataset.playbackMode || delivery.mode) },
      { label: 'Reason', value: delivery.reason || 'unknown' },
      { label: 'Output container', value: delivery.output_container || 'unknown' },
      { label: 'Video codec', value: delivery.video_codec || 'unknown' },
      { label: 'Audio codec', value: delivery.audio_codec || 'unknown' },
      { label: 'Target video bitrate', value: comparison.delivered_video_bitrate_label || formatBitrate(delivery.video_bitrate) },
      { label: 'Target maxrate', value: formatBitrate(delivery.video_maxrate) },
      { label: 'Audio bitrate', value: formatBitrate(delivery.audio_bitrate) },
      { label: 'Pixel format', value: delivery.pixel_format || 'unknown' },
      { label: 'Subtitles', value: delivery.subtitle_burned ? `Burned (${delivery.subtitle_source || 'unknown'})` : 'Not burned' },
    ]);

    const comparisonSection = renderDebugSection('Runtime', [
      { label: 'Compression ratio', value: comparison.compression_ratio_label || 'unknown' },
      { label: 'Bitrate delta', value: compressionDetailsLabel, valueClass: getCompressionToneClass(comparison.compression_percent) },
      { label: 'Playback mode', value: video.dataset.playbackMode || 'unknown', valueClass: getModeToneClass(video.dataset.playbackMode) },
      { label: 'Displayed time', value: formatDuration(currentDisplayTime) },
      { label: 'Selected audio stream', value: Number.isInteger(state.selectedAudioStream) ? String(state.selectedAudioStream) : 'default' },
      { label: 'Selected subtitle stream', value: Number.isInteger(state.selectedSubtitleStream) ? String(state.selectedSubtitleStream) : 'none' },
      { label: 'Selected subtitle file', value: state.selectedSubtitleFile || 'none' },
      { label: 'Last updated', value: state.debugLastUpdatedAt ? new Date(state.debugLastUpdatedAt).toLocaleTimeString() : 'unknown' },
    ]);

    state.debugContent.innerHTML = `${comparisonGrid}<div class="debugColumns"><div class="debugColumn">${sourceSection}</div><div class="debugColumn">${deliverySection}${comparisonSection}</div></div>`;
  }

  async function updateDebugInfo(video, options = {}) {
    const state = playerStates.get(video);
    if (!state) {
      return null;
    }

    const { silent = false } = options;
    const videoPath = video.dataset.videoPath || getVideoPath(video);

    try {
      const playbackInfo = await getPlaybackInfo(videoPath, video);
      state.debugInfo = playbackInfo.debug || null;
      state.debugLastUpdatedAt = Date.now();
      renderDebugInfo(video);
      return playbackInfo;
    } catch (error) {
      if (!silent) {
        console.error('Error updating debug info:', error);
      }
      if (state.debugContent && !silent) {
        state.debugContent.innerHTML = `<div class="debugEmpty">${escapeHtml(error?.message || 'Failed to load debug info')}</div>`;
      }
      return null;
    }
  }

  function stopDebugPolling(video) {
    const state = playerStates.get(video);
    if (!state || !state.debugRefreshTimer) {
      return;
    }
    window.clearInterval(state.debugRefreshTimer);
    state.debugRefreshTimer = null;
  }

  function startDebugPolling(video) {
    const state = playerStates.get(video);
    if (!state || state.debugRefreshTimer) {
      return;
    }
    state.debugRefreshTimer = window.setInterval(() => {
      updateDebugInfo(video, { silent: true });
    }, 500);
  }

  function setDebugPanelOpen(video, isOpen) {
    const state = playerStates.get(video);
    if (!state || !state.debugPanel || !state.debugToggleButton) {
      return;
    }

    state.isDebugPanelOpen = Boolean(isOpen);
    state.debugPanel.hidden = !state.isDebugPanelOpen;
    state.debugToggleButton.setAttribute('aria-expanded', state.isDebugPanelOpen ? 'true' : 'false');

    if (state.isDebugPanelOpen) {
      state.isDebugExpanded = false;
      state.debugPanel.classList.remove('isExpanded');
      if (state.debugExpandButton) {
        state.debugExpandButton.setAttribute('aria-expanded', 'false');
        state.debugExpandButton.textContent = '⤢';
      }
    }

    if (state.isDebugPanelOpen && state.isSettingsPanelOpen) {
      state.isSettingsPanelOpen = false;
      state.settingsPanel.hidden = true;
      state.settingsButton.setAttribute('aria-expanded', 'false');
    }

    if (state.isDebugPanelOpen) {
      renderDebugInfo(video);
      updateDebugInfo(video, { silent: true });
      startDebugPolling(video);
    } else {
      stopDebugPolling(video);
    }
  }

  function setSettingsPanelOpen(video, isOpen) {
    const state = playerStates.get(video);
    if (!state || !state.settingsPanel || !state.settingsButton) {
      return;
    }

    state.isSettingsPanelOpen = Boolean(isOpen);
    state.settingsPanel.hidden = !state.isSettingsPanelOpen;
    state.settingsButton.setAttribute('aria-expanded', state.isSettingsPanelOpen ? 'true' : 'false');

    if (!state.isSettingsPanelOpen) {
      setDebugPanelOpen(video, false);
    }
  }

  // Track chosen for this file > first preferred language present > default track > first track
  function chooseAudioStream(video, audioStreams) {
    const stored = UserSettings.getParsed(AUDIO_TRACK_STORAGE_KEY)?.[getAudioTrackEntry(video)];
    if (Number.isInteger(stored) && stored < audioStreams.length) {
      return stored;
    }
    for (const language of playerStates.get(video).options.preferredAudioLanguages) {
      const index = audioStreams.findIndex((stream) => getLanguageKey(stream?.tags?.language) === language);
      if (index >= 0) {
        return index;
      }
    }
    return Math.max(audioStreams.findIndex((stream) => stream?.disposition?.default), 0);
  }

  function chooseSubtitleFile(subtitleTracks, subtitleFile) {
    if (!subtitleFile) {
      return '';
    }

    const exactMatch = subtitleTracks.find((track) => track.src === subtitleFile);
    if (exactMatch) {
      return exactMatch.src;
    }

    return subtitleFile;
  }

  function getAudioStreamLabel(stream, index) {
    const language = normalizeLanguageTag(stream?.tags?.language) || 'und';
    const codec = (stream?.codec_name || 'audio').toUpperCase();
    const title = stream?.tags?.title || stream?.tags?.handler_name || '';
    const defaultSuffix = stream?.disposition?.default ? ' default' : '';
    const titlePrefix = title ? `${title} ` : '';
    return `${index + 1}: ${titlePrefix}${language.toUpperCase()} ${codec}${defaultSuffix}`.trim();
  }

  function getSubtitleStreamLabel(stream) {
    const language = normalizeLanguageTag(stream?.tags?.language) || 'und';
    const codec = (stream?.codec_name || 'subtitle').toUpperCase();
    const title = stream?.tags?.title || '';
    const titlePrefix = title ? `${title} ` : '';
    const unsupportedSuffix = stream?.burn_supported === false ? ' unsupported' : '';
    return `${titlePrefix}${language.toUpperCase()} ${codec}${unsupportedSuffix}`.trim();
  }

  function getSubtitleFileLabel(track, index) {
    const language = normalizeLanguageTag(track?.lang) || '';
    const label = track?.label || `Track ${index + 1}`;
    const showCode = language && language !== 'und' && language !== 'undefined';
    return `${label}${showCode ? ' ' + language.toUpperCase() : ''}`.trim();
  }

  function canUseNativeExternalSubtitles(video) {
    const state = playerStates.get(video);
    return Boolean(state) && video.dataset.playbackMode === 'direct';
  }

  function syncAudioSelect(video) {
    const state = playerStates.get(video);
    if (!state || !state.audioSelect) {
      return;
    }

    const previousValue = state.audioSelect.value;
    state.audioSelect.innerHTML = '';

    const audioStreams = state.availableAudioStreams || [];
    audioStreams.forEach((stream, index) => {
      const option = document.createElement('option');
      option.value = String(index);
      option.textContent = getAudioStreamLabel(stream, index);
      state.audioSelect.appendChild(option);
    });

    if (audioStreams.length === 0) {
      const option = document.createElement('option');
      option.value = '0';
      option.textContent = 'Audio';
      state.audioSelect.appendChild(option);
      state.audioSelect.disabled = true;
      if (state.audioButton) {
        state.audioButton.disabled = true;
      }
      return;
    }

    state.audioSelect.disabled = audioStreams.length <= 1;
    if (state.audioButton) {
      state.audioButton.disabled = state.audioSelect.disabled;
    }
    const nextValue = Number.isInteger(state.selectedAudioStream) ? String(state.selectedAudioStream) : previousValue;
    state.audioSelect.value = audioStreams.some((_, index) => String(index) === nextValue) ? nextValue : '0';
  }

  function syncQualitySelect(video) {
    const state = playerStates.get(video);
    if (!state || !state.qualitySelect) {
      return;
    }
    const mode = String(video.dataset.playbackMode || '').trim().toLowerCase();
    const isDirect = mode === 'direct';
    state.qualitySelect.disabled = isDirect;
    if (state.note) {
      state.note.hidden = !isDirect;
    }
  }

  function syncAspectRatioSelect(video) {
    const state = playerStates.get(video);
    if (!state || !state.aspectRatioSelect) {
      return;
    }
    const tmdbId = window.tmdbId || null;
    const storedAspectRatio = getStoredAspectRatio(tmdbId);
    state.aspectRatioSelect.value = storedAspectRatio;
    applyAspectRatio(video, storedAspectRatio);
  }

  function syncSubtitleSelect(video) {
    const state = playerStates.get(video);
    if (!state || !state.subtitleSelect) {
      return;
    }

    state.subtitleSelect.innerHTML = '';
    state.subtitleOffsetGroup.hidden = !state.selectedSubtitleFile && !Number.isInteger(state.selectedSubtitleStream);

    const offOption = document.createElement('option');
    offOption.value = '';
    offOption.textContent = 'Subtitles off';
    state.subtitleSelect.appendChild(offOption);

    const useNativeSubsForHls = shouldUseSegmentedPlayback(video);
    (state.availableSubtitleStreams || []).forEach((stream, index) => {
      if (!useNativeSubsForHls && stream?.burn_supported === false) {
        return;
      }
      const option = document.createElement('option');
      option.value = `stream:${index}`;
      option.textContent = getSubtitleStreamLabel(stream);
      state.subtitleSelect.appendChild(option);
    });

    const canUseNativeTracks = canUseNativeExternalSubtitles(video);
    (state.availableSubtitleFiles || []).forEach((track, index) => {
      if (!state.serverSupportsSubtitleBurn && !canUseNativeTracks) {
        return;
      }
      const option = document.createElement('option');
      option.value = `file:${track.src}`;
      option.textContent = getSubtitleFileLabel(track, index);
      state.subtitleSelect.appendChild(option);
    });

    if (state.options.onGetSubtitles) {
      const getOption = document.createElement('option');
      getOption.value = GET_SUBTITLES_VALUE;
      getOption.textContent = 'Get new subtitles…';
      state.subtitleSelect.appendChild(getOption);
    }

    state.subtitleSelect.disabled = state.subtitleSelect.options.length <= 1;
    if (state.subtitleButton) {
      state.subtitleButton.disabled = state.subtitleSelect.disabled;
    }
    if (state.selectedSubtitleFile) {
      state.subtitleSelect.value = `file:${state.selectedSubtitleFile}`;
      return;
    }
    if (Number.isInteger(state.selectedSubtitleStream)) {
      state.subtitleSelect.value = `stream:${state.selectedSubtitleStream}`;
      return;
    }
    state.subtitleSelect.value = '';
  }

  function syncNativeTextTracks(video) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    if (shouldUseSegmentedPlayback(video)) {
      attachHlsNativeSubtitle(video);
      const nativeTracks = Array.from(video.textTracks || []);
      const hlsTrackObj = state.hlsNativeSubtitleTrack?.track ?? null;
      nativeTracks.forEach((track) => {
        track.mode = (track === hlsTrackObj) ? 'showing' : 'disabled';
      });
      return;
    }

    const shouldDisableTracks = video.dataset.playbackMode !== 'direct' || Boolean(state.selectedSubtitleStream) || Boolean(state.selectedSubtitleFile);
    const nativeTracks = Array.from(video.textTracks || []);
    nativeTracks.forEach((track) => {
      track.mode = shouldDisableTracks ? 'disabled' : 'hidden';
    });

    if (canUseNativeExternalSubtitles(video) && state.selectedSubtitleFile) {
      const matchingTrack = (state.availableSubtitleFiles || []).find((track) => track.src === state.selectedSubtitleFile);
      const matchingTrackIndex = matchingTrack ? matchingTrack.index : -1;
      if (matchingTrackIndex >= 0 && nativeTracks[matchingTrackIndex]) {
        nativeTracks.forEach((track, index) => {
          track.mode = index === matchingTrackIndex ? 'showing' : 'disabled';
        });
      }
    }

    applySubtitleOffset(video);
  }

  function applySubtitleOffset(video) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    const offset = Number(state.subtitleOffsetSeconds) || 0;
    const nativeTracks = Array.from(video.textTracks || []);
    nativeTracks.forEach((track) => {
      const cues = Array.from(track?.cues || []);
      cues.forEach((cue) => {
        const existingState = subtitleCueOffsetState.get(cue) || {
          startTime: cue.startTime,
          endTime: cue.endTime,
        };
        subtitleCueOffsetState.set(cue, existingState);
        cue.startTime = Math.max(0, existingState.startTime + offset);
        cue.endTime = Math.max(cue.startTime, existingState.endTime + offset);
      });
      // Force the browser to re-evaluate which cue is active at the current time.
      if (track.mode === 'showing') {
        track.mode = 'hidden';
        track.mode = 'showing';
      }
    });
  }

  function setSubtitleOffset(video, offsetSeconds) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    // Whole milliseconds, so that repeated steps do not add up rounding errors
    state.subtitleOffsetSeconds = Math.max(-30, Math.min(30, Math.round(offsetSeconds * 1000) / 1000));
    if (state.subtitleOffsetValue) {
      state.subtitleOffsetValue.textContent = formatOffset(state.subtitleOffsetSeconds);
    }
    applySubtitleOffset(video);
  }

  // Milliseconds; negative: the sound plays earlier. The server shifts it, so the
  // stream reloads, once after the last step.
  function setAudioOffset(video, offsetMs) {
    const RELOAD_DELAY_MS = 800;
    const state = playerStates.get(video);
    state.audioOffset = Math.max(-10000, Math.min(10000, offsetMs));
    state.audioOffsetValue.textContent = formatOffset(state.audioOffset / 1000);
    clearTimeout(state.audioOffsetTimer);
    state.audioOffsetTimer = setTimeout(async () => {
      UserSettings.setEntry(AUDIO_OFFSET_STORAGE_KEY, getAudioTrackEntry(video), state.audioOffset || null);
      try {
        await refreshPlaybackState(video, true);
      } catch (error) {
        console.error('Failed to switch audio offset:', error);
      }
    }, RELOAD_DELAY_MS);
  }

  function getStoredAudioOffset(video) {
    return UserSettings.getParsed(AUDIO_OFFSET_STORAGE_KEY)?.[getAudioTrackEntry(video)] || 0;
  }

  function formatOffset(seconds) {
    return `${seconds > 0 ? '+' : ''}${seconds.toFixed(2)}s`;
  }

  // Settings row "label  − value +  Reset". onStep(-1 | 1) per 50 ms step; holding a button repeats it.
  function createOffsetGroup(name, onStep, onReset) {
    const group = document.createElement('div');
    group.className = 'offsetGroup';

    const label = document.createElement('label');
    label.textContent = name;

    const [minus, plus] = [['−', -1], ['+', 1]].map(([sign, direction]) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'settingsToggle';
      button.textContent = sign;
      button.setAttribute('aria-label', `${name} ${sign}50 ms`);
      bindRepeatingButton(button, () => onStep(direction));
      return button;
    });

    const value = document.createElement('span');
    value.className = 'offsetValue';
    value.textContent = formatOffset(0);

    const reset = document.createElement('button');
    reset.type = 'button';
    reset.className = 'settingsToggle';
    reset.textContent = 'Reset';
    reset.addEventListener('click', onReset);

    group.append(label, minus, value, plus, reset);
    return { group, value };
  }

  function bindRepeatingButton(button, action) {
    const HOLD_DELAY_MS = 400;
    const REPEAT_MS = 50;
    let timer = null;
    const repeat = () => {
      action();
      timer = setTimeout(repeat, REPEAT_MS);
    };
    button.addEventListener('pointerdown', (event) => {
      if (event.button !== 0) return;
      action();
      clearTimeout(timer);
      timer = setTimeout(repeat, HOLD_DELAY_MS);
    });
    ['pointerup', 'pointerleave', 'pointercancel'].forEach((evt) => {
      button.addEventListener(evt, () => clearTimeout(timer));
    });
    // detail 0: a click without a pointer (keyboard)
    button.addEventListener('click', (event) => {
      if (event.detail === 0) action();
    });
  }

  async function getPlaybackInfo(videoPath, video) {
    return fetchJsonOrThrow(
      buildProbeUrl(videoPath, playerStates.get(video)),
      'Failed to get playback mode',
      video,
    );
  }

  // startTime: where a fresh attach starts (unless preserveTime keeps the current position)
  async function refreshPlaybackState(video, preserveTime = false, startTime = null) {
    const state = playerStates.get(video);
    if (!state) {
      return null;
    }

    const videoPath = video.dataset.videoPath || getVideoPath(video);
    let playbackInfo = await getPlaybackInfo(videoPath, video);
    // A newly loaded file (e.g. the next source) gets its track picked here
    if (!Number.isInteger(state.selectedAudioStream)) {
      state.selectedAudioStream = chooseAudioStream(video, playbackInfo.audio_streams || []);
      if (state.selectedAudioStream > 0) {
        playbackInfo = await getPlaybackInfo(videoPath, video);
      }
    }

    state.availableAudioStreams = playbackInfo.audio_streams || [];
    state.availableSubtitleStreams = playbackInfo.subtitle_streams || [];
    state.serverSupportsSubtitleBurn = playbackInfo.supports_subtitle_burn !== false;
    state.debugInfo = playbackInfo.debug || null;
    state.debugLastUpdatedAt = Date.now();
    video.dataset.playbackMode = playbackInfo.mode || 'transcode_full';
    syncNativeTextTracks(video);
    syncAudioSelect(video);
    syncSubtitleSelect(video);
    syncQualitySelect(video);
    renderDebugInfo(video);

    const targetTime = preserveTime ? getDisplayCurrentTime(video) : startTime;
    const nextUrl = shouldUseSegmentedPlayback(video) ? buildHlsPlaybackUrl(video) : buildPlaybackUrl(video);
    const currentUrl = state.currentPlaybackUrl || video.currentSrc || video.src || video.getAttribute('src') || '';
    if (currentUrl !== nextUrl) {
      const wasPlaying = preserveTime ? !video.paused : false;
      await attachPlaybackSource(video, nextUrl, wasPlaying, targetTime);
      state.currentPlaybackUrl = nextUrl;
    }

    return playbackInfo;
  }

  async function applyInitialStartTime(video) {
    const state = playerStates.get(video);
    if (!state || state.initialStartApplied) {
      return;
    }

    const startTime = state.options.startTime;
    if (!Number.isFinite(startTime) || startTime <= 0) {
      state.initialStartApplied = true;
      return;
    }

    state.initialStartApplied = true;
    seekVideo(video, String(startTime));
  }

  function invokePlayerHandler(handler, video, extra = {}) {
    if (typeof handler !== 'function') {
      return;
    }

    const state = playerStates.get(video) || null;
    const totalDuration = state ? (state.totalDuration || video.duration) : video.duration;
    const currentTime = getDisplayCurrentTime(video);

    handler({
      video,
      state,
      currentTime,
      totalDuration,
      ...extra,
    });
  }

  function invokeSelectionHandler(handler, video, extra = {}) {
    if (typeof handler !== 'function') {
      return undefined;
    }

    const state = playerStates.get(video) || null;
    return handler({
      video,
      state,
      audioStreams: state?.availableAudioStreams || [],
      subtitleStreams: state?.availableSubtitleStreams || [],
      subtitleFiles: state?.availableSubtitleFiles || [],
      selectedAudioStream: state?.selectedAudioStream ?? null,
      selectedSubtitleStream: state?.selectedSubtitleStream ?? null,
      selectedSubtitleFile: state?.selectedSubtitleFile || '',
      ...extra,
    });
  }

  async function checkServerReachable() {
    try {
      return (await fetch(`${TRANSCODE_BASE}/health`)).ok;
    } catch (error) {
      return false;
    }
  }

  async function fetchJsonOrThrow(url, fallbackMessage, video) {
    let response;
    try {
      response = await fetch(url);
    } catch (error) {
      const err = error instanceof Error ? error : new Error(fallbackMessage);
      err.isNetworkError = true;
      const serverReachable = await checkServerReachable();
      if (!serverReachable) {
        err.message = `Media server is not reachable at ${TRANSCODE_BASE}`;
      } else if (!err.message || err.message === 'Failed to fetch') {
        err.message = `${fallbackMessage} (request failed, unsupported media or CORS error)`;
      }
      if (video) {
        setError(video, err.message);
      }
      throw err;
    }

    if (!response.ok) {
      let message = fallbackMessage;
      try {
        const text = await response.text();
        if (text) {
          const trimmed = text.trim();
          if (trimmed.startsWith('{')) {
            try {
              const parsed = JSON.parse(trimmed);
              if (parsed && typeof parsed.error === 'string' && parsed.error) {
                message = parsed.error;
              }
            } catch (_) {
              message = trimmed;
            }
          } else if (trimmed.startsWith('<')) {
            // Strip HTML tags from server error pages (e.g. default Flask abort pages)
            const stripped = trimmed.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
            if (stripped) {
              message = stripped;
            }
          } else {
            message = trimmed;
          }
        }
      } catch (error) {
      }
      const err = new Error(message);
      err.status = response.status;
      err.isNetworkError = false;
      if (video) {
        setError(video, err.message);
      }
      throw err;
    }
    return response.json();
  }

  function normalizeErrorMessage(error, fallbackMessage) {
    if (!error) {
      return fallbackMessage;
    }

    if (typeof error === 'string') {
      return error;
    }

    if (error.message) {
      return error.message;
    }

    return fallbackMessage;
  }

  // action: {label, run} for the button instead of Retry; it gets the focus (Enter/OK runs it)
  function setError(video, message, action = null) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    state.errorMessage.textContent = message;
    state.errorAction = action?.run || retryPlayback;
    state.retryButton.textContent = action?.label || 'Retry';
    state.retryButton.hidden = false;
    state.errorDiv.style.display = 'flex';
    state.container.classList.remove('loading');
    if (action) {
      state.retryButton.focus();
    }
  }

  function clearError(video) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    state.errorMessage.textContent = '';
    if (document.activeElement === state.retryButton) {
      state.container.focus();
    }
    state.retryButton.hidden = true;
    state.errorDiv.style.display = 'none';
  }

  async function retryPlayback(video) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    clearError(video);
    const play = !video.paused;
    // Nothing played yet (server was down at page load): the resume point
    const targetTime = getDisplayCurrentTime(video) || (state.initialStartApplied ? 0 : state.options.startTime);
    try {
      await refreshPlaybackState(video, false, targetTime);
      const nextUrl = shouldUseSegmentedPlayback(video) ? buildHlsPlaybackUrl(video) : buildPlaybackUrl(video);
      state.currentPlaybackUrl = '';  // force a fresh attach
      if (!state.hlsInstance) {
        video.load();  // the element does not load the same URL again by itself
      }
      await attachPlaybackSource(video, nextUrl, play, targetTime);
      state.initialStartApplied = true;
    } catch (error) {
      await showServerOrMediaError(video, 'Failed to recover playback', error);
    }
  }

  // Loads the source anew at a time (a decode error leaves the element unusable)
  function restartAt(video, time, play) {
    const state = playerStates.get(video);
    const url = state.currentPlaybackUrl;
    state.currentPlaybackUrl = '';
    state.damagedAt = null;
    if (!state.hlsInstance) {
      video.load();
    }
    return attachPlaybackSource(video, url, play, time);
  }

  function nextSegmentStart(video) {
    const state = playerStates.get(video);
    return state.hlsInstance
      ? state.segmentStarts.find((start) => start > state.damagedAt + 0.1)
      : state.damagedAt + 10;
  }

  // hls.js takes a position this close before a loaded part as loaded, but only moves on
  // to that part while playing: a paused seek would wait forever
  function skipTinyGap(video) {
    const maxGap = playerStates.get(video).hlsInstance?.config.maxBufferHole ?? 0;
    const { buffered, currentTime } = video;
    const ranges = Array.from({ length: buffered.length }, (_, i) => [buffered.start(i), buffered.end(i)]);
    const next = ranges.find(([start]) => start > currentTime && start <= currentTime + maxGap);
    if (next && !ranges.some(([start, end]) => start <= currentTime && currentTime < end)) {
      video.currentTime = next[0];
    }
  }

  // Later segments are loaded but playback is stuck here: the file has a hole.
  // hls.js jumps small ones by itself, so give it a moment.
  function checkForHole(video) {
    const state = playerStates.get(video);
    const time = video.currentTime;
    const stuck = () => state.damagedAt === null && video.readyState < 3
      && state.lastBufferedStart !== null && state.lastBufferedStart > time && Math.abs(video.currentTime - time) < 0.5;
    if (!stuck()) {
      return;
    }
    clearTimeout(state.holeTimer);
    state.holeTimer = setTimeout(() => {
      if (!stuck()) {
        return;
      }
      state.damagedAt = time;
      const { buffered } = video;
      const starts = Array.from({ length: buffered.length }, (_, i) => buffered.start(i));
      const next = starts.find((start) => start > time);
      handleDamage(video, next === undefined ? undefined : next + 0.05);
    }, 1500);
  }

  // Playback reached state.damagedAt: pause and ask. Once confirmed, goes on from segment
  // to segment without asking again until the video plays.
  function handleDamage(video, next = nextSegmentStart(video)) {
    const state = playerStates.get(video);
    const from = state.damagedAt;
    if (next === undefined || next >= (state.totalDuration || Infinity)) {
      video.pause();
      setError(video, 'The rest of the video is damaged.');
      return;
    }
    const skip = () => {
      state.skippedTo = next;
      return restartAt(video, next, true);
    };
    if (state.skippedTo !== null && Math.abs(from - state.skippedTo) < 3) {
      skip();
      return;
    }
    video.pause();
    setError(video, 'Video is damaged. Skip over damaged part?', { label: 'Skip', run: skip });
  }

  // Not a single frame shown although the browser said it plays these codecs: have them
  // converted from now on, first the sound (little work), then the picture
  function convertUnplayable(video, play) {
    const delivery = playerStates.get(video).debugInfo?.delivery || {};
    const isPassed = (name, codec) => Boolean(codec) && passthrough[name].split(',').includes(codec);
    const name = isPassed('ac', delivery.audio_codec) ? 'ac' : isPassed('vc', delivery.video_codec) ? 'vc' : '';
    if (!name || video.getVideoPlaybackQuality().totalVideoFrames) {
      return false;
    }
    passthrough[name] = '';
    refreshPlaybackState(video, false, video.currentTime)
      .then(() => play && video.play().catch(() => {}))
      .catch((error) => showServerOrMediaError(video, 'Media file could not be played', error));
    return true;
  }

  // The browser could not decode the video: try the same spot once more (its
  // decoder can fail on a good file too), then treat it as damaged
  function handleDecodeError(video, wasPlaying) {
    if (convertUnplayable(video, wasPlaying)) {
      return;
    }
    const state = playerStates.get(video);
    const time = video.currentTime;
    const skipping = state.skippedTo !== null && Math.abs(time - state.skippedTo) < 3;
    if (!skipping && (state.decodeErrorAt === null || Math.abs(time - state.decodeErrorAt) >= 3)) {
      state.decodeErrorAt = time;
      restartAt(video, time, wasPlaying);
      return;
    }
    state.damagedAt = time;
    handleDamage(video);
  }

  async function isFileReachable(video) {
    const videoPath = video.dataset.videoPath || getVideoPath(video);
    try {
      return (await (await fetch(`${TRANSCODE_BASE}/reachable/${videoPath}`)).json()).reachable;
    } catch (error) {
      return true;  // unknown: show the usual error
    }
  }

  // The file's drive or folder is gone: stop for good and reload the previous
  // page (history.back() could show it as it was, with the gone titles)
  function leaveForGoneSource(video) {
    destroyHlsInstance(playerStates.get(video));
    video.pause();
    setError(video, 'The file is no longer reachable: its drive or folder was disconnected. Going back in 5 seconds…');
    const referrer = document.referrer && new URL(document.referrer);
    setTimeout(() => location.replace(referrer && referrer.origin === location.origin ? referrer.href : '/'), 5000);
  }

  async function showServerOrMediaError(video, fallbackMediaMessage, error) {
    if (error && error.isNetworkError === false) {
      setError(video, normalizeErrorMessage(error, fallbackMediaMessage));
      return;
    }

    const serverReachable = await checkServerReachable();
    if (!serverReachable) {
      setError(video, `Media server is not reachable at ${TRANSCODE_BASE}`);
      return;
    }

    setError(video, normalizeErrorMessage(error, fallbackMediaMessage));
  }

  async function getVideoDuration(videoPath, video) {
    const data = await fetchJsonOrThrow(
      `${TRANSCODE_BASE}/duration/${videoPath}`,
      'Failed to get video', // this is the first error that fails.
      video,
    );
    return data.duration;
  }

  function formatDuration(seconds) {
    if (!seconds || isNaN(seconds)) seconds = 0;

    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    const secs = Math.floor(seconds % 60);

    if (hours > 0) {
      return `${hours}:${minutes.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
    }

    return `${minutes}:${secs.toString().padStart(2, '0')}`;
  }

  function srcToVideoPath(src) {
    if (!src) {
      return '';
    }
    try {
      const url = new URL(src, window.location.href);
      return url.pathname.replace(/^\//, '').replace(/^media\//, '');
    } catch (error) {
      return src
        .replace(TRANSCODE_BASE + '/', '')
        .replace(/^\//, '')
        .replace(/^media\//, '')
        .split('?')[0]
        .split('#')[0];
    }
  }

  function getVideoPath(video) {
    const sourceSrc = video.querySelector('source')?.getAttribute('src') || '';
    const src = video.getAttribute('src') || video.currentSrc || sourceSrc;
    return srcToVideoPath(src);
  }

  function getSourceIndex(video) {
    const sources = Array.from(video.querySelectorAll('source'));
    const currentPath = video.dataset.videoPath || '';
    const currentIdx = sources.findIndex((s) => srcToVideoPath(s.getAttribute('src')) === currentPath);
    return { sources, currentIdx };
  }

  function updatePrevNextFileButtons(video) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }
    const { sources, currentIdx } = getSourceIndex(video);
    const hasMultiple = sources.length > 1;
    const getSrcTitle = (idx) => {
      const src = sources[idx];
      return src ? (src.getAttribute('data-src-title') || '').trim() : '';
    };
    if (state.prevFileButton) {
      const disabled = !hasMultiple || currentIdx <= 0;
      state.prevFileButton.disabled = disabled;
      const prevTitle = disabled ? '' : getSrcTitle(currentIdx - 1);
      if (prevTitle) {
        state.prevFileButton.setAttribute('title', `Previous: ${prevTitle}`);
      } else {
        state.prevFileButton.setAttribute('title', 'Previous file');
      }
    }
    if (state.nextFileButton) {
      const disabled = !hasMultiple || currentIdx < 0 || currentIdx >= sources.length - 1;
      state.nextFileButton.disabled = disabled;
      const nextTitle = disabled ? '' : getSrcTitle(currentIdx + 1);
      if (nextTitle) {
        state.nextFileButton.setAttribute('title', `Next: ${nextTitle}`);
      } else {
        state.nextFileButton.setAttribute('title', 'Next file');
      }
    }
    updateContainerMediaTitle(video);
  }

  function updateContainerMediaTitle(video) {
    const state = playerStates.get(video);
    if (!state || !state.mediaTitleEl) {
      return;
    }
    if (!state.options || !state.options.showMediaTitle) {
      return;
    }
    const { sources, currentIdx } = getSourceIndex(video);
    const activeSource = currentIdx >= 0 ? sources[currentIdx] : sources[0];
    const title = activeSource ? (activeSource.getAttribute('data-src-title') || '').trim() : '';
    state.mediaTitleEl.textContent = title;
    state.mediaTitleEl.hidden = !title;
  }

  async function switchToSourceByDelta(video, delta) {
    const state = playerStates.get(video);
    if (!state) {
      return false;
    }
    const { sources, currentIdx } = getSourceIndex(video);
    if (sources.length < 2 || currentIdx < 0) {
      return false;
    }
    const targetIdx = currentIdx + delta;
    if (targetIdx < 0 || targetIdx >= sources.length) {
      return false;
    }
    const nextSource = sources[targetIdx];
    const nextPath = srcToVideoPath(nextSource.getAttribute('src'));
    const currentPath = video.dataset.videoPath || '';
    if (!nextPath || nextPath === currentPath) {
      return false;
    }

    destroyHlsInstance(state);
    video.dataset.videoPath = nextPath;
    video.dataset.playbackMode = '';
    state.currentPlaybackUrl = '';
    state.totalDuration = null;
    state.selectedAudioStream = null;
    clearTimeout(state.audioOffsetTimer);
    state.audioOffset = getStoredAudioOffset(video);
    state.audioOffsetValue.textContent = formatOffset(state.audioOffset / 1000);
    state.selectedSubtitleStream = null;
    state.selectedSubtitleFile = '';
    state.availableAudioStreams = [];
    state.availableSubtitleStreams = [];
    state.initialStartApplied = true;
    try {
      video.currentTime = 0;
    } catch (error) {
    }

    try {
      await refreshPlaybackState(video, false);
      updatePrevNextFileButtons(video);
      video.play().catch(() => {});
      return true;
    } catch (error) {
      updatePrevNextFileButtons(video);
      return false;
    }
  }

  async function advanceToNextSource(video) {
    return switchToSourceByDelta(video, 1);
  }

  function getVideoWidthValue(video) {
    const inlineWidth = video.style.width;
    if (inlineWidth) {
      return inlineWidth;
    }

    const widthAttribute = video.getAttribute('width');
    if (widthAttribute) {
      return /^\d+$/.test(widthAttribute) ? `${widthAttribute}px` : widthAttribute;
    }

    const computedWidth = window.getComputedStyle(video).width;
    if (computedWidth && computedWidth !== 'auto' && computedWidth !== '0px') {
      return computedWidth;
    }

    return '';
  }

  function updatePlayPauseButton(video, button) {
    button.classList.toggle('playing', !video.paused);
    const state = playerStates.get(video);
    window.AllWebPlayer.paused = video.paused;
    if (state && state.container) {
      state.container.classList.toggle('is-playing', !video.paused);
      state.container.classList.toggle('is-paused', video.paused);
    }
  }

  function getSafeVolume(video) {
    if (!Number.isFinite(video.volume)) {
      return 1;
    }
    return Math.max(0, Math.min(video.volume, 1));
  }

  function updateVolumeControls(video) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    const currentVolume = getSafeVolume(video);
    const effectiveVolume = video.muted ? 0 : currentVolume;
    state.volumeSlider.value = String(Math.round(effectiveVolume * 100));

    state.muteButton.classList.toggle('muted', video.muted || effectiveVolume === 0);
  }

  function getDisplayCurrentTime(video) {
    // A debounced seek-bar seek is not applied yet: show where it is going.
    const pendingTarget = playerStates.get(video)?.pendingSeekTarget;
    if (Number.isFinite(pendingTarget)) {
      return pendingTarget;
    }
    return Number.isFinite(video.currentTime) ? video.currentTime : 0;
  }

  function updateTimeDisplay(video, totalDuration, timeDisplay, current = getDisplayCurrentTime(video)) {
    timeDisplay.current.textContent = formatDuration(current);
    timeDisplay.total.textContent = formatDuration(totalDuration);

    if (timeDisplay.end) {
      if (Number.isFinite(totalDuration) && totalDuration > 0) {
        const remaining = Math.max(0, totalDuration - current);
        timeDisplay.end.textContent = `-${formatDuration(remaining)}`;
      } else {
        timeDisplay.end.textContent = '0:00';
      }
    }
  }

  function updateSeekBar(video, seekBar, totalDuration) {
    if (!Number.isFinite(totalDuration) || totalDuration <= 0) {
      return;
    }

    if (!seekBar.matches(':active')) {
      seekBar.value = String(getDisplayCurrentTime(video));
    }
  }

  function clampSeekTarget(targetTime, totalDuration) {
    const safeTarget = Number.isFinite(targetTime) ? targetTime : 0;
    if (Number.isFinite(totalDuration) && totalDuration > 0) {
      return Math.max(0, Math.min(safeTarget, totalDuration));
    }
    return Math.max(0, safeTarget);
  }

  function getStillUrl(videoPath, seekTime, width, height) {
    const params = new URLSearchParams();
    params.set('t', String(Math.max(0, seekTime)));
    if (Number.isFinite(width) && width > 0) {
      params.set('w', String(Math.round(width)));
    }
    if (Number.isFinite(height) && height > 0) {
      params.set('h', String(Math.round(height)));
    }
    return `${TRANSCODE_BASE}/still/${videoPath}?${params.toString()}`;
  }

  function getPreviewDimensions(video) {
    const rect = video.getBoundingClientRect();
    const width = rect.width || video.clientWidth || video.videoWidth || 0;
    const height = rect.height || video.clientHeight || video.videoHeight || 0;
    return { width, height };
  }

  async function updateSeekPoster(video, seekTime) {
    const state = playerStates.get(video);
    if (!state || !state.options.swapPosterOnSeek || !video.dataset.videoPath) {
      return;
    }

    const posterRequestId = state.posterRequestId + 1;
    state.posterRequestId = posterRequestId;

    const { width, height } = getPreviewDimensions(video);
    const imageUrl = getStillUrl(video.dataset.videoPath, seekTime, width, height);

    try {
      const response = await fetch(imageUrl);
      if (!response.ok) {
        return;
      }

      const blob = await response.blob();
      if (state.posterRequestId !== posterRequestId) {
        return;
      }

      if (state.posterObjectUrl) {
        URL.revokeObjectURL(state.posterObjectUrl);
      }

      state.posterObjectUrl = URL.createObjectURL(blob);
      if (state.posterOverlay && state.posterActive) {
        state.posterOverlay.style.backgroundImage = `url("${state.posterObjectUrl}")`;
        state.posterOverlay.classList.remove('hidden');
      }
    } catch (error) {
      if (state.posterRequestId !== posterRequestId) {
        return;
      }
    }
  }

  function prepareSeekPoster(video) {
    const state = playerStates.get(video);
    if (!state || !state.options.swapPosterOnSeek) {
      return;
    }

    if (!state.posterActive) {
      state.originalPoster = video.getAttribute('poster') || '';
    }

    state.posterActive = true;
  }

  function restorePoster(video) {
    const state = playerStates.get(video);
    if (!state) return;

    if (state.posterObjectUrl) {
      URL.revokeObjectURL(state.posterObjectUrl);
      state.posterObjectUrl = null;
    }
    state.posterActive = false;
    if (state.posterOverlay) {
      state.posterOverlay.classList.add('hidden');
    }
  }

  async function renderPausedFrame(video) {
    try {
      const playPromise = video.play();
      if (playPromise && typeof playPromise.then === 'function') {
        await playPromise;
      }
      video.pause();
    } catch (error) {
    }
  }

  function handleSeekLoadedFrame(video) {
    const state = playerStates.get(video);
    if (!state || !state.pendingSeekContext) {
      return;
    }

    const { wasPlaying } = state.pendingSeekContext;
    state.pendingSeekContext = null;
    if (!wasPlaying && video.paused) {
      renderPausedFrame(video);
    }
  }

  // Every source (direct file or full-length HLS playlist) shares the file
  // timeline, so a seek is a plain currentTime change.
  function seekVideo(video, value) {
    const wasPlaying = !video.paused;
    const state = playerStates.get(video);
    const targetTime = parseFloat(value);

    // Loading has stopped at a damaged part: start again from the new position
    if (state && state.damagedAt !== null) {
      state.pendingSeekTarget = null;
      restartAt(video, targetTime, wasPlaying);
      return;
    }
    if (state) {
      state.pendingSeekContext = { wasPlaying, targetTime };
      state.pendingSeekTarget = null;
    }
    prepareSeekPoster(video);
    updateSeekPoster(video, targetTime);
    video.currentTime = targetTime;
    if (wasPlaying) {
      video.play().catch(() => {});
    }
  }

  function scheduleSeek(video, value) {
    const state = playerStates.get(video);
    if (state) {
      state.pendingSeekTarget = parseFloat(value);
    }
    const existing = seekDebounceTimers.get(video);
    if (existing) {
      clearTimeout(existing);
    }

    const timer = setTimeout(() => {
      seekDebounceTimers.delete(video);
      seekVideo(video, value);
    }, 250);

    seekDebounceTimers.set(video, timer);
  }

  const TEXT_SUBTITLE_CODECS = new Set(['subrip', 'srt', 'webvtt', 'ass', 'ssa', 'mov_text', 'text']);
  const CUE_START = /(?:(\d+):)?(\d{1,2}):(\d{2})\.(\d{3})\s*-->/g;

  function safeDecode(text) {
    try {
      return decodeURIComponent(text);
    } catch (error) {
      return text;
    }
  }

  // Subtitle to take line starts from: a file named like the video, else a text
  // stream in the video, else any subtitle file. Its language does not matter.
  function speechSubtitleUrl(video, state, videoPath) {
    const files = state.availableSubtitleFiles || [];
    const stem = safeDecode(videoPath.split('/').pop()).replace(/\.[^.]+$/, '');
    const own = files.find((file) => file.src.split('/').pop().startsWith(stem));
    const streamIndex = (state.availableSubtitleStreams || [])
      .findIndex((stream) => TEXT_SUBTITLE_CODECS.has(String(stream?.codec_name).toLowerCase()));
    if (!own && streamIndex >= 0) {
      return buildSubtitleVttUrl(video, streamIndex);
    }
    const file = own || files[0];
    return file ? new URL(file.src, window.location.href).href : null;
  }

  // ----- Where speech starts in the sound (/speech, voice activity detection) -----
  const SPEECH_WINDOW_SECONDS = 15;   // known this far ahead and behind the position
  const SPEECH_SEGMENT_SECONDS = 10;  // analysed and cached in pieces of this length
  const SPEECH_RETRY_MS = 30000;      // after a failed request

  // Of the playing file and audio track: `starts` by segment number (no entry: not analysed
  // yet, empty: nobody starts to speak there), in seconds of the file without the audio offset
  function speechCache(video) {
    const state = playerStates.get(video);
    const videoPath = video.dataset.videoPath || getVideoPath(video);
    if (!videoPath || !Number.isInteger(state?.selectedAudioStream) || !state.availableAudioStreams?.length) {
      return null;
    }
    const key = `${state.selectedAudioStream}:${videoPath}`;
    if (state.speechCache?.key !== key) {
      state.speechCache = { key, videoPath, stream: state.selectedAudioStream, starts: new Map(), requested: new Set() };
    }
    return state.speechCache;
  }

  // Numbers of the segments between two display times
  function speechSegments(video, from, to) {
    const state = playerStates.get(video);
    const offset = (state.audioOffset || 0) / 1000;
    const duration = state.totalDuration || video.duration || Infinity;
    const first = Math.floor(Math.max(0, from - offset) / SPEECH_SEGMENT_SECONDS);
    const last = Math.floor(Math.min(duration - 0.1, to - offset) / SPEECH_SEGMENT_SECONDS);
    return Array.from({ length: Math.max(0, last - first + 1) }, (_, i) => first + i);
  }

  // Analyses in the background what is missing around the position
  function updateSpeechCache(video) {
    const cache = getPlayerSettings().seekToSpeech ? speechCache(video) : null;
    if (!cache) {
      return;
    }
    const now = getDisplayCurrentTime(video);
    const missing = speechSegments(video, now - SPEECH_WINDOW_SECONDS, now + SPEECH_WINDOW_SECONDS)
      .filter((segment) => !cache.starts.has(segment) && !cache.requested.has(segment));
    // Neighbours in one request
    while (missing.length) {
      let count = 1;
      while (missing[count] === missing[0] + count) count += 1;
      requestSpeechStarts(cache, missing.splice(0, count));
    }
  }

  async function requestSpeechStarts(cache, segments) {
    segments.forEach((segment) => cache.requested.add(segment));
    const params = new URLSearchParams({
      start: segments[0] * SPEECH_SEGMENT_SECONDS,
      end: (segments.at(-1) + 1) * SPEECH_SEGMENT_SECONDS,
      stream: cache.stream,
    });
    try {
      const response = await fetch(`${TRANSCODE_BASE}/speech/${cache.videoPath}?${params}`, { priority: 'low' });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const starts = await response.json();
      segments.forEach((segment) => {
        cache.starts.set(segment, starts.filter((start) => Math.floor(start / SPEECH_SEGMENT_SECONDS) === segment));
      });
    } catch (error) {
      setTimeout(() => segments.forEach((segment) => cache.requested.delete(segment)), SPEECH_RETRY_MS);
    }
  }

  // Display times where speech starts between two display times; null if not all of it is analysed
  function cachedSpeechStarts(video, from, to) {
    const cache = speechCache(video);
    const segments = cache ? speechSegments(video, from, to) : [];
    if (!segments.length || !segments.every((segment) => cache.starts.has(segment))) {
      return null;
    }
    const offset = (playerStates.get(video).audioOffset || 0) / 1000;
    return segments.flatMap((segment) => cache.starts.get(segment)).map((start) => start + offset);
  }

  // Start times of subtitle lines: from the shown track, else from a subtitle
  // loaded once per video in the background (empty until it has loaded).
  function subtitleSpeechStarts(video) {
    const showing = Array.from(video.textTracks || []).find((t) => t.mode === 'showing');
    if (showing?.cues?.length) {
      return Array.from(showing.cues, (cue) => cue.startTime);
    }
    const state = playerStates.get(video);
    const videoPath = video.dataset.videoPath || getVideoPath(video);
    if (!state || !videoPath) {
      return [];
    }
    if (state.speech?.path !== videoPath) {
      const url = speechSubtitleUrl(video, state, videoPath);
      if (!url) {
        return [];  // none (yet): look again next time
      }
      const speech = { path: videoPath, starts: [] };
      state.speech = speech;
      fetch(url)
        .then((response) => (response.ok ? response.text() : ''))
        .then((text) => {
          speech.starts = Array.from(text.matchAll(CUE_START),
            (m) => Number(m[1] || 0) * 3600 + Number(m[2]) * 60 + Number(m[3]) + Number(m[4]) / 1000);
        })
        .catch(() => {});
    }
    return state.speech.starts;
  }

  // By the sound, else (nothing there, or not analysed yet) by the subtitles
  function speechTarget(video, current, deltaSeconds) {
    const sound = cachedSpeechStarts(video, Math.min(current, current + deltaSeconds), Math.max(current, current + deltaSeconds));
    const subtitles = subtitleSpeechStarts(video);  // loads them the first time
    return nearestStart(sound ?? [], current, deltaSeconds) ?? nearestStart(subtitles, current, deltaSeconds);
  }

  // Nearest start of speech within deltaSeconds (either direction), minus a lead-in;
  // null if there is none. Skips one closer than `nearest` of the distance.
  function nearestStart(starts, current, deltaSeconds, nearest = 1 / 3) {
    const LEAD_IN = 0.05;
    const minimum = Math.abs(deltaSeconds) * nearest;
    const inRange = deltaSeconds > 0
      ? starts.filter((start) => start >= current + minimum && start <= current + deltaSeconds)
      : starts.filter((start) => start <= current - minimum && start >= current + deltaSeconds);
    if (!inRange.length) {
      return null;
    }
    return (deltaSeconds > 0 ? Math.min(...inRange) : Math.max(...inRange)) - LEAD_IN;
  }

  function skipBy(video, deltaSeconds, toSpeech = false) {
    const state = playerStates.get(video);
    const totalDuration = state ? (state.totalDuration || video.duration) : video.duration;
    const current = getDisplayCurrentTime(video);
    const speech = toSpeech ? speechTarget(video, current, deltaSeconds) : null;
    const target = clampSeekTarget(speech ?? current + deltaSeconds, totalDuration);

    if (state) {
      state.seekBar.value = String(target);
    }

    seekVideo(video, String(target));
  }

  async function toggleFullscreen(container) {
    if (document.fullscreenElement === container) {
      await document.exitFullscreen();
      return;
    }

    await container.requestFullscreen();
  }

  // Real fullscreen, or the host page filling the viewport with the player (setFilled)
  function isFullscreen(state) {
    return document.fullscreenElement === state.container || state.container.classList.contains('is-filled');
  }

  function syncFullscreenState(video) {
    const state = playerStates.get(video);
    const fullscreen = isFullscreen(state);
    window.AllWebPlayer.fullscreen = fullscreen;
    state.container.classList.toggle('is-fullscreen', fullscreen);

    if (state.hideControlsTimer) {
      clearTimeout(state.hideControlsTimer);
      state.hideControlsTimer = null;
    }

    setControlsVisible(video, true);
    if (fullscreen) {
      scheduleControlsHide(video);
    }
  }

  function setControlsVisible(video, visible) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    state.controls.classList.toggle('is-visible', visible);
    if (!visible) state.container.classList.remove('mouse-moved');
    // console.log("set controls to", visible ? "visible" : "hide");
  }

  function scheduleControlsHide(video) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    if (state.hideControlsTimer) {
      clearTimeout(state.hideControlsTimer);
      state.hideControlsTimer = null;
    }

    if (!isFullscreen(state)) {
      setControlsVisible(video, true);
      return;
    }

    setControlsVisible(video, true);
    if (state.controlsHovered) {
      return;
    }
    state.hideControlsTimer = setTimeout(() => {
      setControlsVisible(video, false);
    }, state.options.controlsHideDelay);
  }

  function bindFullscreenVisibility(video) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    const showControls = () => scheduleControlsHide(video);
    const controlsEvents = ['mousemove', 'mousedown', 'touchstart', 'keydown'];

    controlsEvents.forEach((eventName) => {
      state.container.addEventListener(eventName, showControls);
    });
    // Browsers also send a mousemove without movement, e.g. after a page opens
    state.container.addEventListener('mousemove', (event) => {
      if (event.movementX || event.movementY) state.container.classList.add('mouse-moved');
    });

    // Pause the hide timer while hovering the controls bar so the user can
    // navigate inside it without it fading out.
    state.controls.addEventListener('mouseenter', () => {
      if (state.hideControlsTimer) {
        clearTimeout(state.hideControlsTimer);
        state.hideControlsTimer = null;
      }
      setControlsVisible(video, true);
      state.controlsHovered = true;
    });
    state.controls.addEventListener('mouseleave', () => {
      state.controlsHovered = false;
      scheduleControlsHide(video);
    });

    document.addEventListener('fullscreenchange', () => syncFullscreenState(video));
  }

  function setVideoVolume(video, sliderValue) {
    const state = playerStates.get(video);
    const normalizedVolume = Math.max(0, Math.min(parseFloat(sliderValue) / 100, 1));
    video.volume = normalizedVolume;

    if (normalizedVolume <= 0) {
      video.muted = true;
    } else {
      video.muted = false;
      if (state) {
        state.lastVolume = normalizedVolume;
      }
    }

    updateVolumeControls(video);
  }

  function toggleMute(video) {
    const state = playerStates.get(video);
    if (!state) {
      video.muted = !video.muted;
      return;
    }

    if (video.muted || getSafeVolume(video) === 0) {
      const restoredVolume = Number.isFinite(state.lastVolume) && state.lastVolume > 0 ? state.lastVolume : 1;
      video.muted = false;
      video.volume = restoredVolume;
    } else {
      state.lastVolume = getSafeVolume(video);
      video.muted = true;
    }

    updateVolumeControls(video);
  }

  async function enhanceVideo(video, index, options = {}) {
    if (video.dataset.allWebPlayerInitialized === 'true') {
      return;
    }

    video.dataset.allWebPlayerInitialized = 'true';

    const resolvedOptions = normalizeOptions(video, options);

    if (!video.hasAttribute('preload')) {
      video.preload = 'none';
    }

    if (!video.id) {
      video.id = `allWebPlayer-${index + 1}`;
    }

    const videoPath = getVideoPath(video);
    video.dataset.videoPath = videoPath;
    const externalSubtitleFiles = collectSubtitleTrackSources(video);

    const sourceWidth = getVideoWidthValue(video);

    const container = document.createElement('div');
    container.className = 'allWebPlayer-container loading';
    const parentClasses = resolvedOptions.parentClasses
      .split(/\s+/)
      .map((className) => className.trim())
      .filter(Boolean);
    if (parentClasses.length > 0) {
      container.classList.add(...parentClasses);
    }
    if (resolvedOptions.parentStyle) {
      container.style.cssText = resolvedOptions.parentStyle;
    }
    if (sourceWidth) {
      container.style.width = sourceWidth;
      video.style.width = '';
    }

    // Disable right click on video element
    video.addEventListener('contextmenu', function(e) {
      e.preventDefault();
    });

    const controls = document.createElement('div');
    controls.className = 'controls';

    const toggleButton = document.createElement('button');
    toggleButton.type = 'button';
    toggleButton.className = 'playButton iconButton';
    // toggleButton.textContent = '▶︎';

    const prevFileButton = document.createElement('button');
    prevFileButton.type = 'button';
    prevFileButton.className = 'prevFileButton iconButton';
    prevFileButton.setAttribute('aria-label', 'Previous file');

    const nextFileButton = document.createElement('button');
    nextFileButton.type = 'button';
    nextFileButton.className = 'nextFileButton iconButton';
    nextFileButton.setAttribute('aria-label', 'Next file');

    const seekBack30Button = document.createElement('button');
    seekBack30Button.type = 'button';
    seekBack30Button.className = 'seekBack30Button iconButton';
    // seekBack30Button.textContent = '-30s';

    const seekBack5Button = document.createElement('button');
    seekBack5Button.type = 'button';
    seekBack5Button.className = 'seekBack5Button iconButton';
    // seekBack5Button.textContent = '-5s';

    const seekForward5Button = document.createElement('button');
    seekForward5Button.type = 'button';
    seekForward5Button.className = 'seekForward5Button iconButton';
    // seekForward5Button.textContent = '+5s';

    const seekForward30Button = document.createElement('button');
    seekForward30Button.type = 'button';
    seekForward30Button.className = 'seekForward30Button iconButton';
    // seekForward30Button.textContent = '+30s';

    const fullscreenButton = document.createElement('button');
    fullscreenButton.type = 'button';
    fullscreenButton.className = 'fullscreenButton iconButton';
    // fullscreenButton.textContent = '⛶';

    const volumeGroup = document.createElement('div');
    volumeGroup.className = 'volume';

    const muteButton = document.createElement('button');
    muteButton.type = 'button';
    muteButton.className = 'muteButton iconButton';
    // muteButton.textContent = '🔇';

    const volumePopup = document.createElement('div');
    volumePopup.className = 'volume-popup';

    const volumeSlider = document.createElement('input');
    volumeSlider.type = 'range';
    volumeSlider.min = '0';
    volumeSlider.max = '100';
    volumeSlider.step = '1';
    volumeSlider.value = String(Math.round(getSafeVolume(video) * 100));
    volumeSlider.setAttribute('aria-label', 'Volume');

    const timeDisplay = document.createElement('span');
    timeDisplay.className = 'time';

    const currentTimeDisplay = document.createElement('span');
    currentTimeDisplay.className = 'current';
    currentTimeDisplay.textContent = '0:00';
    
    const separatorDisplay = document.createElement('span');
    separatorDisplay.className = 'separator';
    separatorDisplay.textContent = ' / ';

    const totalTimeDisplay = document.createElement('span');
    totalTimeDisplay.className = 'total';
    totalTimeDisplay.textContent = '0:00';

    const endTimeDisplay = document.createElement('span');
    endTimeDisplay.className = 'end';
    endTimeDisplay.textContent = '0:00';

    const audioTrigger = document.createElement('div');
    audioTrigger.className = 'selectTrigger';

    const audioButton = document.createElement('button');
    audioButton.type = 'button';
    audioButton.className = 'audioButton iconButton';
    // audioButton.textContent = 'Audio';

    const audioSelect = document.createElement('select');
    audioSelect.setAttribute('aria-label', 'Audio track');

    const subtitleTrigger = document.createElement('div');
    subtitleTrigger.className = 'selectTrigger';

    const subtitleButton = document.createElement('button');
    subtitleButton.type = 'button';
    subtitleButton.className = 'subtitleButton iconButton';
    // subtitleButton.textContent = 'Subtitles';

    const subtitleSelect = document.createElement('select');
    subtitleSelect.setAttribute('aria-label', 'Subtitle track');

    const settingsButton = document.createElement('button');
    settingsButton.type = 'button';
    // settingsButton.textContent = '⚙';
    settingsButton.className = 'settingsButton iconButton';
    settingsButton.setAttribute('aria-label', 'Open player settings and debug info');
    settingsButton.setAttribute('aria-expanded', 'false');

    volumePopup.appendChild(volumeSlider);
    volumeGroup.append(muteButton, volumePopup);

    timeDisplay.append(currentTimeDisplay, separatorDisplay, totalTimeDisplay);
    audioTrigger.append(audioSelect, audioButton);
    subtitleTrigger.append(subtitleSelect, subtitleButton);

    const settingsPanel = document.createElement('div');
    settingsPanel.className = 'settingsPanel';
    settingsPanel.hidden = true;

    const settingsPanelInner = document.createElement('div');
    settingsPanelInner.className = 'settingsPanelInner';

    const settingsHeader = document.createElement('div');
    settingsHeader.className = 'settingsHeader';

    const settingsTitle = document.createElement('h3');
    settingsTitle.textContent = 'Playback settings';

    const settingsActions = document.createElement('div');
    settingsActions.className = 'settingsActions';

    const debugToggleButton = document.createElement('button');
    debugToggleButton.type = 'button';
    debugToggleButton.textContent = 'Debug';
    debugToggleButton.className = 'settingsToggle';
    debugToggleButton.setAttribute('aria-expanded', 'false');

    const settingsCloseButton = document.createElement('button');
    settingsCloseButton.type = 'button';
    // settingsCloseButton.textContent = '✕';
    settingsCloseButton.className = 'settingsCloseButton iconButton';
    settingsCloseButton.setAttribute('aria-label', 'Close player settings');

    settingsActions.append(debugToggleButton, settingsCloseButton);
    settingsHeader.append(settingsTitle, settingsActions);

    const settingsContainer = document.createElement('div');
    settingsContainer.className = 'settingsContainer';

    const OFFSET_STEP_MS = 50;
    const { group: subtitleOffsetGroup, value: subtitleOffsetValue } = createOffsetGroup('Subtitle offset',
      (direction) => setSubtitleOffset(video, (state.subtitleOffsetSeconds || 0) + direction * OFFSET_STEP_MS / 1000),
      () => setSubtitleOffset(video, 0));
    const { group: audioOffsetGroup, value: audioOffsetValue } = createOffsetGroup('Audio offset',
      (direction) => setAudioOffset(video, state.audioOffset + direction * OFFSET_STEP_MS),
      () => setAudioOffset(video, 0));

    const qualityGroup = document.createElement('div');
    qualityGroup.className = 'qualityGroup';

    const qualityLabel = document.createElement('label');
    qualityLabel.textContent = 'Streaming quality';

    const qualitySelect = document.createElement('select');
    qualitySelect.className = 'qualitySelect';
    qualitySelect.setAttribute('aria-label', 'Streaming quality');
    HLS_QUALITY_OPTIONS.forEach((opt) => {
      const option = document.createElement('option');
      option.value = opt.value;
      option.textContent = opt.label;
      qualitySelect.appendChild(option);
    });
    qualitySelect.value = getStoredHlsQuality();

    const note = document.createElement('small');
    note.className = 'note';
    note.textContent = 'Direct-play file: served as-is, no re-encoding. Quality applies only to HLS-transcoded streams.';
    note.hidden = true;

    qualityGroup.append(qualityLabel, qualitySelect, note);

    // Aspect ratio override group
    const aspectRatioGroup = document.createElement('div');
    aspectRatioGroup.className = 'aspectRatioGroup';

    const aspectRatioLabel = document.createElement('label');
    aspectRatioLabel.textContent = 'Aspect ratio';

    const aspectRatioSelect = document.createElement('select');
    aspectRatioSelect.className = 'aspectRatioSelect';
    aspectRatioSelect.setAttribute('aria-label', 'Aspect ratio override');
    ASPECT_RATIO_OPTIONS.forEach((opt) => {
      const option = document.createElement('option');
      option.value = opt.value;
      option.textContent = opt.label;
      aspectRatioSelect.appendChild(option);
    });

    const aspectRatioNote = document.createElement('small');
    aspectRatioNote.className = 'note';
    aspectRatioNote.textContent = 'Override video aspect ratio when the file is encoded incorrectly.';

    aspectRatioGroup.append(aspectRatioLabel, aspectRatioSelect, aspectRatioNote);

    // Picture salvage
    const salvageGroup = document.createElement('div');
    salvageGroup.className = 'salvageGroup';

    const salvageLabel = document.createElement('label');
    salvageLabel.textContent = 'Picture salvage';

    const salvageButtons = document.createElement('div');
    salvageButtons.className = 'segmented';
    salvageButtons.append(...SALVAGE_LEVELS.map((level) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.value = level;
      button.textContent = level;
      return button;
    }));

    const salvageNote = document.createElement('small');
    salvageNote.className = 'note';
    salvageNote.textContent = 'For criminally bad encoded videos: smooths pixel blocks, keeps edges.';

    salvageGroup.append(salvageLabel, salvageButtons, salvageNote);

    settingsContainer.append(subtitleOffsetGroup, audioOffsetGroup, qualityGroup, aspectRatioGroup, salvageGroup);

    settingsPanelInner.append(settingsHeader, settingsContainer);
    settingsPanel.appendChild(settingsPanelInner);

    const debugPanel = document.createElement('div');
    debugPanel.className = 'debugPanel';
    debugPanel.hidden = true;

    const debugPanelInner = document.createElement('div');
    debugPanelInner.className = 'debugPanelInner';

    const debugHeader = document.createElement('div');
    debugHeader.className = 'debugHeader';

    const debugTitle = document.createElement('h3');
    debugTitle.textContent = 'Debug';

    const debugExpandButton = document.createElement('button');
    debugExpandButton.type = 'button';
    debugExpandButton.textContent = '⤢';
    debugExpandButton.className = 'debugExpand';
    debugExpandButton.setAttribute('aria-label', 'Expand debug window');
    debugExpandButton.setAttribute('aria-expanded', 'false');

    const debugCloseButton = document.createElement('button');
    debugCloseButton.type = 'button';
    debugCloseButton.textContent = '✕';
    debugCloseButton.className = 'debugClose';
    debugCloseButton.setAttribute('aria-label', 'Close debug window');

    const debugContent = document.createElement('div');
    debugContent.className = 'debugContent';
    debugContent.innerHTML = '<div class="debugEmpty">Open debug to load info.</div>';

    const debugHeaderActions = document.createElement('div');
    debugHeaderActions.style = "gap: 0.5rem; display:flex";
    debugHeaderActions.append(debugExpandButton, debugCloseButton);

    debugHeader.append(debugTitle, debugHeaderActions);
    debugPanelInner.append(debugHeader, debugContent);
    debugPanel.appendChild(debugPanelInner);

    const errorDiv = document.createElement('div');
    errorDiv.className = 'error';

    const errorMessage = document.createElement('span');
    errorMessage.id = 'errorText';

    const retryButton = document.createElement('button');
    retryButton.type = 'button';
    retryButton.textContent = 'Retry';
    retryButton.hidden = true;

    errorDiv.append(errorMessage, retryButton);

    const initialPosterSrc = video.getAttribute('poster') || '';
    const posterOverlay = document.createElement('div');
    posterOverlay.className = 'poster-overlay';
    if (initialPosterSrc) {
      posterOverlay.style.backgroundImage = `url("${initialPosterSrc}")`;
      video.removeAttribute('poster');
    }

    const seekBar = document.createElement('input');
    seekBar.id = 'seekBar';
    seekBar.type = 'range';
    seekBar.min = '0';
    seekBar.max = '100';
    seekBar.step = '0.05';
    seekBar.value = '0';
    // Don't let the seek bar be reached by Tab or retain keyboard focus
    // after a drag — otherwise browsers show a focus ring that looks
    // like the bar is "stuck highlighted" while paused/buffering.
    seekBar.tabIndex = -1;

    const controlElementMap = {
      play: toggleButton,
      seekBack30: seekBack30Button,
      seekBack5: seekBack5Button,
      seekForward5: seekForward5Button,
      seekForward30: seekForward30Button,
      volume: volumeGroup,
      audioTrack: audioTrigger,
      subtitles: subtitleTrigger,
      time: timeDisplay,
      seekBar: seekBar,
      endTime: endTimeDisplay,
      fullscreen: fullscreenButton,
      settings: settingsButton,
    };

    let mediaTitleEl = null;
    if (resolvedOptions.showMediaTitle) {
      mediaTitleEl = document.createElement('div');
      mediaTitleEl.className = 'mediaTitle';
    }

    const hasMultipleSources = video.querySelectorAll('source').length > 1;
    const layout = Array.isArray(resolvedOptions.controls) ? resolvedOptions.controls : [];
    const appendedControls = new Set();
    layout.forEach((name) => {
      if (name === 'fullscreen' && resolvedOptions.disableFullscreen) {
        return;
      }
      const element = controlElementMap[name];
      if (!element || appendedControls.has(name)) {
        return;
      }
      if (name === 'play' && hasMultipleSources) {
        controls.append(prevFileButton);
      }
      controls.append(element);
      appendedControls.add(name);
      if (name === 'play' && hasMultipleSources) {
        controls.append(nextFileButton);
      }
    });

    const parent = video.parentNode;
    parent.insertBefore(container, video);
    container.appendChild(video);
    container.appendChild(posterOverlay);
    container.appendChild(controls);
    if (mediaTitleEl) {
      container.appendChild(mediaTitleEl);
    }
    container.appendChild(settingsPanel);
    container.appendChild(debugPanel);
    container.appendChild(errorDiv);

    const state = {
      container,
      controls,
      toggleButton,
      prevFileButton,
      nextFileButton,
      fullscreenButton,
      muteButton,
      volumeSlider,
      audioButton,
      audioSelect,
      subtitleButton,
      subtitleSelect,
      settingsButton,
      settingsPanel,
      debugToggleButton,
      debugPanel,
      debugExpandButton,
      debugContent,
      seekBar,
      mediaTitleEl,
      timeDisplay,
      currentTimeDisplay,
      totalTimeDisplay,
      endTimeDisplay,
      errorDiv,
      errorMessage,
      retryButton,
      options: resolvedOptions,
      totalDuration: null,
      pendingSeekContext: null,
      pendingSeekTarget: null,
      hideControlsTimer: null,
      controlsHovered: false,
      lastVolume: getSafeVolume(video) > 0 ? getSafeVolume(video) : 1,
      posterOverlay,
      originalPosterUrl: initialPosterSrc ? `url("${initialPosterSrc}")` : '',
      originalPoster: initialPosterSrc,
      posterActive: false,
      posterRequestId: 0,
      posterObjectUrl: null,
      initialStartApplied: false,
      availableAudioStreams: [],
      availableSubtitleStreams: [],
      availableSubtitleFiles: externalSubtitleFiles,
      serverSupportsSubtitleBurn: true,
      selectedAudioStream: resolvedOptions.audioStream,
      selectedSubtitleStream: resolvedOptions.subtitleStream,
      selectedSubtitleFile: chooseSubtitleFile(externalSubtitleFiles, resolvedOptions.subtitleFile),
      debugInfo: null,
      debugLastUpdatedAt: null,
      debugRefreshTimer: null,
      isSettingsPanelOpen: false,
      isDebugPanelOpen: false,
      isDebugExpanded: false,
      currentPlaybackUrl: '',
      hlsInstance: null,
      isAttachingPlayback: false,
      attachInFlightPromise: null,
      attachRequestKey: '',
      attachGeneration: 0,
      segmentStarts: [],  // playlist times (s)
      lastBufferedStart: null,  // latest segment loaded since the last seek
      holeTimer: null,
      damagedAt: null,  // playback can't go past this time
      skippedTo: null,
      decodeErrorAt: null,
      lastAttachErrorAt: 0,
      subtitleOffsetGroup,
      subtitleOffsetValue,
      audioOffsetValue,
      audioOffset: getStoredAudioOffset(video),
      hlsNativeSubtitleTrack: null,
      hlsNativeSubtitleUrl: null,
      hlsNativeSubtitleBlobUrl: null,
      hlsQuality: getStoredHlsQuality(),
      salvage: UserSettings.getParsed(SALVAGE_STORAGE_KEY)?.[window.tmdbId] ?? null,
      qualitySelect,
      note,
      aspectRatioSelect,
      aspectRatioNote,
    };
    playerStates.set(video, state);
    audioOffsetValue.textContent = formatOffset(state.audioOffset / 1000);

    timeDisplay.current = currentTimeDisplay;
    timeDisplay.total = totalTimeDisplay;
    timeDisplay.end = endTimeDisplay;
    setControlsVisible(video, true);
    if (!resolvedOptions.disableFullscreen) {
      bindFullscreenVisibility(video);
    }

    const togglePlayback = async () => {
      if (video.paused) {
        try {
          clearError(video);
          await video.play();
        } catch (error) {
          console.error('Error playing video:', error);
          await showServerOrMediaError(video, 'Media file could not be played', error);
        }
      } else {
        video.pause();
      }
    };

    toggleButton.addEventListener('click', togglePlayback);

    prevFileButton.addEventListener('click', async () => {
      if (prevFileButton.disabled) {
        return;
      }
      await switchToSourceByDelta(video, -1);
    });

    nextFileButton.addEventListener('click', async () => {
      if (nextFileButton.disabled) {
        return;
      }
      await switchToSourceByDelta(video, 1);
    });

    updatePrevNextFileButtons(video);

    // Click on the video toggles play/pause, but we defer briefly so a
    // double-click can cancel it and trigger fullscreen instead of causing
    // a play->pause->play flicker.
    let videoClickTimer = null;
    const VIDEO_DBLCLICK_DELAY_MS = 220;
    video.addEventListener('click', () => {
      if (videoClickTimer) {
        return;
      }
      videoClickTimer = setTimeout(() => {
        videoClickTimer = null;
        togglePlayback();
      }, VIDEO_DBLCLICK_DELAY_MS);
    });
    let lastPointerType = 'mouse';
    video.addEventListener('pointerdown', (event) => { lastPointerType = event.pointerType; });
    video.addEventListener('dblclick', async (event) => {
      // Suppress browser default (bare-video fullscreen) so our container,
      // which hosts the custom controls overlay, goes fullscreen instead.
      event.preventDefault();
      if (videoClickTimer) {
        clearTimeout(videoClickTimer);
        videoClickTimer = null;
      }
      // Fullscreen on touch: a double tap on the left or right third is left to the
      // host page as 'awp:sidedoubletap' (detail.direction -1 | 1)
      if (lastPointerType === 'touch' && container.classList.contains('is-fullscreen')) {
        const box = video.getBoundingClientRect();
        const third = Math.floor(3 * (event.clientX - box.left) / box.width);
        if (third !== 1) {
          video.dispatchEvent(new CustomEvent('awp:sidedoubletap', { bubbles: true, detail: { direction: third < 1 ? -1 : 1 } }));
          return;
        }
      }
      if (resolvedOptions.disableFullscreen) {
        return;
      }
      try {
        await toggleFullscreen(container);
      } catch (error) {
        console.error('Error toggling fullscreen:', error);
      }
    });

    seekBack30Button.addEventListener('click', () => skipBy(video, -30));
    seekBack5Button.addEventListener('click', () => skipBy(video, -5));
    seekForward5Button.addEventListener('click', () => skipBy(video, 5));
    seekForward30Button.addEventListener('click', () => skipBy(video, 30));
    muteButton.addEventListener('click', () => toggleMute(video));
    if (!resolvedOptions.disableFullscreen) {
      fullscreenButton.addEventListener('click', async () => {
        try {
          await toggleFullscreen(container);
        } catch (error) {
          console.error('Error toggling fullscreen:', error);
        }
      });
    }

    // While dragging, `input` fires continuously: debounce those seeks.
    seekBar.addEventListener('input', () => {
      scheduleSeek(video, seekBar.value);
      updateTimeDisplay(video, state.totalDuration || video.duration, timeDisplay, seekBar.value);
    });
    // `change` fires on release (a click or the end of a drag): seek right away.
    seekBar.addEventListener('change', () => {
      clearTimeout(seekDebounceTimers.get(video));
      seekDebounceTimers.delete(video);
      seekVideo(video, seekBar.value);
    });
    // Blur after every interaction so the seek bar doesn't keep keyboard
    // focus (and therefore the focus outline) after a click or drag.
    ['mouseup', 'touchend', 'change'].forEach((evt) => {
      seekBar.addEventListener(evt, () => seekBar.blur());
    });

    volumeSlider.addEventListener('input', () => {
      setVideoVolume(video, volumeSlider.value);
    });

    ['mouseup', 'touchend', 'change'].forEach((evt) => {
      volumeSlider.addEventListener(evt, () => volumeSlider.blur());
    });

    settingsButton.addEventListener('click', () => {
      setSettingsPanelOpen(video, !state.isSettingsPanelOpen);
    });

    debugToggleButton.addEventListener('click', () => {
      setDebugPanelOpen(video, true);
    });

    debugCloseButton.addEventListener('click', () => {
      setDebugPanelOpen(video, false);
    });

    debugExpandButton.addEventListener('click', () => {
      state.isDebugExpanded = !state.isDebugExpanded;
      state.debugPanel.classList.toggle('isExpanded', state.isDebugExpanded);
      debugExpandButton.setAttribute('aria-expanded', state.isDebugExpanded ? 'true' : 'false');
      debugExpandButton.textContent = state.isDebugExpanded ? '⤡' : '⤢';
      debugExpandButton.setAttribute('aria-label', state.isDebugExpanded ? 'Collapse debug window' : 'Expand debug window');
      if (state.isDebugPanelOpen) {
        renderDebugInfo(video);
      }
    });

    settingsCloseButton.addEventListener('click', () => {
      setSettingsPanelOpen(video, false);
    });

    qualitySelect.addEventListener('change', async () => {
      const next = HLS_QUALITY_VALUES.has(qualitySelect.value) ? qualitySelect.value : 'auto';
      qualitySelect.value = next;
      if (state.hlsQuality === next) {
        return;
      }
      state.hlsQuality = next;
      setStoredHlsQuality(next);
      if (!shouldUseSegmentedPlayback(video)) {
        // Direct-play sources do not honor the quality selector; the change
        // will take effect the next time HLS is used.
        return;
      }
      const targetTime = getDisplayCurrentTime(video);
      const wasPlaying = !video.paused;
      try {
        const nextUrl = buildHlsPlaybackUrl(video);
        await attachPlaybackSource(video, nextUrl, wasPlaying, targetTime);
      } catch (error) {
        console.error('Failed to switch quality:', error);
      }
    });

    aspectRatioSelect.addEventListener('change', () => {
      const next = ASPECT_RATIO_VALUES.has(aspectRatioSelect.value) ? aspectRatioSelect.value : 'auto';
      aspectRatioSelect.value = next;
      const tmdbId = window.tmdbId || null;
      setStoredAspectRatio(tmdbId, next);
      applyAspectRatio(video, next);
    });

    const markSalvageLevel = () => {
      [...salvageButtons.children].forEach((button) => {
        button.setAttribute('aria-pressed', String(button.value === (state.salvage ?? 'off')));
      });
    };
    markSalvageLevel();
    salvageButtons.addEventListener('click', async (event) => {
      const value = event.target.closest('button')?.value;
      const level = value === 'off' ? null : value;
      if (level === undefined || level === state.salvage) {
        return;
      }
      state.salvage = level;
      markSalvageLevel();
      if (window.tmdbId) {
        UserSettings.setEntry(SALVAGE_STORAGE_KEY, window.tmdbId, state.salvage);
      }
      try {
        await refreshPlaybackState(video, true);
      } catch (error) {
        console.error('Failed to switch picture salvage:', error);
      }
    });

    retryButton.addEventListener('click', async () => {
      await state.errorAction(video);
    });
    // The player's keys (Enter/Space = play/pause) must not see it
    retryButton.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') e.stopPropagation();
    });

    audioSelect.addEventListener('change', async () => {
      const selectedAudioStream = parseOptionalStreamIndex(audioSelect.value) ?? 0;
      const selectionResult = invokeSelectionHandler(state.options.onChooseAudio, video, {
        nextAudioStream: selectedAudioStream,
        selectedOption: state.availableAudioStreams[selectedAudioStream] || null,
      });
      const audioStream = parseOptionalStreamIndex(selectionResult) ?? selectedAudioStream;
      UserSettings.setEntry(AUDIO_TRACK_STORAGE_KEY, getAudioTrackEntry(video), audioStream);
      await window.AllWebPlayer.setAudioStream(video, audioStream);
      audioSelect.blur();
    });

    subtitleSelect.addEventListener('change', async () => {
      const selectedValue = subtitleSelect.value;
      if (selectedValue === GET_SUBTITLES_VALUE) {
        syncSubtitleSelect(video);  // back to the playing track
        subtitleSelect.blur();
        state.options.onGetSubtitles(video);
        return;
      }
      if (!selectedValue) {
        invokeSelectionHandler(state.options.onSelectSubtitleTrack, video, {
          nextSubtitleStream: null,
          nextSubtitleFile: '',
          selectedOption: null,
        });
        await window.AllWebPlayer.setSubtitleFile(video, '');
        await window.AllWebPlayer.setSubtitleStream(video, null);
        subtitleSelect.blur();
        return;
      }

      if (selectedValue.startsWith('stream:')) {
        const selectedSubtitleStream = parseOptionalStreamIndex(selectedValue.slice('stream:'.length));
        const selectionResult = invokeSelectionHandler(state.options.onSelectSubtitleTrack, video, {
          nextSubtitleStream: selectedSubtitleStream,
          nextSubtitleFile: '',
          selectedOption: selectedSubtitleStream !== null ? state.availableSubtitleStreams[selectedSubtitleStream] || null : null,
        });
        const resolvedSubtitleStream = parseOptionalStreamIndex(selectionResult);
        await window.AllWebPlayer.setSubtitleStream(video, resolvedSubtitleStream ?? selectedSubtitleStream);
        subtitleSelect.blur();
        return;
      }

      if (selectedValue.startsWith('file:')) {
        const selectedSubtitleFile = normalizeSubtitleFilePath(selectedValue.slice('file:'.length));
        const selectionResult = invokeSelectionHandler(state.options.onSelectSubtitleTrack, video, {
          nextSubtitleStream: null,
          nextSubtitleFile: selectedSubtitleFile,
          selectedOption: (state.availableSubtitleFiles || []).find((track) => track.src === selectedSubtitleFile) || null,
        });
        const resolvedSubtitleFile = typeof selectionResult === 'string' ? normalizeSubtitleFilePath(selectionResult) : selectedSubtitleFile;
        if (canUseNativeExternalSubtitles(video)) {
          await window.AllWebPlayer.setSubtitleStream(video, null);
        }
        await window.AllWebPlayer.setSubtitleFile(video, resolvedSubtitleFile);
        subtitleSelect.blur();
      }
    });

    video.addEventListener('loadstart', () => clearError(video));
    video.addEventListener('play', () => updatePlayPauseButton(video, toggleButton));
    video.addEventListener('pause', () => updatePlayPauseButton(video, toggleButton));
    video.addEventListener('volumechange', () => updateVolumeControls(video));
    video.addEventListener('loadedmetadata', () => {
      applySubtitleOffset(video);
    });
    video.addEventListener('seeking', () => {
      state.lastBufferedStart = null;
      skipTinyGap(video);
      updateSpeechCache(video);
    });
    video.addEventListener('seeked', () => {
      handleSeekLoadedFrame(video);
    });
    video.addEventListener('error', async () => {
      const decodeError = video.error?.code === MediaError.MEDIA_ERR_DECODE;
      // The browser has paused it by now, but its pause event is still to come
      const wasPlaying = state.container.classList.contains('is-playing');
      if (state.hlsInstance && !decodeError) {
        return;
      }
      if (!(await isFileReachable(video))) {
        leaveForGoneSource(video);
        return;
      }
      if (decodeError) {
        handleDecodeError(video, wasPlaying);
        return;
      }
      restorePoster(video);
      await showServerOrMediaError(video, 'Media file is corrupt, unavailable, or the transcoder failed');
    });
    video.addEventListener('loadedmetadata', () => {
      const totalDuration = state.totalDuration || video.duration;
      if (Number.isFinite(totalDuration)) {
        state.totalDuration = totalDuration;
        seekBar.max = String(totalDuration);
      }
      updateTimeDisplay(video, state.totalDuration || video.duration, timeDisplay);
      updateSeekBar(video, seekBar, state.totalDuration || video.duration);
    });
    video.addEventListener('loadeddata', () => {
      handleSeekLoadedFrame(video);
    });
    video.addEventListener('waiting', () => {
      if (state.damagedAt !== null) {
        handleDamage(video);
        return;
      }
      checkForHole(video);
      setLoading(video, true);
    });
    video.addEventListener('playing', () => {
      restorePoster(video);
      setLoading(video, false);
    });
    video.addEventListener('canplay', () => {
      handleSeekLoadedFrame(video);
      setLoading(video, false);
    });
    // Some smart TVs never fire `canplay` until `play()` is invoked, leaving
    // the player stuck in the loading state. `loadeddata` fires once the
    // first frame is decoded and is reliably emitted on those devices.
    video.addEventListener('loadeddata', () => {
      setLoading(video, false);
    });
    video.addEventListener('progress', () => {
      // Safety net: once enough data is buffered to render a frame, drop
      // the loading overlay even if neither `canplay` nor `loadeddata`
      // fired (observed on some TV browsers).
      if (video.readyState >= 2) {
        setLoading(video, false);
      }
    });
    video.addEventListener('timeupdate', () => {
      const totalDuration = state.totalDuration || video.duration;
      updateTimeDisplay(video, totalDuration, timeDisplay);
      updateSeekBar(video, seekBar, totalDuration);
      updateSpeechCache(video);
      if (state.isDebugPanelOpen) {
        renderDebugInfo(video);
      }
      invokePlayerHandler(state.options.onTimeUpdate, video, {
        audioStreams: state.availableAudioStreams,
        subtitleStreams: state.availableSubtitleStreams,
        subtitleFiles: state.availableSubtitleFiles,
        selectedAudioStream: state.selectedAudioStream,
        selectedSubtitleStream: state.selectedSubtitleStream,
        selectedSubtitleFile: state.selectedSubtitleFile,
      });
    });
    video.addEventListener('ended', async () => {
      if (await advanceToNextSource(video)) {
        return;
      }
      setControlsVisible(video, true);
      invokePlayerHandler(state.options.onEnded, video, {
        audioStreams: state.availableAudioStreams,
        subtitleStreams: state.availableSubtitleStreams,
        subtitleFiles: state.availableSubtitleFiles,
        selectedAudioStream: state.selectedAudioStream,
        selectedSubtitleStream: state.selectedSubtitleStream,
        selectedSubtitleFile: state.selectedSubtitleFile,
      });
    });

    try {
      let playbackInfo = await getPlaybackInfo(videoPath, video);
      state.availableAudioStreams = playbackInfo.audio_streams || [];
      state.availableSubtitleStreams = playbackInfo.subtitle_streams || [];
      state.serverSupportsSubtitleBurn = playbackInfo.supports_subtitle_burn !== false;
      state.debugInfo = playbackInfo.debug || null;
      state.debugLastUpdatedAt = Date.now();

      if (!Number.isInteger(state.selectedAudioStream)) {
        state.selectedAudioStream = chooseAudioStream(video, state.availableAudioStreams);
        if (state.selectedAudioStream > 0) {
          playbackInfo = await refreshPlaybackState(video, false, resolvedOptions.startTime) || playbackInfo;
        }
      } else {
        playbackInfo = await refreshPlaybackState(video, false, resolvedOptions.startTime) || playbackInfo;
      }

      video.dataset.playbackMode = playbackInfo.mode || 'transcode_full';
      syncNativeTextTracks(video);
      syncAudioSelect(video);
      syncSubtitleSelect(video);
      syncQualitySelect(video);
      syncAspectRatioSelect(video);
      renderDebugInfo(video);
      if (!state.currentPlaybackUrl) {
        const initialUrl = shouldUseSegmentedPlayback(video) ? buildHlsPlaybackUrl(video) : buildPlaybackUrl(video);
        await attachPlaybackSource(video, initialUrl, false, resolvedOptions.startTime);
        state.currentPlaybackUrl = initialUrl;
      }
      await applyInitialStartTime(video);
    } catch (error) {
      console.error('Error getting playback mode:', error);
      if (!state.errorDiv.textContent) {
        await showServerOrMediaError(video, 'Media file is corrupt or unsupported', error);
      }
    }

    try {
      const duration = await getVideoDuration(videoPath, video);
      if (duration) {
        state.totalDuration = duration;
        seekBar.max = String(duration);
        updateTimeDisplay(video, duration, timeDisplay);
      } else if (video.readyState >= 1 && Number.isFinite(video.duration)) {
        state.totalDuration = video.duration;
        seekBar.max = String(video.duration);
        updateTimeDisplay(video, video.duration, timeDisplay);
      }
      await applyInitialStartTime(video);
    } catch (error) {
      console.error('Error getting video duration:', error);
      if (!state.errorDiv.textContent) {
        await showServerOrMediaError(video, 'Media file is corrupt or unsupported', error);
      }
    }

    updatePlayPauseButton(video, toggleButton);
    updateVolumeControls(video);

    video.addEventListener('emptied', () => {
      if (!state.isDebugPanelOpen) {
        stopDebugPolling(video);
      }
    });

    window.addEventListener('beforeunload', () => {
      stopDebugPolling(video);
    }, { once: true });
  }

  async function initWebPlayers(targetOrOptions = 'video.allWebPlayer', maybeOptions = {}) {
    const isTargetValue = typeof targetOrOptions === 'string'
      || targetOrOptions instanceof Element
      || Array.isArray(targetOrOptions)
      || (typeof NodeList !== 'undefined' && targetOrOptions instanceof NodeList)
      || (typeof HTMLCollection !== 'undefined' && targetOrOptions instanceof HTMLCollection);
    const target = isTargetValue ? targetOrOptions : 'video.allWebPlayer';
    const options = isTargetValue ? maybeOptions : targetOrOptions;
    let videos;
    if (typeof target === 'string') {
      videos = Array.from(document.querySelectorAll(target));
    } else if (target instanceof Element) {
      videos = [target];
    } else {
      videos = Array.from(target || []);
    }

    for (const [index, video] of videos.entries()) {
      await enhanceVideo(video, index, options);
    }
  }

  function resolveVideoArg(videoOrNothing) {
    if (videoOrNothing instanceof HTMLVideoElement) {
      return videoOrNothing;
    }
    return document.querySelector('video.allWebPlayer');
  }

  window.AllWebPlayer = {
    defaults: defaultOptions,
    paused: true,
    fullscreen: false,
    enhance: async (video, options = {}) => enhanceVideo(video, 0, options),
    init: initWebPlayers,
    initAll: (options = {}) => initWebPlayers('video.allWebPlayer', options),
    getState: (video) => playerStates.get(video) || null,
    getVideo: () => document.querySelector('video.allWebPlayer'),
    nearestStart,  // for tests/speech_timeline.py
    // toSpeech: stop at the next start of speech within deltaSeconds instead
    skipBy: (video, deltaSeconds, toSpeech = false) => {
      const v = resolveVideoArg(video);
      if (!v) return;
      skipBy(v, Number(deltaSeconds) || 0, toSpeech);
    },
    togglePlayPause: (video) => {
      const v = resolveVideoArg(video);
      if (!v) return;
      if (v.paused) {
        v.play().catch(() => {});
      } else {
        v.pause();
      }
    },
    seek: (video, seconds) => {
      const v = resolveVideoArg(video);
      if (!v) return;
      seekVideo(v, String(seconds));
    },
    // Moves only the playhead; the video follows with seek
    previewSeek: (video, seconds) => {
      const state = playerStates.get(video);
      const duration = state.totalDuration || video.duration;
      state.pendingSeekTarget = seconds;
      updateTimeDisplay(video, duration, state.timeDisplay);
      updateSeekBar(video, state.seekBar, duration);
    },
    // Fills the viewport with the player and treats it as fullscreen (the
    // Fullscreen API needs a user gesture, a page opened to play has none)
    setFilled: (video, filled) => {
      const v = resolveVideoArg(video);
      const state = v && playerStates.get(v);
      if (!state) return;
      state.container.classList.toggle('is-filled', filled);
      syncFullscreenState(v);
    },
    // Media time in seconds (video.currentTime is offset while transcoding)
    currentTime: (video) => {
      const v = resolveVideoArg(video);
      return v ? getDisplayCurrentTime(v) : 0;
    },
    // Shows the controls for the usual delay, as a mouse move does
    showControls: (video) => {
      const v = resolveVideoArg(video);
      if (v && playerStates.has(v)) scheduleControlsHide(v);
    },
    hideControls: (video) => {
      const v = resolveVideoArg(video);
      if (!v) return;
      const state = playerStates.get(v);
      if (!state) return;
      if (state.hideControlsTimer) {
        clearTimeout(state.hideControlsTimer);
        state.hideControlsTimer = null;
      }
      setControlsVisible(v, false);
    },
    toggleFullscreen: async (video) => {
      const v = resolveVideoArg(video);
      if (!v) return;
      const state = playerStates.get(v);
      const container = (state && state.container) || v.closest('.allWebPlayer-container') || v.parentElement || v;
      try {
        await toggleFullscreen(container);
      } catch (error) {
        console.error('toggleFullscreen failed:', error);
      }
    },
    toggleSubtitles: (video) => {
      const v = resolveVideoArg(video);
      if (!v) return null;
      const state = playerStates.get(v);
      if (!state || !state.subtitleSelect) return null;
      const select = state.subtitleSelect;
      const options = Array.from(select.options || []).filter((opt) => opt.value !== GET_SUBTITLES_VALUE);
      if (options.length <= 1) return null;
      let nextValue;
      if (select.value) {
        state.lastSubtitleValue = select.value;
        nextValue = '';
      } else {
        const remembered = state.lastSubtitleValue;
        const hasRemembered = remembered && options.some((opt) => opt.value === remembered);
        nextValue = hasRemembered ? remembered : options[1].value;
      }
      select.value = nextValue;
      select.dispatchEvent(new Event('change', { bubbles: true }));
      return nextValue;
    },
    setAudioStream: async (video, audioStream) => {
      const state = playerStates.get(video);
      if (!state) {
        return null;
      }
      state.selectedAudioStream = parseOptionalStreamIndex(audioStream) ?? 0;
      syncAudioSelect(video);
      return refreshPlaybackState(video, true);
    },
    setSubtitleStream: async (video, subtitleStream) => {
      const state = playerStates.get(video);
      if (!state) {
        return null;
      }
      state.selectedSubtitleStream = parseOptionalStreamIndex(subtitleStream);
      if (state.selectedSubtitleStream !== null) {
        state.selectedSubtitleFile = '';
      }
      syncSubtitleSelect(video);
      syncNativeTextTracks(video);
      if (shouldUseSegmentedPlayback(video)) {
        return state;
      }
      return refreshPlaybackState(video, true);
    },
    // Adds a subtitle file ({path, lang, label}) to the player and shows it
    addSubtitleFile: async (video, track) => {
      const state = playerStates.get(video);
      if (!state) {
        return null;
      }
      const trackEl = document.createElement('track');
      trackEl.kind = 'subtitles';
      trackEl.src = track.path;
      trackEl.srclang = track.lang || 'und';
      trackEl.label = track.label;
      video.appendChild(trackEl);
      const src = normalizeSubtitleFilePath(track.path);
      state.availableSubtitleFiles.push({
        index: Array.from(video.textTracks).indexOf(trackEl.track),
        src,
        lang: trackEl.srclang,
        label: track.label,
      });
      if (canUseNativeExternalSubtitles(video)) {
        await window.AllWebPlayer.setSubtitleStream(video, null);
      }
      return window.AllWebPlayer.setSubtitleFile(video, src);
    },
    // Removes subtitle files (by URL) from the player
    removeSubtitleFiles: async (video, paths) => {
      const state = playerStates.get(video);
      if (!state) {
        return null;
      }
      const removed = new Set(paths.map(normalizeSubtitleFilePath));
      const trackSrc = (el) => normalizeSubtitleFilePath(el.getAttribute('src') || '');
      video.querySelectorAll('track').forEach((el) => {
        if (removed.has(trackSrc(el))) {
          el.remove();
        }
      });
      // Remaining tracks moved up in video.textTracks
      const trackEls = Array.from(video.querySelectorAll('track'));
      const textTracks = Array.from(video.textTracks);
      state.availableSubtitleFiles = state.availableSubtitleFiles
        .filter((track) => !removed.has(track.src))
        .map((track) => ({ ...track, index: textTracks.indexOf(trackEls.find((el) => trackSrc(el) === track.src)?.track) }));
      if (removed.has(state.selectedSubtitleFile)) {
        return window.AllWebPlayer.setSubtitleFile(video, '');
      }
      syncSubtitleSelect(video);
      syncNativeTextTracks(video);
      return state;
    },
    setSubtitleFile: async (video, subtitleFile) => {
      const state = playerStates.get(video);
      if (!state) {
        return null;
      }
      state.selectedSubtitleFile = chooseSubtitleFile(state.availableSubtitleFiles || [], normalizeSubtitleFilePath(typeof subtitleFile === 'string' ? subtitleFile.trim() : ''));
      if (state.selectedSubtitleFile) {
        state.selectedSubtitleStream = null;
      }
      syncSubtitleSelect(video);
      syncNativeTextTracks(video);
      if (canUseNativeExternalSubtitles(video) || shouldUseSegmentedPlayback(video)) {
        return state;
      }
      return refreshPlaybackState(video, true);
    },
  };

  window.addEventListener('beforeunload', () => {
    document.querySelectorAll('video.allWebPlayer').forEach((video) => {
      const state = playerStates.get(video);
      destroyHlsInstance(state);
    });
  });
})();
