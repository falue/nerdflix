// Video Player JavaScript - All video player related functionality

// Global player variable
let player = null;

// ===== SETTINGS FUNCTIONS =====

function getPlayerSettings() {
    const defaults = {
        shortSeek: 5,
        longSeek: 30,
        controlsHideDelay: 2500,
        stillsAutoAdvanceDelay: 2000,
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

// ===== VIDEO PLAYER INITIALIZATION =====

function initializeVideoPlayer() {
    if (document.getElementById('video-player') && typeof videojs !== 'undefined') {
        player = videojs('video-player');
        window.player = player;
        
        // Setup video-specific functionality
        if (typeof window.mediaLibrary !== 'undefined') {
            window.mediaLibrary.setupVideoJsTracking();
        }
        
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
        
        // Setup watched/watchlist buttons if media is present
        if (window.currentMediaId) {
            if (typeof initializeWatchButton !== 'undefined') {
                initializeWatchButton();
            }
            if (typeof initializeWatchlistButton !== 'undefined') {
                initializeWatchlistButton();
            }
        }
    }
}

// Export functions for global access
window.disableSubtitles = disableSubtitles;
window.enableSubtitle = enableSubtitle;
window.seekBy = seekBy;
window.cycleCaptions = cycleCaptions;
window.exitFullscreenIfNeeded = exitFullscreenIfNeeded;
window.initializeVideoPlayer = initializeVideoPlayer;
