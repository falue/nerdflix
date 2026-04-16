(() => {
  const seekDebounceTimers = new WeakMap();
  const playerStates = new WeakMap();
  const subtitleCueOffsetState = new WeakMap();
  let serverReachableCache = null;
  const defaultOptions = {
    swapPosterOnSeek: true,
    parentClasses: '',
    parentStyle: '',
    disableFullscreen: false,
    startTime: null,
    audioStream: null,
    subtitleStream: null,
    subtitleFile: '',
    preferredAudioLanguage: '',
    onTimeUpdate: null,
    onEnded: null,
    onSelectSubtitleTrack: null,
    onChooseAudio: null,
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
      audioStream: video.dataset.awpAudioStream,
      subtitleStream: video.dataset.awpSubtitleStream,
      subtitleFile: video.dataset.awpSubtitleFile || '',
      preferredAudioLanguage: video.dataset.awpPreferredAudioLanguage || '',
      onTimeUpdate: resolveHandler(video.dataset.awpOnTimeupdate),
      onEnded: resolveHandler(video.dataset.awpOnEnded),
      onSelectSubtitleTrack: resolveHandler(video.dataset.awpOnSelectSubtitleTrack),
      onChooseAudio: resolveHandler(video.dataset.awpOnChooseAudio),
    };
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
    mergedOptions.audioStream = parseOptionalStreamIndex(mergedOptions.audioStream);
    mergedOptions.subtitleStream = parseOptionalStreamIndex(mergedOptions.subtitleStream);
    mergedOptions.subtitleFile = typeof mergedOptions.subtitleFile === 'string' ? mergedOptions.subtitleFile.trim() : '';
    mergedOptions.preferredAudioLanguage = typeof mergedOptions.preferredAudioLanguage === 'string' ? mergedOptions.preferredAudioLanguage.trim().toLowerCase() : '';
    mergedOptions.onTimeUpdate = resolveHandler(mergedOptions.onTimeUpdate);
    mergedOptions.onEnded = resolveHandler(mergedOptions.onEnded);
    mergedOptions.onSelectSubtitleTrack = resolveHandler(mergedOptions.onSelectSubtitleTrack);
    mergedOptions.onChooseAudio = resolveHandler(mergedOptions.onChooseAudio);

    return mergedOptions;
  }

  function normalizeLanguageTag(language) {
    if (typeof language !== 'string') {
      return '';
    }
    return language.trim().toLowerCase().split(/[-_]/)[0];
  }

  function getSelectedStreamParams(state) {
    const params = new URLSearchParams();
    if (!state) {
      return params;
    }
    if (Number.isInteger(state.selectedAudioStream) && state.selectedAudioStream >= 0) {
      params.set('audio', String(state.selectedAudioStream));
    }
    if (Number.isInteger(state.selectedSubtitleStream) && state.selectedSubtitleStream >= 0) {
      params.set('sub', String(state.selectedSubtitleStream));
    }
    if (state.selectedSubtitleFile) {
      params.set('subfile', state.selectedSubtitleFile);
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
      return resolvedUrl.pathname;
    } catch (error) {
      return trimmed;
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

  function buildProbeUrl(videoPath, state) {
    const params = getSelectedStreamParams(state);
    const query = params.toString();
    return `http://localhost:9090/probe/${videoPath}${query ? `?${query}` : ''}`;
  }

  function buildPlaybackUrl(video, seekTime = null) {
    const state = playerStates.get(video);
    const videoPath = video.dataset.videoPath || getVideoPath(video);
    const params = getSelectedStreamParams(state);
    if (Number.isFinite(seekTime) && seekTime >= 0) {
      params.set('t', String(seekTime));
    }
    const query = params.toString();
    return `http://localhost:9090/${videoPath}${query ? `?${query}` : ''}`;
  }

  function getLoadedRangeEnd(video) {
    try {
      if (!video.buffered || video.buffered.length <= 0) {
        return Number.isFinite(video.duration) ? video.duration : 0;
      }
      return video.buffered.end(video.buffered.length - 1);
    } catch (error) {
      return Number.isFinite(video.duration) ? video.duration : 0;
    }
  }

  function rememberLoadedSeekWindow(video) {
    const state = playerStates.get(video);
    if (!state || video.dataset.playbackMode === 'direct' || !Number.isFinite(state.pendingSeekTime)) {
      return;
    }

    const rangeEnd = getLoadedRangeEnd(video);
    if (!Number.isFinite(rangeEnd) || rangeEnd <= 0) {
      return;
    }

    const start = Math.max(0, state.pendingSeekTime);
    const end = start + rangeEnd;
    if (!Number.isFinite(end) || end <= start) {
      return;
    }

    state.loadedSeekWindows = (state.loadedSeekWindows || [])
      .filter((windowEntry) => windowEntry && Number.isFinite(windowEntry.start) && Number.isFinite(windowEntry.end) && windowEntry.end > windowEntry.start)
      .filter((windowEntry) => windowEntry.url !== (video.currentSrc || video.src || ''));
    state.loadedSeekWindows.unshift({
      start,
      end,
      url: video.currentSrc || video.src || '',
    });
    state.loadedSeekWindows = state.loadedSeekWindows.slice(0, 8);
  }

  function findReusableSeekWindow(video, targetTime) {
    const state = playerStates.get(video);
    if (!state || !Array.isArray(state.loadedSeekWindows)) {
      return null;
    }

    return state.loadedSeekWindows.find((windowEntry) => {
      if (!windowEntry || !windowEntry.url) {
        return false;
      }
      return targetTime >= windowEntry.start && targetTime <= windowEntry.end;
    }) || null;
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
    const currentDisplayTime = getDisplayCurrentTime(video, state.totalDuration || video.duration);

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

  function choosePreferredAudioStream(audioStreams, preferredLanguage) {
    if (!Array.isArray(audioStreams) || audioStreams.length === 0) {
      return 0;
    }

    const normalizedPreferredLanguage = normalizeLanguageTag(preferredLanguage);
    if (normalizedPreferredLanguage) {
      const preferredIndex = audioStreams.findIndex((stream) => {
        const language = normalizeLanguageTag(stream?.tags?.language);
        return language && language === normalizedPreferredLanguage;
      });
      if (preferredIndex >= 0) {
        return preferredIndex;
      }
    }

    const defaultIndex = audioStreams.findIndex((stream) => Boolean(stream?.disposition?.default));
    if (defaultIndex >= 0) {
      return defaultIndex;
    }

    return 0;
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

  function getSubtitleStreamLabel(stream, index) {
    const language = normalizeLanguageTag(stream?.tags?.language) || 'und';
    const codec = (stream?.codec_name || 'subtitle').toUpperCase();
    const title = stream?.tags?.title || '';
    const titlePrefix = title ? `${title} ` : '';
    const unsupportedSuffix = stream?.burn_supported === false ? ' unsupported' : '';
    return `Embedded ${index + 1}: ${titlePrefix}${language.toUpperCase()} ${codec}${unsupportedSuffix}`.trim();
  }

  function getSubtitleFileLabel(track, index) {
    const language = normalizeLanguageTag(track?.lang) || 'und';
    const label = track?.label || `Track ${index + 1}`;
    return `External ${index + 1}: ${label} ${language.toUpperCase()}`.trim();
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

  function syncSubtitleSelect(video) {
    const state = playerStates.get(video);
    if (!state || !state.subtitleSelect) {
      return;
    }

    state.subtitleSelect.innerHTML = '';

    const offOption = document.createElement('option');
    offOption.value = '';
    offOption.textContent = 'Subtitles off';
    state.subtitleSelect.appendChild(offOption);

    (state.availableSubtitleStreams || []).forEach((stream, index) => {
      if (stream?.burn_supported === false) {
        return;
      }
      const option = document.createElement('option');
      option.value = `stream:${index}`;
      option.textContent = getSubtitleStreamLabel(stream, index);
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
    });
  }

  function setSubtitleOffset(video, offsetSeconds) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    state.subtitleOffsetSeconds = Math.max(-30, Math.min(30, Number(offsetSeconds) || 0));
    if (state.subtitleOffsetSlider) {
      state.subtitleOffsetSlider.value = String(state.subtitleOffsetSeconds);
    }
    if (state.subtitleOffsetValue) {
      state.subtitleOffsetValue.textContent = `${state.subtitleOffsetSeconds > 0 ? '+' : ''}${state.subtitleOffsetSeconds.toFixed(1)}s`;
    }
    applySubtitleOffset(video);
  }

  async function getPlaybackInfo(videoPath, video) {
    return fetchJsonOrThrow(
      buildProbeUrl(videoPath, playerStates.get(video)),
      'Failed to get playback mode',
      video,
    );
  }

  async function refreshPlaybackState(video, preserveTime = false) {
    const state = playerStates.get(video);
    if (!state) {
      return null;
    }

    const videoPath = video.dataset.videoPath || getVideoPath(video);
    const playbackInfo = await getPlaybackInfo(videoPath, video);

    state.availableAudioStreams = playbackInfo.audio_streams || [];
    state.availableSubtitleStreams = playbackInfo.subtitle_streams || [];
    state.serverSupportsSubtitleBurn = playbackInfo.supports_subtitle_burn !== false;
    state.debugInfo = playbackInfo.debug || null;
    state.debugLastUpdatedAt = Date.now();
    video.dataset.playbackMode = playbackInfo.mode || 'transcode_full';
    syncNativeTextTracks(video);
    syncAudioSelect(video);
    syncSubtitleSelect(video);
    renderDebugInfo(video);

    const targetTime = preserveTime ? getDisplayCurrentTime(video, state.totalDuration || video.duration) : null;
    const nextUrl = buildPlaybackUrl(video, targetTime);
    const currentUrl = video.currentSrc || video.src || video.getAttribute('src') || '';
    if (currentUrl !== nextUrl) {
      const wasPlaying = preserveTime ? !video.paused : false;
      video.src = nextUrl;
      video.load();
      if (wasPlaying) {
        video.addEventListener('loadedmetadata', () => video.play(), { once: true });
      }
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
    const currentTime = getDisplayCurrentTime(video, totalDuration);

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

    state.errorMessage.textContent = message;
    if (state.retryButton) {
      state.retryButton.hidden = false;
    }
    state.errorDiv.style.display = 'flex';
  }

  function clearError(video) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    state.errorMessage.textContent = '';
    if (state.retryButton) {
      state.retryButton.hidden = true;
    }
    state.errorDiv.style.display = 'none';
  }

  async function retryPlayback(video) {
    const state = playerStates.get(video);
    if (!state) {
      return;
    }

    clearError(video);
    const targetTime = getDisplayCurrentTime(video, state.totalDuration || video.duration);
    try {
      await refreshPlaybackState(video, false);
      const nextUrl = buildPlaybackUrl(video, targetTime);
      video.src = nextUrl;
      video.load();
    } catch (error) {
      await showServerOrMediaError(video, 'Failed to recover playback', error);
    }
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

  async function getVideoDuration(videoPath, video) {
    const data = await fetchJsonOrThrow(
      `http://localhost:9090/duration/${videoPath}`,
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
      state.muteButton.textContent = '🔇';
      return;
    }

    state.muteButton.textContent = '🔈';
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

  function updateTimeDisplay(video, totalDuration, timeDisplay, current = getDisplayCurrentTime(video, totalDuration)) {
    // const current = getDisplayCurrentTime(video, totalDuration);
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
    rememberLoadedSeekWindow(video);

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

    const reusableWindow = findReusableSeekWindow(video, targetTime);
    if (reusableWindow) {
      if (state) {
        state.pendingSeekTime = reusableWindow.start;
        state.pendingSeekContext = { wasPlaying, targetTime };
      }
      const localTarget = Math.max(0, targetTime - reusableWindow.start);
      if ((video.currentSrc || video.src || '') !== reusableWindow.url) {
        video.src = reusableWindow.url;
        video.load();
        video.addEventListener('loadedmetadata', () => {
          video.currentTime = localTarget;
          if (wasPlaying) {
            video.play();
          }
        }, { once: true });
      } else {
        video.currentTime = localTarget;
        if (wasPlaying) {
          video.play();
        }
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

    video.src = buildPlaybackUrl(video, targetTime);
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
    const externalSubtitleFiles = collectSubtitleTrackSources(video);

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
    controls.className = 'controls';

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
    volumeGroup.className = 'volume';

    const muteButton = document.createElement('button');
    muteButton.type = 'button';
    muteButton.textContent = '🔇';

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
    audioButton.textContent = 'Audio';

    const audioSelect = document.createElement('select');
    audioSelect.setAttribute('aria-label', 'Audio track');

    const subtitleTrigger = document.createElement('div');
    subtitleTrigger.className = 'selectTrigger';

    const subtitleButton = document.createElement('button');
    subtitleButton.type = 'button';
    subtitleButton.textContent = 'Subtitles';

    const subtitleSelect = document.createElement('select');
    subtitleSelect.setAttribute('aria-label', 'Subtitle track');

    const settingsButton = document.createElement('button');
    settingsButton.type = 'button';
    settingsButton.textContent = '⚙';
    settingsButton.className = 'settingsButton';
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
    settingsTitle.textContent = 'Settings';

    const settingsActions = document.createElement('div');
    settingsActions.className = 'settingsActions';

    const debugToggleButton = document.createElement('button');
    debugToggleButton.type = 'button';
    debugToggleButton.textContent = 'Debug';
    debugToggleButton.className = 'settingsToggle';
    debugToggleButton.setAttribute('aria-expanded', 'false');

    const settingsCloseButton = document.createElement('button');
    settingsCloseButton.type = 'button';
    settingsCloseButton.textContent = '✕';
    settingsCloseButton.className = 'settingsClose';
    settingsCloseButton.setAttribute('aria-label', 'Close player settings');

    settingsActions.append(debugToggleButton, settingsCloseButton);
    settingsHeader.append(settingsTitle, settingsActions);

    const settingsPlaceholder = document.createElement('div');
    settingsPlaceholder.className = 'settingsPlaceholder';

    const settingsPlaceholderTitle = document.createElement('h4');
    settingsPlaceholderTitle.textContent = 'Playback settings';

    const settingsPlaceholderText = document.createElement('p');
    settingsPlaceholderText.textContent = 'Native subtitles can be shifted to stay in sync after seeking.';

    const subtitleOffsetGroup = document.createElement('div');
    subtitleOffsetGroup.className = 'subtitleOffsetGroup';

    const subtitleOffsetLabel = document.createElement('label');
    subtitleOffsetLabel.textContent = 'Subtitle offset';

    const subtitleOffsetSlider = document.createElement('input');
    subtitleOffsetSlider.type = 'range';
    subtitleOffsetSlider.min = '-30';
    subtitleOffsetSlider.max = '30';
    subtitleOffsetSlider.step = '0.5';
    subtitleOffsetSlider.value = '0';

    const subtitleOffsetValue = document.createElement('span');
    subtitleOffsetValue.className = 'subtitleOffsetValue';
    subtitleOffsetValue.textContent = '0.0s';

    const subtitleOffsetReset = document.createElement('button');
    subtitleOffsetReset.type = 'button';
    subtitleOffsetReset.textContent = 'Reset';
    subtitleOffsetReset.className = 'settingsToggle';

    subtitleOffsetGroup.append(subtitleOffsetLabel, subtitleOffsetSlider, subtitleOffsetValue, subtitleOffsetReset);
    settingsPlaceholder.append(settingsPlaceholderTitle, settingsPlaceholderText, subtitleOffsetGroup);

    settingsPanelInner.append(settingsHeader, settingsPlaceholder);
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

    const seekBar = document.createElement('input');
    seekBar.id = 'seekBar';
    seekBar.type = 'range';
    seekBar.min = '0';
    seekBar.max = '100';
    seekBar.step = '0.05';
    seekBar.value = '0';

    controls.append(
      toggleButton,
      seekBack30Button,
      seekBack5Button,
      seekForward5Button,
      seekForward30Button,
      volumeGroup,
      audioTrigger,
      subtitleTrigger,
      timeDisplay,
      seekBar,
      endTimeDisplay,
    );

    if (!resolvedOptions.disableFullscreen) {
      controls.append(fullscreenButton);
    }
    controls.append(settingsButton);

    const parent = video.parentNode;
    parent.insertBefore(container, video);
    container.appendChild(video);
    container.appendChild(controls);
    container.appendChild(settingsPanel);
    container.appendChild(debugPanel);
    container.appendChild(errorDiv);

    const state = {
      container,
      controls,
      toggleButton,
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
      timeDisplay,
      currentTimeDisplay,
      totalTimeDisplay,
      endTimeDisplay,
      errorDiv,
      errorMessage,
      retryButton,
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
      loadedSeekWindows: [],
      subtitleOffsetSeconds: 0,
      subtitleOffsetSlider,
      subtitleOffsetValue,
    };
    playerStates.set(video, state);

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
    video.addEventListener('click', togglePlayback);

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
      updateTimeDisplay(video, state.totalDuration || video.duration, timeDisplay, seekBar.value);
    });

    volumeSlider.addEventListener('input', () => {
      setVideoVolume(video, volumeSlider.value);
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

    subtitleOffsetSlider.addEventListener('input', () => {
      setSubtitleOffset(video, subtitleOffsetSlider.value);
    });

    subtitleOffsetReset.addEventListener('click', () => {
      setSubtitleOffset(video, 0);
    });

    retryButton.addEventListener('click', async () => {
      await retryPlayback(video);
    });

    audioSelect.addEventListener('change', async () => {
      const selectedAudioStream = parseOptionalStreamIndex(audioSelect.value) ?? 0;
      const selectionResult = invokeSelectionHandler(state.options.onChooseAudio, video, {
        nextAudioStream: selectedAudioStream,
        selectedOption: state.availableAudioStreams[selectedAudioStream] || null,
      });
      const resolvedAudioStream = parseOptionalStreamIndex(selectionResult);
      await window.AllWebPlayer.setAudioStream(video, resolvedAudioStream ?? selectedAudioStream);
    });

    subtitleSelect.addEventListener('change', async () => {
      const selectedValue = subtitleSelect.value;
      if (!selectedValue) {
        invokeSelectionHandler(state.options.onSelectSubtitleTrack, video, {
          nextSubtitleStream: null,
          nextSubtitleFile: '',
          selectedOption: null,
        });
        await window.AllWebPlayer.setSubtitleFile(video, '');
        await window.AllWebPlayer.setSubtitleStream(video, null);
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
      }
    });

    video.addEventListener('loadstart', () => clearError(video));
    video.addEventListener('play', () => updatePlayPauseButton(video, toggleButton));
    video.addEventListener('pause', () => updatePlayPauseButton(video, toggleButton));
    video.addEventListener('volumechange', () => updateVolumeControls(video));
    video.addEventListener('loadedmetadata', () => {
      applySubtitleOffset(video);
    });
    video.addEventListener('seeked', () => {
      if (video.dataset.playbackMode === 'direct') {
        handleSeekLoadedFrame(video);
      }
    });
    video.addEventListener('error', async () => {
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
    video.addEventListener('canplay', () => {
      handleSeekLoadedFrame(video);
    });
    video.addEventListener('progress', () => {
      rememberLoadedSeekWindow(video);
    });
    video.addEventListener('timeupdate', () => {
      const totalDuration = state.totalDuration || video.duration;
      updateTimeDisplay(video, totalDuration, timeDisplay);
      updateSeekBar(video, seekBar, totalDuration);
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
    video.addEventListener('ended', () => {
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
        state.selectedAudioStream = choosePreferredAudioStream(state.availableAudioStreams, resolvedOptions.preferredAudioLanguage);
        if (state.selectedAudioStream > 0) {
          playbackInfo = await refreshPlaybackState(video, false) || playbackInfo;
        }
      } else {
        playbackInfo = await refreshPlaybackState(video, false) || playbackInfo;
      }

      video.dataset.playbackMode = playbackInfo.mode || 'transcode_full';
      syncNativeTextTracks(video);
      syncAudioSelect(video);
      syncSubtitleSelect(video);
      renderDebugInfo(video);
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

  window.AllWebPlayer = {
    defaults: defaultOptions,
    enhance: async (video, options = {}) => enhanceVideo(video, 0, options),
    init: initWebPlayers,
    initAll: (options = {}) => initWebPlayers('video.allWebPlayer', options),
    getState: (video) => playerStates.get(video) || null,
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
      return refreshPlaybackState(video, true);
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
      if (canUseNativeExternalSubtitles(video)) {
        return state;
      }
      return refreshPlaybackState(video, true);
    },
  };
})();
