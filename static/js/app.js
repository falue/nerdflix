// Media Library App JavaScript - Consolidated functionality
// This file contains all shared JavaScript functionality across the application

// Global variables
let currentMediaInfo = null;

// ===== SETTINGS & UI MANAGEMENT =====

function getPlayerSettings() {
    const defaults = {
        shortSeek: 5,
        longSeek: 30,
        libraryName: 'MEDIA LIBRARY',
        tvDetection: 'smarttv'
    };
    
    const saved = localStorage.getItem('player_settings');
    if (saved) {
        try {
            return { ...defaults, ...JSON.parse(saved) };
        } catch (e) {
            console.warn('Invalid player settings, using defaults');
        }
    }
    return defaults;
}

function toggleSettings() {
    const popover = document.getElementById('settings-popover');
    if (popover) {
        popover.classList.toggle('show');
    }
}

function toggleKeypressDebug() {
    const popover = document.getElementById('keypress-debug-popover');
    const toggleBtn = document.getElementById('debug-toggle-btn');
    
    if (!popover || !toggleBtn) return;
    
    if (popover.style.display === 'block') {
        popover.style.display = 'none';
        toggleBtn.textContent = '🎯 Show Keypress Debug';
        document.removeEventListener('keydown', handleKeypress);
    } else {
        popover.style.display = 'block';
        toggleBtn.textContent = '🎯 Hide Keypress Debug';
        
        // Display user agent
        const userAgentDisplay = document.getElementById('user-agent-display');
        if (userAgentDisplay) {
            userAgentDisplay.textContent = navigator.userAgent;
        }
        
        document.addEventListener('keydown', handleKeypress);
        
        // Clear the log when opening
        const log = document.getElementById('keypress-log');
        if (log) {
            log.innerHTML = '<div style="color: #666; font-style: italic;">Press any key to see debug info...</div>';
        }
    }
}

function handleKeypress(event) {
    const log = document.getElementById('keypress-log');
    if (!log) return;
    
    const timestamp = new Date().toLocaleTimeString();
    
    const debugInfo = {
        key: event.key,
        keyCode: event.keyCode,
        code: event.code,
        location: event.location,
        ctrlKey: event.ctrlKey,
        shiftKey: event.shiftKey,
        altKey: event.altKey,
        metaKey: event.metaKey,
        repeat: event.repeat,
        timestamp: timestamp
    };
    
    const logEntry = document.createElement('div');
    logEntry.style.cssText = 'margin-bottom: 8px; padding: 6px; background: rgba(255,255,255,0.05); border-radius: 4px; font-family: monospace; font-size: 11px; color: #fff; border-left: 3px solid #007bff;';
    logEntry.innerHTML = `
        <div style="color: #007bff;">${timestamp} - Key: "${debugInfo.key}" (${debugInfo.code})</div>
        <div style="color: #ccc; font-size: 10px;">
            keyCode: ${debugInfo.keyCode} | location: ${debugInfo.location} | 
            ctrl: ${debugInfo.ctrlKey} | shift: ${debugInfo.shiftKey} | 
            alt: ${debugInfo.altKey} | meta: ${debugInfo.metaKey} | 
            repeat: ${debugInfo.repeat}
        </div>
    `;
    
    if (log.children.length > 10) {
        log.removeChild(log.lastChild);
    }
    
    log.insertBefore(logEntry, log.firstChild);
    
    const placeholder = log.querySelector('[style*="font-style: italic"]');
    if (placeholder) {
        placeholder.remove();
    }
}

function setupClickOutsideHandler() {
    document.addEventListener('click', (e) => {
        const settingsContainer = document.querySelector('.settings-container');
        if (settingsContainer && !settingsContainer.contains(e.target)) {
            const popover = document.getElementById('settings-popover');
            if (popover) {
                popover.classList.remove('show');
            }
        }
    });
}

// ===== SYSTEM FUNCTIONS =====

function rebootSystem() {
    if (confirm('Are you sure you want to reboot the system? This will stop and restart all services.')) {
        fetch('/api/reboot', {method: 'POST'})
            .then(response => response.json())
            .then(data => {
                console.log('Reboot initiated:', data);
                if (window.statusClient) {
                    window.statusClient.updateStatus({status: 'scanning', message: 'System rebooting...'});
                }
                setTimeout(() => {
                    window.location.reload();
                }, 5000);
            })
            .catch(error => {
                console.error('Reboot failed:', error);
                alert('Reboot failed. Please run ./stop.sh && ./start.sh manually.');
            });
    }
    toggleSettings();
}

function regenerateAll() {
    toggleSettings();
    if (confirm('Generate entire library? This may take a while.')) {
    }
}

function rescanLibrary() {
    toggleSettings();
    if (confirm('Rescan entire library? This may take a while.')) {
    }
}

// ===== MEDIA DETECTION & ACTIONS =====

function detectCurrentMedia() {
    const path = window.location.pathname;
    const mediaActions = document.getElementById('media-actions');
    
    if (path.includes('/media/movies/') || path.includes('/media/series/')) {
        let mediaTitle = null;
        
        if (path.includes('/media/')) {
            const pathParts = path.split('/');
            const lastPart = pathParts[pathParts.length - 1];
            if (lastPart === 'index.html' || pathParts[pathParts.length - 2]) {
                const folderName = pathParts[pathParts.length - 2];
                mediaTitle = decodeURIComponent(folderName);
            }
        }
        
        if (mediaTitle && mediaActions) {
            currentMediaInfo = {
                title: mediaTitle,
                path: path,
                type: path.includes('/series/') ? 'series' : 'movie'
            };
            mediaActions.style.display = 'block';
        } else if (mediaActions) {
            mediaActions.style.display = 'none';
            currentMediaInfo = null;
        }
    } else if (mediaActions) {
        mediaActions.style.display = 'none';
        currentMediaInfo = null;
    }
}

function searchOnTmdb() {
    if (!currentMediaInfo) return;
    
    const url = `https://www.themoviedb.org/search/${currentMediaInfo.type == 'series' ? 'tv' : 'movie'}?query=${encodeURIComponent(currentMediaInfo.title).replace(/\s*\(\d{4}\)\s*$/, '').trim()}`;
    window.open(url, '_blank');
}

// ===== WATCHED & WATCHLIST FUNCTIONS =====

function toggleWatched() {
    if (!window.currentMediaId) return;
    
    const progressData = JSON.parse(localStorage.getItem('media_progress') || '{}');
    const currentProgress = progressData[window.currentMediaId];
    const isCurrentlyWatched = currentProgress && currentProgress.watched;
    
    if (isCurrentlyWatched) {
        progressData[window.currentMediaId] = {
            percentage: 0,
            timeWatched: 0,
            watched: false,
            lastUpdated: new Date().toISOString()
        };
        localStorage.setItem('media_progress', JSON.stringify(progressData));
        showNotification('Marked as unwatched');
        updateWatchButton(false);
    } else {
        if (typeof window.mediaLibrary !== 'undefined') {
            window.mediaLibrary.markAsWatched(window.currentMediaId);
        }
        updateWatchButton(true);
    }
}

function updateWatchButton(isWatched) {
    const watchButton = document.getElementById('watch-button');
    if (watchButton) {
        if (isWatched) {
            watchButton.textContent = 'Mark as Unwatched';
            watchButton.style.background = '#f44336';
        } else {
            watchButton.textContent = 'Mark as Watched';
            watchButton.style.background = '#2196F3';
        }
    }
}

function initializeWatchButton() {
    if (!window.currentMediaId) return;
    
    const progressData = JSON.parse(localStorage.getItem('media_progress') || '{}');
    const progress = progressData[window.currentMediaId];
    const isWatched = progress && progress.watched;
    
    updateWatchButton(isWatched);
}

function initializeWatchlistButton() {
    if (!window.currentMediaId) return;
    
    const watchlistData = JSON.parse(localStorage.getItem('media_watchlist') || '{}');
    const isInWatchlist = watchlistData[window.currentMediaId] === true;
    
    const watchlistBtn = document.getElementById('watchlist-button');
    if (watchlistBtn) {
        if (isInWatchlist) {
            watchlistBtn.textContent = 'Remove from Watchlist';
            watchlistBtn.style.background = '#f44336';
        } else {
            watchlistBtn.textContent = 'Add to Watchlist';
            watchlistBtn.style.background = '#2196F3';
        }
    }
}


// ===== MOBILE NAVIGATION =====

function setupMobileNavigation() {
    const mobileNav = document.querySelector('.mobile-nav');
    if (!mobileNav) return;
    
    const currentPath = window.location.pathname + window.location.search;
    const options = mobileNav.querySelectorAll('option');
    
    options.forEach(option => {
        if (option.value && currentPath.includes(option.value.split('?')[0])) {
            if (currentPath === option.value || 
                (option.value.includes('?') && currentPath.includes(option.value))) {
                option.selected = true;
                return;
            }
        }
    });
}

// ===== STICKY LETTERS NAVIGATION =====

function setupStickyLetters() {
    const lettersContainer = document.querySelector('.filters.letters');
    if (!lettersContainer) return;
    
    let originalHeight = 0;
    let isSticky = false;
    
    function updateStickyLetters() {
        const currentScrollY = window.scrollY;
        const searchSection = document.querySelector('.search-section');
        
        if (!originalHeight) {
            originalHeight = lettersContainer.offsetHeight;
        }
        
        // Show sticky letters when scrolled past the search section
        if (currentScrollY > 200) {
            if (!isSticky) {
                isSticky = true;
                lettersContainer.classList.add('sticky-vertical');
                // Create a spacer to maintain layout
                const spacer = document.createElement('div');
                spacer.style.height = originalHeight + 'px';
                spacer.className = 'letters-spacer';
                lettersContainer.parentNode.insertBefore(spacer, lettersContainer.nextSibling);
            }
        } else {
            if (isSticky) {
                isSticky = false;
                lettersContainer.classList.remove('sticky-vertical');
                // Remove the spacer
                const spacer = document.querySelector('.letters-spacer');
                if (spacer) spacer.remove();
            }
        }
    }
    
    // Throttle scroll events
    let ticking = false;
    function requestTick() {
        if (!ticking) {
            window.requestAnimationFrame(updateStickyLetters);
            ticking = true;
            setTimeout(() => { ticking = false; }, 100);
        }
    }
    
    window.addEventListener('scroll', requestTick);
    updateStickyLetters(); // Initial check
}

// ===== INITIALIZATION =====

function initializeApp() {
    // Initialize status client
    if (typeof io !== 'undefined') {
        statusClient = new StatusClient();
        window.statusClient = statusClient;
    }
    
    // Setup UI components
    detectCurrentMedia();
    setupClickOutsideHandler();
    setupMobileNavigation();
    setupStickyLetters();
    
    // Detect TV based on user settings
    const settings = getPlayerSettings();
    const tvDetectionString = settings ? settings.tvDetection : 'smarttv';
    if (navigator.userAgent.toLowerCase().includes(tvDetectionString.toLowerCase())) {
        document.body.classList.add('smart-tv');
    }
    
    // Initialize video player if present
    if (typeof initializeVideoPlayer !== 'undefined') {
        initializeVideoPlayer();
    }
}

// Initialize when DOM is ready
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initializeApp);
} else {
    initializeApp();
}

// Make functions globally available for onclick handlers
window.toggleSettings = toggleSettings;
window.toggleKeypressDebug = toggleKeypressDebug;
window.rebootSystem = rebootSystem;
window.searchOnTmdb = searchOnTmdb;
window.toggleWatched = toggleWatched;
window.updateWatchButton = updateWatchButton;
window.initializeWatchButton = initializeWatchButton;
window.initializeWatchlistButton = initializeWatchlistButton;
window.getPlayerSettings = getPlayerSettings;
