// Global Keyboard Controller - Handles keyboard shortcuts on all pages

// ===== DEFAULT KEYBOARD MAPPINGS =====

const defaultKeymap = {
    // Global shortcuts (work on all pages)
    'test': {value: 'w', modifiers: [], comment: 'Test key - logs console message'},
    'navigate_library': {value: '1', modifiers: [], comment: 'Navigate to Library'},
    'navigate_movies': {value: '2', modifiers: [], comment: 'Navigate to Movies'},
    'navigate_series': {value: '3', modifiers: [], comment: 'Navigate to Series'},
    'navigate_recent': {value: '4', modifiers: [], comment: 'Navigate to Recent'},
    'navigate_watchlist': {value: '5', modifiers: [], comment: 'Navigate to Watchlist'},
    'navigate_settings': {value: 's', modifiers: [], comment: 'Navigate to Settings'},
    'activate_screensaver': {value: 'x', modifiers: [], comment: 'Activate the stills screensaver'},
    
    // Video player shortcuts (only work when player exists)
    'seek_backward_short': {value: 'ArrowLeft', modifiers: [], comment: 'Seek backward (short)'},
    'seek_forward_short': {value: 'ArrowRight', modifiers: [], comment: 'Seek forward (short)'},
    'seek_backward_long': {value: 'ArrowLeft', modifiers: ['Alt'], comment: 'Seek backward (long)'},
    'seek_forward_long': {value: 'ArrowRight', modifiers: ['Alt'], comment: 'Seek forward (long)'},
    'toggle_playpause': {value: ' ', modifiers: [], comment: 'Toggle play/pause'},
    'toggle_playpause_alt': {value: 'Enter', modifiers: [], comment: 'Alt. toggle play/pause'},
    'toggle_fullscreen': {value: 'f', modifiers: [], comment: 'Toggle fullscreen (TV: Info / Watch)'},
    'toggle_subtitles': {value: 'c', modifiers: [], comment: 'Toggle subtitles'},
    'save_still': {value: '0', modifiers: [], comment: 'Save still image'}
};

const playerActions = ['seek_backward_short', 'seek_forward_short', 'seek_backward_long', 'seek_forward_long', 'toggle_playpause', 'toggle_playpause_alt', 'toggle_fullscreen', 'toggle_subtitles', 'save_still'];

// ===== KEYMAP MANAGEMENT =====

function getKeymap() {
    const savedKeymap = UserSettings.getItem('keymap');
    if (savedKeymap) {
        try {
            const customKeymap = JSON.parse(savedKeymap);
            return { ...defaultKeymap, ...customKeymap };
        } catch (e) {
            console.warn('Invalid keymap, using defaults');
        }
    }
    return defaultKeymap;
}

function saveKeymap(keymap) {
    UserSettings.setItem('keymap', JSON.stringify(keymap));
}

function resetKeymap() {
    UserSettings.removeItem('keymap');
    console.log('Keymap reset to defaults');
}

// Create reverse lookup for efficient key handling
function createKeyLookup(keymap) {
    const lookup = {};
    Object.keys(keymap).forEach(action => {
        const keyData = keymap[action];
        const key = (keyData.value || '').toLowerCase();
        const modifiers = keyData.modifiers || [];
        
        // Create a unique key string that includes modifiers
        const keyString = createKeyString(key, modifiers);
        
        if (!lookup[keyString]) {
            lookup[keyString] = [];
        }
        lookup[keyString].push(action);
    });
    return lookup;
}

// Create unique string representation of key combination
function createKeyString(key, modifiers) {
    const sortedModifiers = [...modifiers].sort();
    if (sortedModifiers.length > 0) {
        return `${sortedModifiers.join('+')}+${key}`;  // Only add + if there are modifiers
    } else {
        return key;  // Return just the key without + prefix
    }
}

// ===== UTILITY FUNCTIONS =====

function isTypingContext(element) {
    const tagName = element.tagName.toLowerCase();
    return tagName === 'input' || tagName === 'textarea' || tagName === 'select' || 
           element.contentEditable === 'true' || element.isContentEditable;
}

function getPlayerSettings() {
    const defaults = {
        shortSeek: 5,
        seekToSpeech: true,
        longSeek: 30,
        controlsHideDelay: 2500,
        stillsAutoAdvanceDelay: 4500,
        enableScreensaver: true,
        screensaverDelay: 30,
        kenBurns: false,
        libraryName: 'MEDIA LIBRARY',
        tvDetection: 'smarttv'
    };
    
    const saved = window.UserSettings && window.UserSettings.isReady()
        ? window.UserSettings.getItem('general_settings')
        : null;
    if (saved) {
        try {
            return { ...defaults, ...JSON.parse(saved) };
        } catch (e) {
            console.warn('Invalid player settings, using defaults');
        }
    }
    return defaults;
}

// ===== VIDEO PLAYER SPECIFIC FUNCTIONS =====
// The new allWebPlayer exposes an API on `window.AllWebPlayer` that handles
// HLS bucket seeking, subtitle select sync, fullscreen class toggling, etc.
// All player actions MUST go through that API — bypassing it (e.g. writing to
// `video.currentTime` or `track.mode` directly) breaks transcoded playback and
// is overwritten by `syncNativeTextTracks`.
// We also publish the raw <video> element as `window.player` so legacy template
// code (`if (typeof player !== 'undefined') { player.play(); ... }`) keeps working.

function getPlayerElement() {
    const el = (window.AllWebPlayer && window.AllWebPlayer.getVideo && window.AllWebPlayer.getVideo())
        || document.querySelector('video.allWebPlayer');
    window.player = el || undefined;
    return el;
}

function getPlayerContainer(videoEl) {
    if (!videoEl) return null;
    return videoEl.closest('.allWebPlayer-container') || videoEl.parentElement;
}

function seekBy(seconds, toSpeech = false) {
    const v = getPlayerElement();
    if (!v || !window.AllWebPlayer) return;
    window.AllWebPlayer.skipBy(v, seconds, toSpeech);
}

function toggleCaptions() {
    const v = getPlayerElement();
    if (!v || !window.AllWebPlayer) return;
    window.AllWebPlayer.toggleSubtitles(v);
}

function toggleFullscreen() {
    const v = getPlayerElement();
    if (!v || !window.AllWebPlayer) return;
    window.AllWebPlayer.toggleFullscreen(v);
}

function togglePlayPause() {
    const v = getPlayerElement();
    if (!v || !window.AllWebPlayer) return;
    window.AllWebPlayer.togglePlayPause(v);
    // The container's keydown listener reveals the controls bar on any
    // keypress. For the play/pause toggle (whatever key the user mapped
    // it to) we don't want that flash, so hide them right after.
    if (window.AllWebPlayer.hideControls) {
        window.AllWebPlayer.hideControls(v);
    }
    window.AllWebPlayer.paused = v.paused;
}

// ===== NAVIGATION FUNCTIONS =====

function navigateToSection(section) {
    const baseUrl = window.location.origin;
    switch(section) {
        case 'library':
            window.location.href = `${baseUrl}/index.html`;
            break;
        case 'movies':
            window.location.href = `${baseUrl}/index.html?type=movie`;
            break;
        case 'series':
            window.location.href = `${baseUrl}/index.html?type=series`;
            break;
        case 'recent':
            window.location.href = `${baseUrl}/index.html?recent=1`;
            break;
        case 'watchlist':
            window.location.href = `${baseUrl}/index.html?watchlist=1`;
            break;
        case 'settings':
            window.location.href = `${baseUrl}/settings.html`;
            break;
    }
}

// ===== GLOBAL KEYBOARD HANDLER =====

function setupGlobalKeyboardShortcuts() {
    document.addEventListener('keydown', function(e) {
        // A dropdown keeps focus after use; space must still mean play/pause
        // instead of reopening it, so release the focus and carry on.
        if (e.target.tagName === 'SELECT' && e.code === 'Space') {
            e.target.blur();
        } else if (isTypingContext(e.target)) {
            // Ignore if typing in input fields
            return;
        }

        const code = e.code;
        const key = e.key;
        const keymap = getKeymap();
        const keyLookup = createKeyLookup(keymap);
        
        // Collect active modifiers
        const modifiers = [];
        if (e.ctrlKey) modifiers.push('Ctrl');
        if (e.altKey) modifiers.push('Alt');
        if (e.shiftKey) modifiers.push('Shift');
        if (e.metaKey) modifiers.push('Meta');
        
        // Get the actual key value (use code for consistency, fallback to key)
        let actualKey = key;
        if (code && code.startsWith('Key')) {
            actualKey = code.replace('Key', '').toLowerCase();
        } else if (code && code.startsWith('Digit')) {
            actualKey = code.replace('Digit', '');
        } else if (code === 'Space') {
            actualKey = ' ';
        } else if (code && code.startsWith('Arrow')) {
            actualKey = code.toLowerCase();
        } else if (code === 'Enter') {
            actualKey = 'enter';
        } else if (code === 'Escape') {
            actualKey = 'escape';
        }
        
        // Create key string for lookup
        const keyString = createKeyString(actualKey, modifiers);
        
        // Get actions for this key combination
        const actions = keyLookup[keyString] || [];

        // Refresh window.player to point at the current <video.allWebPlayer> element
        getPlayerElement();
        // Check if there is a videoplayer..
        let hasVideoPlayer = typeof window.player !== 'undefined' && window.player;
        // ..and is it in focus? (container, video, or any descendant holds focus)
        const playerContainer = hasVideoPlayer ? getPlayerContainer(window.player) : null;
        let isVideoPlayerFocused = hasVideoPlayer && (
            document.activeElement === window.player ||
            (playerContainer && (document.activeElement === playerContainer || playerContainer.contains(document.activeElement)))
        );
        // ..and is it currently playing video?
        let isVideoPlayerPlaying = hasVideoPlayer && !window.player.paused;
        // Has anything spatial navigation focus? or has user clicked anywhere?
        let nothingHasFocus = !document.activeElement || document.activeElement === document.body;

        // Commands that only make sense when the player is focused or
        // actively playing. `save_still` is intentionally NOT in this
        // list: it just asks the server for a frame at video.currentTime
        // and must work even while the video is paused, buffering, or
        // out of focus. `toggle_playpause`, `toggle_playpause_alt` and
        // `toggle_fullscreen` are also intentionally excluded — those
        // shortcuts must work no matter where focus currently lives, so
        // the user can pause / fullscreen the video while interacting
        // with anything else on the page.
        let videoCommands = [
            'seek_backward_short',
            'seek_forward_short',
            'seek_backward_long',
            'seek_forward_long',
            'toggle_subtitles',
        ];

        // While the video is playing (or focused+space to start), swallow keys
        // that would otherwise be hijacked by spatial navigation.
        // IMPORTANT: up/down are intentionally excluded so the user can always
        // navigate out of the player vertically, even during playback.
        // Left/right = seek, space/enter = play/pause, so those stay swallowed.
        if(
            hasVideoPlayer
            && (isVideoPlayerPlaying || (isVideoPlayerFocused && actualKey === ' '))
            && (actualKey === 'arrowleft' || actualKey === 'arrowright' || actualKey === ' ' || actualKey === 'enter')
        ) {
            // console.log("Prevent spatial nav to navigate when video is playing");
            e.preventDefault();
            e.stopPropagation();
        }

        // Up/down always yields to spatial navigation so focus can leave the
        // video container regardless of play state.
        if(actualKey === 'arrowup' || actualKey === 'arrowdown') {
            // console.log("up/down - commence with spatial navigation");
            return
        }

        // If nothing focusable is focused, space and enter should NOT trigger spatial but trigger video function
        if(nothingHasFocus && (actualKey === ' ' || actualKey === 'enter')) {
            // console.log("if nothing focusable is focused, space and enter triggers video functions");
            e.preventDefault();
            e.stopPropagation();
        } else if(!isVideoPlayerFocused && !isVideoPlayerPlaying && videoCommands.includes(actions[0])) {
            // If no video player present, and the function is only for video playback,
            // commence to use spatial navigation
            // console.log("Video not focused, not a video command and not playing - comence with only spatial navigation");
            return
        }

        // Process each action for this key
        actions.forEach(action => {
            switch(action) {
                // ===== GLOBAL ACTIONS =====
                case 'test':
                    console.log('🎯 Global keyboard controller is working! Key pressed:', keyString);
                    break;
                    
                case 'navigate_library':
                    navigateToSection('library');
                    break;
                    
                case 'navigate_movies':
                    navigateToSection('movies');
                    break;
                    
                case 'navigate_series':
                    navigateToSection('series');
                    break;
                    
                case 'navigate_recent':
                    navigateToSection('recent');
                    break;
                    
                case 'navigate_watchlist':
                    navigateToSection('watchlist');
                    break;
                    
                case 'navigate_settings':
                    navigateToSection('settings');
                    break;

                case 'activate_screensaver':
                    window.Screensaver.open();
                    break;
                
                // ===== VIDEO PLAYER ACTIONS =====
                case 'seek_backward_short':
                    if (hasVideoPlayer) {
                        const settings = getPlayerSettings();
                        seekBy(-settings.shortSeek, settings.seekToSpeech);
                    }
                    break;
                    
                case 'seek_forward_short':
                    if (hasVideoPlayer) {
                        const settings = getPlayerSettings();
                        seekBy(settings.shortSeek, settings.seekToSpeech);
                    }
                    break;
                    
                case 'seek_backward_long':
                    if (hasVideoPlayer) {
                        const settings = getPlayerSettings();
                        const longSeek = settings ? settings.longSeek : 30;
                        seekBy(-longSeek);
                    }
                    break;
                    
                case 'seek_forward_long':
                    if (hasVideoPlayer) {
                        const settings = getPlayerSettings();
                        const longSeek = settings ? settings.longSeek : 30;
                        seekBy(longSeek);
                    }
                    break;
                    
                case 'toggle_playpause':
                case 'toggle_playpause_alt':
                    if (hasVideoPlayer) {
                        // While paused, a focused non-player element owns
                        // space/enter: spatial-nav activates it (open an
                        // episode link, click a media item, ...) instead of
                        // us starting playback behind the user's back.
                        if (!isVideoPlayerPlaying && !isVideoPlayerFocused && !nothingHasFocus) break;
                        // Prevent the key from also activating whatever
                        // happens to be focused (e.g. space clicking a
                        // focused button) so play/pause is the only
                        // effect, regardless of focus.
                        e.preventDefault();
                        e.stopPropagation();
                        togglePlayPause();
                    }
                    break;
                    
                case 'toggle_fullscreen':
                    // TV mode fills the screen already (browser fullscreen would sit on
                    // top of Info): on a title page the key switches Watch / Info instead
                    if (window.TvMode.on) {
                        if (document.getElementById('tv-play-button')) {
                            e.preventDefault();
                            e.stopPropagation();
                            window.TvMode.toggleWatch();
                        }
                    } else if (hasVideoPlayer) {
                        e.preventDefault();
                        e.stopPropagation();
                        toggleFullscreen();
                    }
                    break;
                    
                case 'toggle_subtitles':
                    if (hasVideoPlayer) {
                        toggleCaptions();
                    }
                    break;

                case 'save_still':
                    if (hasVideoPlayer) {
                        saveStillFromPlayer();
                    }
                    break;
                    
                default:
                    console.warn('Unknown keyboard action:', action);
            }
        });
    });
}

// ===== SAVE STILL =====

const _saveStill = {
    timer: null,
    pressCount: 0,
    indicator: null,
    fadeTimer: null,
};

function _getTranscodeBase() {
    return window.TRANSCODE_SERVER_URL || `http://${window.location.hostname}:9090`;
}

function _videoPathFromSrc(video) {
    const sourceSrc = video.querySelector('source')?.getAttribute('src') || '';
    const src = video.getAttribute('src') || video.currentSrc || sourceSrc;
    if (!src) return '';
    try {
        const url = new URL(src, window.location.href);
        return url.pathname.replace(/^\//, '').replace(/^media\//, '').split('?')[0];
    } catch (e) {
        return src.replace(/^\//, '').replace(/^media\//, '').split('?')[0];
    }
}

function _ensureStillIndicator(video) {
    if (_saveStill.indicator && document.body.contains(_saveStill.indicator)) {
        return _saveStill.indicator;
    }
    const parent = (video && (video.closest('.allWebPlayer-container') || video.parentElement)) || document.body;
    const dot = document.createElement('div');
    dot.className = 'still-save-indicator';
    parent.appendChild(dot);
    _saveStill.indicator = dot;
    return dot;
}

function _pulseStillIndicator(video) {
    const dot = _ensureStillIndicator(video);
    if (_saveStill.fadeTimer) {
        clearTimeout(_saveStill.fadeTimer);
        _saveStill.fadeTimer = null;
    }
    _saveStill.pressCount += 1;
    dot.classList.remove('is-failed');
    dot.classList.add('is-visible');

    if (_saveStill.pressCount <= 1) {
        // First press in this debounce window: show green (base color) —
        // the user didn't spam, so optimistically show "will save".
        dot.classList.remove('is-pulsing');
    } else {
        // Subsequent presses within the 200ms window: turn red, and each
        // extra press increases alpha toward 1.0 via --press-level.
        const level = Math.min(0.2 + (_saveStill.pressCount - 1) * 0.2, 1.0);
        dot.style.setProperty('--press-level', String(level));
        dot.classList.add('is-pulsing');
    }
}

function _finalizeStillIndicator(statusClass) {
    const dot = _saveStill.indicator;
    if (!dot) return;
    dot.classList.remove('is-pulsing');
    if (statusClass) dot.classList.add(statusClass);
    // Trigger fade-out (the 0.5s opacity transition defined in CSS).
    requestAnimationFrame(() => {
        dot.classList.remove('is-visible');
    });
    if (_saveStill.fadeTimer) clearTimeout(_saveStill.fadeTimer);
    _saveStill.fadeTimer = setTimeout(() => {
        dot.classList.remove('is-failed');
        dot.style.removeProperty('--press-level');
    }, 600);
}

function _markStillIndicatorSaved() { _finalizeStillIndicator(null); }
function _markStillIndicatorFailed() { _finalizeStillIndicator('is-failed'); }

function _getAbsolutePlayerTime(video) {
    // In HLS / transcoded mode, video.currentTime is relative to the current
    // segment bucket. The absolute time in the source file is
    // segmentStartTime + video.currentTime. For 'direct' playback the offset
    // is 0.
    const localCurrent = Number.isFinite(video.currentTime) ? video.currentTime : 0;
    const state = (window.AllWebPlayer && typeof window.AllWebPlayer.getState === 'function')
        ? window.AllWebPlayer.getState(video)
        : null;
    if (!state) return localCurrent;
    if (video.dataset && video.dataset.playbackMode === 'direct') return localCurrent;
    const base = Number.isFinite(state.segmentStartTime) ? state.segmentStartTime : 0;
    return base + localCurrent;
}

function saveStillFromPlayer() {
    const video = window.player;
    if (!video) return;

    // Feature is opt-in per player via AllWebPlayer init options.
    const state = (window.AllWebPlayer && typeof window.AllWebPlayer.getState === 'function')
        ? window.AllWebPlayer.getState(video)
        : null;
    const options = (state && state.options) || null;
    if (!options || !options.enableSaveStill) return;
    if (!options.saveStillFolder) {
        console.error('save-still: saveStillFolder is not set on this player; refusing to save.');
        return;
    }

    const videoPath = video.dataset.videoPath || _videoPathFromSrc(video);
    if (!videoPath) return;

    // Block capture while the player is not ready: during a seek /
    // segment swap `video.currentTime` and `segmentStartTime` are
    // temporarily out of sync and the resulting absolute time lands at
    // the wrong spot (usually the start of the new chunk). We treat the
    // player as "loading" if ANY of these hold:
    //   - AllWebPlayer is mid-attach (isAttachingPlayback)
    //   - a seek is still pending (pendingSeekContext present)
    //   - the native <video> reports it's seeking
    //   - readyState < HAVE_FUTURE_DATA (3): not enough decoded data to
    //     guarantee the current frame matches currentTime
    const notReady = !!(
        (state && (state.isAttachingPlayback || state.pendingSeekContext))
        || video.seeking
        || (Number.isFinite(video.readyState) && video.readyState < 3)
    );
    if (notReady) {
        console.warn('save-still: player is loading, ignoring capture', {
            isAttachingPlayback: state && state.isAttachingPlayback,
            pendingSeekContext: state && state.pendingSeekContext,
            seeking: video.seeking,
            readyState: video.readyState,
        });
        _pulseStillIndicator(video);
        _markStillIndicatorFailed();
        return;
    }

    const seekTime = _getAbsolutePlayerTime(video);
    const username = options.saveStillFolder;

    _pulseStillIndicator(video);

    if (_saveStill.timer) {
        clearTimeout(_saveStill.timer);
        _saveStill.timer = null;
    }

    // Debounce: only save the latest press after 200ms of inactivity. The
    // captured seekTime is the moment of THIS press, so even though we wait
    // 200ms, the still corresponds to when the user hit the key.
    _saveStill.timer = setTimeout(async () => {
        _saveStill.timer = null;
        _saveStill.pressCount = 0;

        const url = `${_getTranscodeBase()}/save-still/${videoPath}?t=${encodeURIComponent(seekTime)}&username=${encodeURIComponent(username)}`;
        console.log('[save-still] POST', url);

        try {
            const res = await fetch(url, { method: 'POST' });
            if (!res.ok) {
                console.warn('save-still failed', res.status);
                _markStillIndicatorFailed();
                return;
            }
            let body = null;
            try { body = await res.json(); } catch (_) { body = null; }
            _markStillIndicatorSaved();

            // Build a viewable URL (served by Caddy at :8080 off the
            // workspace root). body.path is like "user/<folder>/stills/<file>".
            const savedRelativePath = body && body.path ? body.path : '';
            const viewUrl = savedRelativePath
                ? `${window.location.origin}/${savedRelativePath.split('/').map(encodeURIComponent).join('/')}`
                : '';

            if (typeof options.onSaveStill === 'function') {
                try {
                    options.onSaveStill({
                        video,
                        videoPath,
                        seekTime,
                        username,
                        filename: body && body.filename ? body.filename : '',
                        relativePath: savedRelativePath,
                        url: viewUrl,
                        pageUrl: window.location.href,
                        response: body,
                    });
                } catch (cbErr) {
                    console.warn('onSaveStill callback threw', cbErr);
                }
            }
        } catch (e) {
            console.warn('save-still error', e);
            _markStillIndicatorFailed();
        }
    }, 200);
}

// ===== SCREENSAVER AUTO-ACTIVATION =====
// After `screensaverDelay` seconds of no user interaction (and no video
// playing), lay the stills screensaver over the page. Disabled while it is
// already open, while a video is actively playing, or when
// `enableScreensaver` is false in settings.
function setupScreensaverIdleTrigger() {
    let idleTimer = null;

    function shouldArm() {
        if (window.Screensaver.isOpen()) return false;
        const settings = getPlayerSettings();
        if (!settings || settings.enableScreensaver === false) return false;
        const delay = Number(settings.screensaverDelay);
        if (!Number.isFinite(delay) || delay <= 0) return false;
        // Don't interrupt active playback or when in fullscreen
        const v = (typeof window.AllWebPlayer !== 'undefined') ? window.AllWebPlayer : null;
        if (v && (!v.paused || v.fullscreen)) return false;
        return true;
    }

    function arm() {
        if (idleTimer) clearTimeout(idleTimer);
        if (!shouldArm()) return;
        const settings = getPlayerSettings();
        const delayMs = Math.max(1, Number(settings.screensaverDelay) || 30) * 1000;
        idleTimer = setTimeout(() => {
            // Re-check at fire time (settings or playback state may have changed).
            if (!shouldArm()) { arm(); return; }
            window.Screensaver.open();
        }, delayMs);
    }

    ['mousemove', 'mousedown', 'keydown', 'touchstart', 'wheel'].forEach((evt) => {
        document.addEventListener(evt, arm, { passive: true });
    });
    // Re-arm when playback state changes (pausing should start the timer,
    // playing should cancel it until pause).
    document.addEventListener('play', arm, true);
    document.addEventListener('pause', arm, true);

    arm();
}

// ===== INITIALIZATION =====

// Initialize keyboard shortcuts when DOM is ready
document.addEventListener('DOMContentLoaded', function() {
    setupGlobalKeyboardShortcuts();
    setupScreensaverIdleTrigger();
    const keymap = getKeymap();
    // console.log('🎹 Global keyboard controller initialized');
    // console.log('📋 Current keymap:', keymap);
});

// Export functions for global access
window.setupGlobalKeyboardShortcuts = setupGlobalKeyboardShortcuts;
window.seekBy = seekBy;
window.toggleCaptions = toggleCaptions;
window.getKeymap = getKeymap;
window.saveKeymap = saveKeymap;
window.resetKeymap = resetKeymap;
window.defaultKeymap = defaultKeymap;
window.saveStillFromPlayer = saveStillFromPlayer;
