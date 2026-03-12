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
    'toggle_settings': {value: 'Escape', modifiers: [], comment: 'Toggle settings menu'},
    
    // Video player shortcuts (only work when player exists)
    'seek_backward_short': {value: 'ArrowLeft', modifiers: [], comment: 'Seek backward (short)'},
    'seek_forward_short': {value: 'ArrowRight', modifiers: [], comment: 'Seek forward (short)'},
    'seek_backward_long': {value: 'ArrowUp', modifiers: [], comment: 'Seek backward (long)'},
    'seek_forward_long': {value: 'ArrowDown', modifiers: [], comment: 'Seek forward (long)'},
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
    return `${sortedModifiers.join('+')}+${key}`;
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

function seekBy(seconds) {
    if (typeof window.player !== 'undefined' && window.player) {
        const currentTime = window.player.currentTime();
        window.player.currentTime(currentTime + seconds);
    }
}

function cycleCaptions() {
    if (typeof window.player !== 'undefined' && window.player) {
        const tracks = window.player.textTracks();
        const enabledTracks = Array.from(tracks).filter(t => t.mode === 'showing');
        const disabledTracks = Array.from(tracks).filter(t => t.mode === 'disabled');
        
        if (enabledTracks.length > 0) {
            enabledTracks[0].mode = 'disabled';
            if (disabledTracks.length > 0) {
                disabledTracks[0].mode = 'showing';
            }
        } else if (disabledTracks.length > 0) {
            disabledTracks[0].mode = 'showing';
        }
    }
}

function toggleFullscreen() {
    if (typeof window.player !== 'undefined' && window.player) {
        try {
            if (window.player.isFullscreen && window.player.isFullscreen()) {
                window.player.exitFullscreen();
            } else {
                window.player.requestFullscreen();
            }
        } catch (e) {
            console.error('Fullscreen error:', e);
        }
    }
}

function togglePlayPause() {
    if (typeof window.player !== 'undefined' && window.player) {
        if (window.player.paused()) {
            window.player.play();
        } else {
            window.player.pause();
        }
    }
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
            actualKey = code;
        } else if (code === 'Enter') {
            actualKey = 'Enter';
        } else if (code === 'Escape') {
            actualKey = 'Escape';
        }
        
        // Create key string for lookup
        const keyString = createKeyString(actualKey, modifiers);
        
        // Get actions for this key combination
        const actions = keyLookup[keyString] || [];
        
        // Process each action for this key
        actions.forEach(action => {
            e.preventDefault();
            e.stopPropagation();
            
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
                    
                case 'toggle_settings':
                    if (typeof toggleSettings === 'function') {
                        toggleSettings();
                    }
                    break;
                
                // ===== VIDEO PLAYER ACTIONS =====
                case 'seek_backward_short':
                    if (typeof window.player !== 'undefined' && window.player) {
                        const settings = getPlayerSettings();
                        const shortSeek = settings ? settings.shortSeek : 5;
                        seekBy(-shortSeek);
                    }
                    break;
                    
                case 'seek_forward_short':
                    if (typeof window.player !== 'undefined' && window.player) {
                        const settings = getPlayerSettings();
                        const shortSeek = settings ? settings.shortSeek : 5;
                        seekBy(shortSeek);
                    }
                    break;
                    
                case 'seek_backward_long':
                    if (typeof window.player !== 'undefined' && window.player) {
                        const settings = getPlayerSettings();
                        const longSeek = settings ? settings.longSeek : 30;
                        seekBy(-longSeek);
                    }
                    break;
                    
                case 'seek_forward_long':
                    if (typeof window.player !== 'undefined' && window.player) {
                        const settings = getPlayerSettings();
                        const longSeek = settings ? settings.longSeek : 30;
                        seekBy(longSeek);
                    }
                    break;
                    
                case 'toggle_playpause':
                case 'toggle_playpause_alt':
                    if (typeof window.player !== 'undefined' && window.player) {
                        togglePlayPause();
                    }
                    break;
                    
                case 'toggle_fullscreen':
                    if (typeof window.player !== 'undefined' && window.player) {
                        toggleFullscreen();
                    }
                    break;
                    
                case 'cycle_captions':
                    if (typeof window.player !== 'undefined' && window.player) {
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
    console.log('🎹 Global keyboard controller initialized');
    console.log('📋 Current keymap:', keymap);
});

// Export functions for global access
window.setupGlobalKeyboardShortcuts = setupGlobalKeyboardShortcuts;
window.seekBy = seekBy;
window.cycleCaptions = cycleCaptions;
window.getKeymap = getKeymap;
window.saveKeymap = saveKeymap;
window.resetKeymap = resetKeymap;
window.defaultKeymap = defaultKeymap;
