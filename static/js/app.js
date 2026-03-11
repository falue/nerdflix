// Media Library App JavaScript - Consolidated functionality
// This file contains all shared JavaScript functionality across the application

// Global variables
let statusClient;
let currentMediaInfo = null;
let player = null;

// ===== SETTINGS & UI MANAGEMENT =====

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
        toggleBtn.textContent = '🎯 Toggle Keypress Debug';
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
        <div style="color: #007bff; font-weight: bold;">${timestamp} - Key: "${debugInfo.key}" (${debugInfo.code})</div>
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
        if (statusClient) {
            statusClient.sendCommand('regenerate');
        }
    }
}

function rescanLibrary() {
    toggleSettings();
    if (confirm('Rescan entire library? This may take a while.')) {
        if (statusClient) {
            statusClient.sendCommand('rescan');
        }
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

function generateThisMedia() {
    if (!currentMediaInfo) return;
    
    toggleSettings();
    if (statusClient) {
        statusClient.socket.emit('command', {
            command: 'generate_media',
            media_path: currentMediaInfo.path
        });
    }
}

function searchOnTmdb() {
    if (!currentMediaInfo) return;
    
    const url = `https://www.themoviedb.org/search/${currentMediaInfo.type == 'series' ? 'tv' : 'movie'}?query=${encodeURIComponent(currentMediaInfo.title).replace(/\s*\(\d{4}\)\s*$/, '').trim()}`;
    window.open(url, '_blank');
}

function showTmdbIdDialog() {
    if (!currentMediaInfo) return;
    
    toggleSettings();
    
    const currentTmdbId = prompt(
        `Enter TMDB ID for "${currentMediaInfo.title}":\n\nYou can enter:\n- A pure number (e.g., 1236153)\n- A TMDB URL (e.g., https://www.themoviedb.org/movie/1236153-mercy)`,
        ''
    );
    
    if (currentTmdbId !== null) {
        let tmdbId = currentTmdbId.trim();
        
        if (tmdbId.includes('themoviedb.org/')) {
            const match = tmdbId.match(/\/(\d+)(?:-[^\/]*)?(?:\/|$)/);
            if (match) {
                tmdbId = match[1];
            } else {
                alert('Invalid TMDB URL format');
                return;
            }
        }
        
        if (!/^\d+$/.test(tmdbId)) {
            alert('TMDB ID must be a valid number');
            return;
        }
        
        if (statusClient) {
            statusClient.socket.emit('command', {
                command: 'set_tmdb_id',
                media_path: currentMediaInfo.path,
                tmdb_id: parseInt(tmdbId)
            });
        }
    }
}

// ===== WEBSOCKET STATUS CLIENT =====

class StatusClient {
    constructor() {
        this.socket = io('http://localhost:5001');
        this.statusDot = document.getElementById('status-dot');
        this.statusText = document.getElementById('status-text');
        this.isConnected = false;
        this.lastStatus = null;
        this.setupEventHandlers();
    }
    
    setupEventHandlers() {
        this.socket.on('connect', () => {
            console.log('🔌 WebSocket connected');
            this.isConnected = true;
            this.updateStatus({status: 'connected', message: 'Connected'});
        });
        
        this.socket.on('disconnect', () => {
            console.log('❌ WebSocket disconnected');
            this.isConnected = false;
            this.updateStatus({status: 'disconnected', message: 'Disconnected from media library'});
        });
        
        this.socket.on('status', (data) => {
            console.log('📡 WebSocket status received:', data);
            const statusMessage = data.message || '';
            const statusType = data.status || '';
            this.updateStatus({status: statusType, message: statusMessage});
        });
        
        this.socket.on('error', (data) => {
            console.log('🚨 WebSocket error received:', data);
            this.updateStatus({status: 'error', message: data.message || 'Unknown error'});
        });
        
        this.socket.on('connect_error', (error) => {
            console.log('🚨 WebSocket connection error:', error);
            this.updateStatus({status: 'error', message: 'Connection failed'});
        });
    }
    
    startConnectionCheck() {
        setInterval(() => {
            if (!this.isConnected) {
                this.updateStatus({status: 'disconnected', message: 'Not connected'});
            }
        }, 5000);
    }
    
    updateStatus(data) {
        const status = data.status || 'idling';
        const message = data.message || '';
        
        if (this.statusDot) {
            this.statusDot.style.display = 'block';
            this.statusDot.className = 'status-dot';
            
            if (status === 'scanning') {
                this.statusDot.classList.add('scanning');
            } else if (status === 'generating') {
                this.statusDot.classList.add('generating');
            } else if (status === 'error') {
                this.statusDot.classList.add('error');
            } else if (status === 'disconnected') {
                this.statusDot.classList.add('error');
            } else if (status === 'connected' || status === 'idling') {
                this.statusDot.style.background = '#4ade80';
                this.statusDot.style.animation = 'pulse 2s infinite';
            }
        }
        
        if (this.statusText) {
            if (message) {
                this.statusText.textContent = message;
            } else if (status === 'connected') {
                this.statusText.textContent = 'Connected';
            } else if (status === 'disconnected') {
                this.statusText.textContent = 'Disconnected';
            } else if (status === 'idling') {
                this.statusText.textContent = 'Idling';
            } else {
                const statusStr = String(status);
                this.statusText.textContent = statusStr.charAt(0).toUpperCase() + statusStr.slice(1);
            }
        }
    }
    
    sendCommand(command) {
        if (this.isConnected) {
            console.log('📤 Sending WebSocket command:', command);
            this.socket.emit('command', {command: command});
        } else {
            console.error('❌ Cannot send command: WebSocket not connected');
        }
    }
}

// ===== VIDEO PLAYER FUNCTIONS =====

function disableSubtitles() {
    if (!player) return;
    const tracks = player.textTracks();
    for (let i = 0; i < tracks.length; i++) {
        tracks[i].mode = 'disabled';
    }
}

function enableSubtitle(subtitleFile, lang, label) {
    if (!player) return;
    disableSubtitles();
    const track = player.addRemoteTextTrack({
        kind: 'subtitles',
        src: subtitleFile,
        srclang: lang,
        label: label,
        mode: 'showing'
    });
    player.ready(() => {
        setTimeout(() => {
            const tracks = player.textTracks();
            for (let i = 0; i < tracks.length; i++) {
                if (tracks[i].language === lang || tracks[i].label === label) {
                    tracks[i].mode = 'showing';
                    break;
                }
            }
        }, 100);
    });
}

function seekBy(seconds) {
    if (!player) return;
    const currentTime = player.currentTime();
    player.currentTime(currentTime + seconds);
}

function isTypingContext(element) {
    const tagName = element.tagName.toLowerCase();
    return tagName === 'input' || tagName === 'textarea' || tagName === 'select' || 
           element.contentEditable === 'true' || element.isContentEditable;
}

function cycleCaptions() {
    if (!player) return;
    const tracks = player.textTracks();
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

function exitFullscreenIfNeeded() {
    if (document.fullscreenElement || document.webkitFullscreenElement || 
        document.mozFullScreenElement || document.msFullscreenElement) {
        if (document.exitFullscreen) {
            document.exitFullscreen();
        } else if (document.webkitExitFullscreen) {
            document.webkitExitFullscreen();
        } else if (document.mozCancelFullScreen) {
            document.mozCancelFullScreen();
        } else if (document.msExitFullscreen) {
            document.msExitFullscreen();
        }
    }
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

// ===== KEYBOARD SHORTCUTS =====

function setupVideoKeyboardShortcuts() {
    document.addEventListener('keydown', function(e) {
        if (!player) return;
        if (isTypingContext(e.target)) return;
        if (e.metaKey || e.ctrlKey || e.altKey) return;

        const key = e.key;
        if (key === 'ArrowLeft') {
            e.preventDefault();
            seekBy(-5);
        } else if (key === 'ArrowRight') {
            e.preventDefault();
            seekBy(5);
        } else if (key === 'ArrowUp') {
            e.preventDefault();
            seekBy(30);
        } else if (key === 'ArrowDown') {
            e.preventDefault();
            seekBy(-30);
        } else if (key === ' ' || key === 'Spacebar' || key === 'Enter') {
            e.preventDefault();
            if (player.paused()) player.play();
            else player.pause();
        } else if (key === 'f' || key === 'F') {
            e.preventDefault();
            try {
                if (player.isFullscreen && player.isFullscreen()) player.exitFullscreen();
                else player.requestFullscreen();
            } catch (e) {
                console.error('Fullscreen error:', e);
            }
        } else if (key === 'c' || key === 'C') {
            e.preventDefault();
            cycleCaptions();
        }
    });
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
    
    // Detect SmartTV and add class to body
    if (navigator.userAgent.toLowerCase().includes('smarttv')) {
        document.body.classList.add('smart-tv');
    }
    
    // Initialize video player if present
    if (document.getElementById('video-player') && typeof videojs !== 'undefined') {
        player = videojs('video-player');
        window.player = player;
        
        // Setup video-specific functionality
        initializeWatchButton();
        initializeWatchlistButton();
        setupVideoKeyboardShortcuts();
        
        // Setup error handling
        const errBox = document.getElementById('player-error');
        if (errBox) {
            player.on('error', function() {
                const e = player.error && player.error();
                const code = e && e.code ? e.code : '';
                errBox.style.display = 'block';
                errBox.textContent = `Cannot play this file in the browser${code ? ' (error ' + code + ')' : ''}. Try an MP4 source (H.264/AAC) or transcode this video.`;
            });
        }
        
        // Auto-load subtitles
        const preferred = ["de"].map(x => (x || '').toLowerCase());
        let selected = null;
        
        if (window.subtitleTracks) {
            for (const prefLang of preferred) {
                const match = window.subtitleTracks.find(track => 
                    (track.lang || '').toLowerCase() === prefLang || 
                    (track.label || '').toLowerCase().includes(prefLang)
                );
                if (match) {
                    selected = match;
                    break;
                }
            }
            
            if (!selected && window.subtitleTracks.length > 0) {
                selected = window.subtitleTracks[0];
            }
            
            if (selected) {
                enableSubtitle(selected.path, selected.lang || 'und', selected.label);
            }
        }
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
window.regenerateAll = regenerateAll;
window.rescanLibrary = rescanLibrary;
window.generateThisMedia = generateThisMedia;
window.searchOnTmdb = searchOnTmdb;
window.showTmdbIdDialog = showTmdbIdDialog;
window.disableSubtitles = disableSubtitles;
window.enableSubtitle = enableSubtitle;
window.seekBy = seekBy;
window.cycleCaptions = cycleCaptions;
window.toggleWatched = toggleWatched;
window.updateWatchButton = updateWatchButton;
window.initializeWatchButton = initializeWatchButton;
window.initializeWatchlistButton = initializeWatchlistButton;
