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
    
    // Video player shortcuts (only work when player exists)
    'seek_backward_short': {value: 'ArrowLeft', modifiers: [], comment: 'Seek backward (short)'},
    'seek_forward_short': {value: 'ArrowRight', modifiers: [], comment: 'Seek forward (short)'},
    'seek_backward_long': {value: 'ArrowLeft', modifiers: ['Alt'], comment: 'Seek backward (long)'},
    'seek_forward_long': {value: 'ArrowRight', modifiers: ['Alt'], comment: 'Seek forward (long)'},
    'toggle_playpause': {value: ' ', modifiers: [], comment: 'Toggle play/pause'},
    'toggle_playpause_alt': {value: 'Enter', modifiers: [], comment: 'Alt. toggle play/pause'},
    'toggle_fullscreen': {value: 'f', modifiers: [], comment: 'Toggle fullscreen'},
    'cycle_captions': {value: 'c', modifiers: [], comment: 'Cycle through captions'}
};

const playerActions = ['seek_backward_short', 'seek_forward_short', 'seek_backward_long', 'seek_forward_long', 'toggle_playpause', 'toggle_playpause_alt', 'toggle_fullscreen', 'cycle_captions'];

// ===== KEYMAP MANAGEMENT =====

function getKeymap() {
    const savedKeymap = localStorage.getItem('keymap');
    if (savedKeymap) {
        try {
            const customKeymap = JSON.parse(savedKeymap);
            return { ...defaultKeymap, ...customKeymap };
        } catch (e) {
            console.warn('Invalid keymap in localStorage, using defaults');
        }
    }
    return defaultKeymap;
}

function saveKeymap(keymap) {
    localStorage.setItem('keymap', JSON.stringify(keymap));
}

function resetKeymap() {
    localStorage.removeItem('keymap');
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
        longSeek: 30,
        controlsHideDelay: 2500,
        libraryName: 'MEDIA LIBRARY',
        tvDetection: 'smarttv'
    };
    
    const saved = localStorage.getItem('general_settings');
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

function seekBy(seconds) {
    const v = getPlayerElement();
    if (!v || !window.AllWebPlayer) return;
    window.AllWebPlayer.skipBy(v, seconds);
}

function cycleCaptions() {
    const v = getPlayerElement();
    if (!v || !window.AllWebPlayer) return;
    window.AllWebPlayer.cycleSubtitles(v);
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
        // Ignore if typing in input fields
        if (isTypingContext(e.target)) return;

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

        let videoCommands = [
            'seek_backward_short',
            'seek_forward_short',
            'seek_backward_long',
            'seek_forward_long',
            'toggle_playpause',
            'toggle_playpause_alt',
            'toggle_fullscreen',
            'cycle_captions'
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
                
                // ===== VIDEO PLAYER ACTIONS =====
                case 'seek_backward_short':
                    if (hasVideoPlayer) {
                        const settings = getPlayerSettings();
                        const shortSeek = settings ? settings.shortSeek : 5;
                        seekBy(-shortSeek);
                    }
                    break;
                    
                case 'seek_forward_short':
                    if (hasVideoPlayer) {
                        const settings = getPlayerSettings();
                        const shortSeek = settings ? settings.shortSeek : 5;
                        seekBy(shortSeek);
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
                        togglePlayPause();
                    }
                    break;
                    
                case 'toggle_fullscreen':
                    if (hasVideoPlayer) {
                        toggleFullscreen();
                    }
                    break;
                    
                case 'cycle_captions':
                    if (hasVideoPlayer) {
                        cycleCaptions();
                    }
                    break;
                    
                default:
                    console.warn('Unknown keyboard action:', action);
            }
        });
    });
}

// ===== INITIALIZATION =====

// Initialize keyboard shortcuts when DOM is ready
document.addEventListener('DOMContentLoaded', function() {
    setupGlobalKeyboardShortcuts();
    const keymap = getKeymap();
    // console.log('🎹 Global keyboard controller initialized');
    // console.log('📋 Current keymap:', keymap);
});

// Export functions for global access
window.setupGlobalKeyboardShortcuts = setupGlobalKeyboardShortcuts;
window.seekBy = seekBy;
window.cycleCaptions = cycleCaptions;
window.getKeymap = getKeymap;
window.saveKeymap = saveKeymap;
window.resetKeymap = resetKeymap;
window.defaultKeymap = defaultKeymap;
