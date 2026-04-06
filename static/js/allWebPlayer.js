(() => {
  const seekDebounceTimers = new WeakMap();
  const playerStates = new WeakMap();
  let serverReachableCache = null;
  const defaultOptions = {
    swapPosterOnSeek: true,
    parentClasses: '',
    parentStyle: '',
    disableFullscreen: false,
    startTime: null,
    onTimeUpdate: null,
    onEnded: null,
  };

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
    return {
      swapPosterOnSeek: parseBooleanOption(video.dataset.awpSwapPosterOnSeek, defaultOptions.swapPosterOnSeek),
      parentClasses: video.dataset.awpParentClasses || '',
      parentStyle: video.dataset.awpParentStyle || '',
      disableFullscreen: parseBooleanOption(video.dataset.awpDisableFullscreen, defaultOptions.disableFullscreen),
      onTimeUpdate: resolveHandler(video.dataset.awpOnTimeupdate),
      onEnded: resolveHandler(video.dataset.awpOnEnded),
    };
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
    mergedOptions.parentClasses = typeof mergedOptions.parentClasses === 'string' ? mergedOptions.parentClasses : '';
    mergedOptions.parentStyle = typeof mergedOptions.parentStyle === 'string' ? mergedOptions.parentStyle : '';
    mergedOptions.startTime = Number.isFinite(Number(mergedOptions.startTime)) ? Math.max(0, Number(mergedOptions.startTime)) : null;
    mergedOptions.onTimeUpdate = resolveHandler(mergedOptions.onTimeUpdate);
    mergedOptions.onEnded = resolveHandler(mergedOptions.onEnded);

    return mergedOptions;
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
    const currentTime = getDisplayCurrentTime(video, totalDuration);

    handler({
      video,
      state,
      currentTime,
      totalDuration,
      ...extra,
    });
  }

  async function checkServerReachable() {
    if (serverReachableCache !== null) {
      return serverReachableCache;
    }

    try {
      const response = await fetch('http://localhost:9090/health');
      serverReachableCache = response.ok;
      return serverReachableCache;
    } catch (error) {
      serverReachableCache = false;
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
        err.message = 'Media server is not reachable at http://localhost:9090';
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
          message = text;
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

  function setError(video, message) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    state.errorDiv.textContent = message;
    state.errorDiv.style.opacity = '1';
    state.errorDiv.hidden = false;
  }

  function clearError(video) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    state.errorDiv.textContent = '';
    state.errorDiv.style.opacity = '0';
    state.errorDiv.hidden = true;
  }

  async function showServerOrMediaError(video, fallbackMediaMessage, error) {
    if (error && error.isNetworkError === false) {
      setError(video, normalizeErrorMessage(error, fallbackMediaMessage));
      return;
    }

    const serverReachable = await checkServerReachable();
    if (!serverReachable) {
      setError(video, 'Media server is not reachable at http://localhost:9090');
      return;
    }

    setError(video, normalizeErrorMessage(error, fallbackMediaMessage));
  }

  async function getPlaybackMode(videoPath, video) {
    const data = await fetchJsonOrThrow(
      `http://localhost:9090/probe/${videoPath}`,
      'Failed to get playback mode',
      video,
    );
    return data.mode;
  }

  async function getVideoDuration(videoPath, video) {
    const data = await fetchJsonOrThrow(
      `http://localhost:9090/duration/${videoPath}`,
      'Failed to get video duration',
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

  function getVideoPath(video) {
    const sourceSrc = video.querySelector('source')?.getAttribute('src') || '';
    const src = video.getAttribute('src') || video.currentSrc || sourceSrc;
    if (!src) {
      return '';
    }

    try {
      const url = new URL(src, window.location.href);
      return url.pathname.replace(/^\//, '').replace(/^media\//, '');
    } catch (error) {
      return src
        .replace('http://localhost:9090/', '')
        .replace(/^\//, '')
        .replace(/^media\//, '')
        .split('?')[0]
        .split('#')[0];
    }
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
    button.textContent = video.paused ? '▶︎' : '⏸︎';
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

    if (video.muted || effectiveVolume === 0) {
      state.muteButton.textContent = '🔈';
      return;
    }

    state.muteButton.textContent = '🔇';
  }

  function getDisplayCurrentTime(video, totalDuration) {
    const state = playerStates.get(video);
    if (!state) {
      return Number.isFinite(video.currentTime) ? video.currentTime : 0;
    }

    if (video.dataset.playbackMode !== 'direct' && Number.isFinite(state.pendingSeekTime)) {
      const localCurrent = Number.isFinite(video.currentTime) ? video.currentTime : 0;
      const displayCurrent = state.pendingSeekTime + localCurrent;
      return Number.isFinite(totalDuration) ? Math.min(displayCurrent, totalDuration) : displayCurrent;
    }

    return Number.isFinite(video.currentTime) ? video.currentTime : 0;
  }

  function updateTimeDisplay(video, totalDuration, timeDisplay) {
    const current = getDisplayCurrentTime(video, totalDuration);
    timeDisplay.current.textContent = formatDuration(current);
    timeDisplay.total.textContent = formatDuration(totalDuration);
  }

  function updateSeekBar(video, seekBar, totalDuration) {
    if (!Number.isFinite(totalDuration) || totalDuration <= 0) {
      return;
    }

    if (!seekBar.matches(':active')) {
      seekBar.value = String(getDisplayCurrentTime(video, totalDuration));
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
    return `http://localhost:9090/still/${videoPath}?${params.toString()}`;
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
      video.setAttribute('poster', state.posterObjectUrl);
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
    video.setAttribute('poster', 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==');
  }

  function restorePoster(video) {
    const state = playerStates.get(video);
    if (!state || !state.posterActive) {
      return;
    }

    if (state.posterObjectUrl) {
      URL.revokeObjectURL(state.posterObjectUrl);
      state.posterObjectUrl = null;
    }

    if (state.originalPoster) {
      video.setAttribute('poster', state.originalPoster);
    } else {
      video.removeAttribute('poster');
    }
    state.posterActive = false;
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

    const pendingSeekContext = state.pendingSeekContext;
    state.pendingSeekContext = null;
    restorePoster(video);

    state.pendingSeekTime = pendingSeekContext.targetTime;

    if (!pendingSeekContext.wasPlaying) {
      renderPausedFrame(video);
    }
  }

  function seekVideo(video, value) {
    const wasPlaying = !video.paused;
    const playbackMode = video.dataset.playbackMode;
    const state = playerStates.get(video);
    const targetTime = parseFloat(value);

    if (playbackMode === 'direct') {
      if (state) {
        state.pendingSeekTime = null;
        state.pendingSeekContext = { wasPlaying, targetTime };
      }
      prepareSeekPoster(video);
      updateSeekPoster(video, targetTime);
      video.currentTime = targetTime;
      if (wasPlaying) {
        video.play();
      }
      return;
    }

    if (state) {
      state.pendingSeekTime = targetTime;
      state.pendingSeekContext = { wasPlaying, targetTime };
      updateTimeDisplay(video, state.totalDuration || video.duration, state.timeDisplay);
      updateSeekBar(video, state.seekBar, state.totalDuration || video.duration);
    }

    prepareSeekPoster(video);
    updateSeekPoster(video, targetTime);

    const currentUrl = video.currentSrc || video.src || video.getAttribute('src');
    const url = new URL(currentUrl, window.location.href);
    url.searchParams.set('t', value);
    video.src = url.toString();
    video.load();
    if (wasPlaying) {
      video.addEventListener('loadedmetadata', () => video.play(), { once: true });
    }
  }

  function scheduleSeek(video, value) {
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

  function skipBy(video, deltaSeconds) {
    const state = playerStates.get(video);
    const totalDuration = state ? (state.totalDuration || video.duration) : video.duration;
    const current = getDisplayCurrentTime(video, totalDuration);
    const target = clampSeekTarget(current + deltaSeconds, totalDuration);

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

  function setControlsVisible(video, visible) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    state.controls.classList.toggle('is-visible', visible);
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

    if (document.fullscreenElement !== state.container) {
      setControlsVisible(video, true);
      return;
    }

    setControlsVisible(video, true);
    state.hideControlsTimer = setTimeout(() => {
      setControlsVisible(video, false);
    }, 3000);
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

    document.addEventListener('fullscreenchange', () => {
      const isFullscreen = document.fullscreenElement === state.container;
      state.container.classList.toggle('is-fullscreen', isFullscreen);

      if (state.hideControlsTimer) {
        clearTimeout(state.hideControlsTimer);
        state.hideControlsTimer = null;
      }

      setControlsVisible(video, true);
      if (isFullscreen) {
        scheduleControlsHide(video);
      }
    });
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

    const sourceWidth = getVideoWidthValue(video);

    const container = document.createElement('div');
    container.className = 'allWebPlayer-container';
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
      video.style.width = '100%';
    }

    const controls = document.createElement('div');
    controls.className = 'allWebPlayer-controls';

    const toggleButton = document.createElement('button');
    toggleButton.type = 'button';
    toggleButton.textContent = '▶︎';

    const seekBack30Button = document.createElement('button');
    seekBack30Button.type = 'button';
    seekBack30Button.textContent = '-30s';

    const seekBack5Button = document.createElement('button');
    seekBack5Button.type = 'button';
    seekBack5Button.textContent = '-5s';

    const seekForward5Button = document.createElement('button');
    seekForward5Button.type = 'button';
    seekForward5Button.textContent = '+5s';

    const seekForward30Button = document.createElement('button');
    seekForward30Button.type = 'button';
    seekForward30Button.textContent = '+30s';

    const fullscreenButton = document.createElement('button');
    fullscreenButton.type = 'button';
    fullscreenButton.textContent = '⛶';

    const volumeGroup = document.createElement('div');
    volumeGroup.className = 'allWebPlayer-volume';

    const muteButton = document.createElement('button');
    muteButton.type = 'button';
    muteButton.textContent = '🔇';

    const volumePopup = document.createElement('div');
    volumePopup.className = 'allWebPlayer-volume-popup';

    const volumeSlider = document.createElement('input');
    volumeSlider.type = 'range';
    volumeSlider.min = '0';
    volumeSlider.max = '100';
    volumeSlider.step = '1';
    volumeSlider.value = String(Math.round(getSafeVolume(video) * 100));
    volumeSlider.setAttribute('aria-label', 'Volume');

    volumePopup.appendChild(volumeSlider);
    volumeGroup.append(muteButton, volumePopup);

    const seekBar = document.createElement('input');
    seekBar.id = 'seekBar';
    seekBar.type = 'range';
    seekBar.min = '0';
    seekBar.max = '100';
    seekBar.step = '0.05';
    seekBar.value = '0';

    const timeDisplay = document.createElement('span');
    timeDisplay.className = 'time';

    const currentTimeDisplay = document.createElement('span');
    currentTimeDisplay.className = 'current';
    currentTimeDisplay.textContent = '0:00';

    const separatorDisplay = document.createElement('span');
    separatorDisplay.textContent = ' / ';

    const totalTimeDisplay = document.createElement('span');
    totalTimeDisplay.className = 'total';
    totalTimeDisplay.textContent = '0:00';

    timeDisplay.append(currentTimeDisplay, separatorDisplay, totalTimeDisplay);

    const errorDiv = document.createElement('div');
    errorDiv.className = 'allWebPlayer-error';
    errorDiv.hidden = true;

    /* CONTROLS ORDER! */
    controls.append(
      toggleButton,
      seekBack30Button,
      seekBack5Button,
      seekForward5Button,
      seekForward30Button,
      volumeGroup,
      timeDisplay,
      seekBar,
    );

    if (!resolvedOptions.disableFullscreen) {
      controls.append(fullscreenButton);
    }

    const parent = video.parentNode;
    parent.insertBefore(container, video);
    container.appendChild(video);
    container.appendChild(controls);
    container.appendChild(errorDiv);

    const state = {
      container,
      controls,
      toggleButton,
      fullscreenButton,
      muteButton,
      volumeSlider,
      seekBar,
      timeDisplay,
      currentTimeDisplay,
      totalTimeDisplay,
      errorDiv,
      options: resolvedOptions,
      totalDuration: null,
      pendingSeekTime: null,
      pendingSeekContext: null,
      hideControlsTimer: null,
      lastVolume: getSafeVolume(video) > 0 ? getSafeVolume(video) : 1,
      originalPoster: video.getAttribute('poster') || '',
      posterActive: false,
      posterRequestId: 0,
      posterObjectUrl: null,
      initialStartApplied: false,
    };
    playerStates.set(video, state);

    timeDisplay.current = currentTimeDisplay;
    timeDisplay.total = totalTimeDisplay;
    setControlsVisible(video, true);
    if (!resolvedOptions.disableFullscreen) {
      bindFullscreenVisibility(video);
    }

    toggleButton.addEventListener('click', async () => {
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

    seekBar.addEventListener('input', () => {
      scheduleSeek(video, seekBar.value);
    });

    volumeSlider.addEventListener('input', () => {
      setVideoVolume(video, volumeSlider.value);
    });

    video.addEventListener('loadstart', () => clearError(video));
    video.addEventListener('play', () => updatePlayPauseButton(video, toggleButton));
    video.addEventListener('pause', () => updatePlayPauseButton(video, toggleButton));
    video.addEventListener('volumechange', () => updateVolumeControls(video));
    video.addEventListener('seeked', () => {
      if (video.dataset.playbackMode === 'direct') {
        handleSeekLoadedFrame(video);
      }
    });
    video.addEventListener('error', async () => {
      restorePoster(video);
      await showServerOrMediaError(video, 'Media file is corrupt or unsupported');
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
    video.addEventListener('canplay', () => {
      handleSeekLoadedFrame(video);
    });
    video.addEventListener('timeupdate', () => {
      const totalDuration = state.totalDuration || video.duration;
      updateTimeDisplay(video, totalDuration, timeDisplay);
      updateSeekBar(video, seekBar, totalDuration);
      invokePlayerHandler(state.options.onTimeUpdate, video);
    });
    video.addEventListener('ended', () => {
      invokePlayerHandler(state.options.onEnded, video);
    });

    try {
      const mode = await getPlaybackMode(videoPath, video);
      if (mode) {
        video.dataset.playbackMode = mode;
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

  window.AllWebPlayer = {
    defaults: defaultOptions,
    enhance: async (video, options = {}) => enhanceVideo(video, 0, options),
    init: initWebPlayers,
    initAll: (options = {}) => initWebPlayers('video.allWebPlayer', options),
  };
})();
