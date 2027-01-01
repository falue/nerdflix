// Media Library App JavaScript - UI and App-specific functionality
// This file contains UI settings, navigation, and app-specific features
// Core media library functionality is in core.js

// ===== SETTINGS & UI MANAGEMENT =====

function getPlayerSettings() {
    const defaults = {
        shortSeek: 5,
        seekToSpeech: true,
        longSeek: 30,
        controlsHideDelay: 1500,
        skipIntroButton: true,
        autoSkipIntros: false,      // except on the first episode of a season
        creditsAction: 'none',      // none | controls | next | auto (next episode after a countdown)
        creditsCountdown: 10,       // s, for creditsAction 'auto'
        creditsDelay: 3,            // s after the credits start before creditsAction
        stillsAutoAdvanceDelay: 4500,
        enableScreensaver: false,
        screensaverDelay: 30,
        screensaverType: 'fireplace', // fireplace | stills (if there are any) | art
        kenBurns: false,
        libraryName: 'MEDIA LIBRARY',
        tvDetection: 'smarttv',
        displaySimilar: true,
        blurSpoilers: true,
        preferOriginalLanguage: true,
        libraryView: false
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

function toggleSettings() {
    const popover = document.getElementById('settings-popover');
    if (popover) {
        const isClosing = popover.classList.contains('show');
        popover.classList.toggle('show');
        
        // If closing settings, return focus to main content
        if (isClosing && window.SpatialNavigation && !matchMedia('(pointer: coarse)').matches) {
            // Force focus to first media item to escape settings section
            setTimeout(() => {
                const firstMediaItem = document.querySelector('.media-item');
                if (firstMediaItem) {
                    firstMediaItem.focus();
                }
            }, 100); // Small delay to ensure DOM is ready
        }
    }
}

function updateTvModeButton() {
    const btn = document.getElementById('tv-mode-toggle-btn');
    if (!btn) return;
    btn.textContent = document.body.classList.contains('smart-tv')
        ? 'Disable TV Mode'
        : 'Enable TV Mode';
}

// A manual choice is kept per device and wins over the user agent detection
const TV_MODE_KEY = 'nerdflix:tvMode';

function toggleTvMode() {
    localStorage.setItem(TV_MODE_KEY, document.body.classList.toggle('smart-tv') ? '1' : '0');
    updateTvModeButton();
}

function updateLibraryViewButton() {
    const btn = document.getElementById('library-view-toggle-btn');
    if (!btn) return;
    const settings = getPlayerSettings();
    btn.textContent = settings.libraryView ? 'Normal View' : 'Shelf View';
}

function toggleLibraryView() {
    const settings = getPlayerSettings();
    settings.libraryView = !settings.libraryView;
    UserSettings.setItem('general_settings', JSON.stringify(settings));
    const grid = document.querySelector('.media-grid');
    if (grid) grid.classList.toggle('library-view', settings.libraryView);
    updateLibraryViewButton();
}

function isConsoleDebugEnabled() {
    try { return localStorage.getItem('nerdflixDebug') === '1'; } catch (e) { return false; }
}

function updateConsoleDebugButton() {
    const btn = document.getElementById('console-debug-toggle-btn');
    if (!btn) return;
    btn.textContent = isConsoleDebugEnabled() ? 'Disable On-Screen Console' : 'Enable On-Screen Console';
}

function toggleConsoleDebug() {
    try {
        if (isConsoleDebugEnabled()) {
            localStorage.removeItem('nerdflixDebug');
        } else {
            localStorage.setItem('nerdflixDebug', '1');
        }
    } catch (e) {}
    // The overlay attaches at <head> load time, so reload to (de)activate it.
    window.location.reload();
}

function toggleKeypressDebug() {
    const popover = document.getElementById('keypress-debug-popover');
    const toggleBtn = document.getElementById('debug-toggle-btn');
    
    if (!popover || !toggleBtn) return;
    
    if (popover.style.display === 'block') {
        popover.style.display = 'none';
        toggleBtn.textContent = 'Show Keypress Debug';
        document.removeEventListener('keydown', handleKeypress);
    } else {
        popover.style.display = 'block';
        toggleBtn.textContent = 'Hide Keypress Debug';
        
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
    if (!confirm('Are you sure you want to reboot the system? This will stop and restart all services.')) return;
    fetch('/api/reboot', {method: 'POST'})
        .then((res) => { if (!res.ok) throw new Error(`HTTP ${res.status}`); })
        .then(() => waitForRestart('Rebooting…'))
        .catch(() => alert('Reboot failed. Please stop and start Nerdflix by hand.'));
}

// Blocks the page until the services went down and answer again, then reloads it
function waitForRestart(message) {
    document.querySelectorAll('video').forEach((video) => video.pause());
    const overlay = document.createElement('dialog');
    overlay.className = 'restart-overlay';
    overlay.innerHTML = '<div class="restart-logo"></div><p></p>';
    const text = overlay.querySelector('p');
    text.textContent = message;
    document.body.append(overlay);
    overlay.showModal();
    // No shortcuts, and Esc must not close it
    window.addEventListener('keydown', (e) => {
        e.stopImmediatePropagation();
        if (e.key === 'Escape') e.preventDefault();
    }, true);

    let down = false;
    setTimeout(() => { text.textContent = 'This takes longer than usual, still waiting…'; }, 60000);
    (async function check() {
        const up = await fetch('/api/build-status', {cache: 'no-store'}).then((res) => res.ok, () => false);
        if (up && down) {
            location.reload();
            return;
        }
        down ||= !up;
        setTimeout(check, 1000);
    })();
}

function shutdownSystem() {
    showNotification('Initiating system shutdown...', 'warning');
    fetch('/api/shutdown', {method: 'POST'})
        .then(response => response.json())
        .then(data => {
            console.log('Shutdown initiated:', data);
            showNotification('System shutting down...', 'warning');
            
            if (statusClient) {
                statusClient.updateStatus({status: 'shutting', message: 'System shutting down...'});
            }
            
            // Show shutdown message
            document.body.innerHTML = `
                <div style="display: flex; justify-content: center; align-items: center; height: 100vh; background: #000;">
                    <div style="text-align: center;">
                        <img src="/static/images/shutdown.webp" alt="Shutdown" style="width: 666px;">
                    </div>
                </div>
            `;
        })
        .catch(error => {
            console.error('Shutdown failed:', error);
            showNotification('Shutdown failed. Please stop Nerdflix by hand.', 'error');
        });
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

// "Change TMDB match": searches TMDB (prefilled with the folder name: "Title (Year)"; a TMDB
// id or link finds that one) and matches the title to the picked result
function chooseTmdbMatch() {
    if (!currentMediaInfo) return;
    const title = { type: currentMediaInfo.type, id: currentMediaInfo.title };
    const modal = openModal('TMDB match', `
        <form class="tmdb-search"><input type="search" name="q" class="focusable" aria-label="Title (Year), TMDB id or link"></form>
        <p class="subtitle-search-status"></p>
        <ul class="nf-modal-list subtitle-search-results tmdb-results"></ul>`);
    const form = modal.querySelector('form');
    const status = modal.querySelector('.subtitle-search-status');
    const list = modal.querySelector('.tmdb-results');
    form.q.value = currentMediaInfo.title;
    let searchId = 0;

    async function search() {
        const id = ++searchId;
        status.textContent = 'Searching…';
        list.replaceChildren();
        const response = await fetch(`/api/tmdb-match?${new URLSearchParams({ ...title, q: form.q.value })}`);
        const data = await response.json().catch(() => ({ error: `HTTP ${response.status}` }));
        if (id !== searchId) return;  // a newer search is running
        if (!response.ok) {
            status.textContent = data.error;
            return;
        }
        status.textContent = data.results.length ? '' : 'Nothing found.';
        list.append(...data.results.map((result) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'focusable';
            const poster = button.appendChild(document.createElement('img'));
            poster.alt = '';
            if (result.poster) poster.src = result.poster;
            const text = button.appendChild(document.createElement('span'));
            text.appendChild(document.createElement('span')).textContent = `${result.title}${result.year ? ` (${result.year})` : ''}`;
            text.appendChild(document.createElement('small')).textContent = [
                result.current && 'Current match',
                title.type === 'series' && (result.kind === 'movie' ? 'Movie' : 'Series'),
                result.original_title !== result.title && result.original_title,
                `TMDB ${result.id}`,
            ].filter(Boolean).join(' · ');
            button.addEventListener('click', () => choose(result));
            const item = document.createElement('li');
            item.append(button);
            return item;
        }));
        if (window.SpatialNavigation) SpatialNavigation.makeFocusable();
    }

    async function choose(result) {
        status.textContent = 'Matching and downloading…';
        list.replaceChildren();
        const response = await fetch('/api/tmdb-match', {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...title, tmdb_id: result.id, tmdb_kind: result.kind }),
        });
        if (!response.ok) {
            status.textContent = `Matching failed (HTTP ${response.status})`;
            return;
        }
        location.reload();
    }

    form.addEventListener('submit', (e) => {
        e.preventDefault();
        search();
    });
    search();
    form.q.focus();
}

// Leaves a title folder ("<source id>/<folder>") out of the library; the settings bring it back
async function ignoreFolder(folder) {
    showNotification('Updating library…', 'info');
    const response = await fetch('/api/sources/ignore', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ folder }),
    });
    if (response.ok) location.replace('/index.html');
    else showNotification('Ignoring the folder failed', 'error');
}

// ===== WATCHED & WATCHLIST FUNCTIONS =====

// Series overview: its episodes ("S01E01" codes) from the watch button, else undefined
function seriesEpisodes() {
    return document.getElementById('watch-button')?.dataset.episodes?.split(/\s+/).filter(Boolean);
}

function toggleWatched() {
    if (!window.currentMediaId) return;
    
    if (typeof window.mediaLibrary !== 'undefined') {
        const episodes = seriesEpisodes();
        if (episodes) window.mediaLibrary.toggleSeriesWatched(window.currentMediaId, episodes);
        else window.mediaLibrary.markAsWatched(window.currentMediaId);
    }
}

function toggleWatchedFromButton() {
    // This function can be called directly from button onclick
    // It handles the toggle logic and updates the button state
    toggleWatched();
}

function updateWatchButton(isWatched) {
    document.querySelectorAll('#watch-button, #tv-watch-button').forEach((button) => {
        button.textContent = isWatched ? 'Mark as Unwatched' : 'Mark as Watched';
    });
}

function initializeWatchButton() {
    if (!window.currentMediaId) return;
    
    if (typeof window.mediaLibrary !== 'undefined') {
        const episodes = seriesEpisodes();
        updateWatchButton(episodes ? window.mediaLibrary.isSeriesWatched(window.currentMediaId, episodes)
            : window.mediaLibrary.isWatched(window.currentMediaId));
    }
}

function initializeWatchlistButton() {
    if (!window.currentMediaId) return;
    
    if (typeof window.mediaLibrary !== 'undefined') {
        const isInWatchlist = window.mediaLibrary.isWatchlisted(window.currentMediaId);
        const watchlistBtn = document.getElementById('watchlist-button');
        if (watchlistBtn) {
            watchlistBtn.textContent = isInWatchlist ? 'Remove from Watchlist' : 'Add to Watchlist';
        }
    }
}


// ===== REUSABLE MODAL =====

function openModal(title, contentHtml) {
    closeModal();
    const backdrop = document.createElement('div');
    backdrop.className = 'nf-modal-backdrop';
    backdrop.innerHTML = `<div class="nf-modal"><h3>${title}</h3><div class="nf-modal-body">${contentHtml}</div></div>`;
    document.body.appendChild(backdrop);
    backdrop.addEventListener('click', (e) => {
        if (e.target === backdrop) closeModal();
    });
    requestAnimationFrame(() => backdrop.classList.add('is-open'));
    return backdrop;
}

function closeModal() {
    const existing = document.querySelector('.nf-modal-backdrop');
    if (!existing) return;
    existing.classList.remove('is-open');
    existing.dispatchEvent(new Event('close'));
    setTimeout(() => existing.remove(), 160);
}

// ===== COPIES =====

// Title page: show another copy of the title (folder or source) from now on
async function chooseCopy(choice) {
    const res = await fetch('/api/copy', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(choice) });
    if (!res.ok) return showNotification('Switching the copy failed', 'error');
    location.href = (await res.json()).url;
}

// ===== TAKE ALONG =====

// Copy titles onto Nerdflix's own drive ([{type, id, episodes?}]); progress shows in the status pill
async function takeAlong(...items) {
    const res = await fetch('/api/take-along', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ items }) });
    if (res.status === 409) return askTakeAlongFolder(await res.json(), items);
    showNotification(res.ok ? 'Taking along… see the status at the top' : 'Taking along failed', res.ok ? 'info' : 'error');
}

// Several folders are possible: the answer is kept as the setting "Take along copies to"
function askTakeAlongFolder({ kind, folders }, items) {
    const modal = openModal(`Take ${kind} along to`, '<div class="take-along-folders"></div><p class="muted">Kept for next time; change it in the settings.</p>');
    modal.querySelector('.take-along-folders').append(...folders.map(({ id, name }) => {
        const button = document.createElement('button');
        button.className = 'btn focusable';
        button.textContent = name;
        button.onclick = async () => {
            closeModal();
            await fetch('/api/library-settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ [`take_along_${kind}`]: id }) });
            takeAlong(...items);
        };
        return button;
    }));
    SpatialNavigation.makeFocusable();
    modal.querySelector('button').focus();
}

// Series page: the next unwatched episodes that are not on Nerdflix's drive yet
function takeAlongNext(button, title) {
    const episodes = button.dataset.away.split(' ')
        .filter((code) => !window.mediaLibrary.isWatched(`${window.currentMediaId}-${code}`))
        .slice(0, Number(button.dataset.count));
    if (!episodes.length) return showNotification('Every unwatched episode is there already');
    takeAlong({ ...title, episodes });
}

async function removeTakenAlong(title, drive) {
    if (!confirm(`Move the copy on ${drive} to the Bin? Another copy stays.`)) return;
    const res = await fetch('/api/take-along/remove', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(title) });
    showNotification(res.ok ? 'Moved to the Bin, the library updates' : 'Removing failed', res.ok ? 'info' : 'error');
}

// ===== POSTER =====

// Click on a title page's poster: another TMDB poster, an own image (file or dropped
// onto the dialog) or the automatic poster again
async function openPosterPicker(box) {
    const { type, id } = box.dataset;
    const modal = openModal('Poster', '<p>Loading posters…</p>');
    const body = modal.querySelector('.nf-modal-body');
    body.classList.add('poster-picker');

    const save = async (request) => {
        const res = await fetch('/api/poster', { method: 'POST', ...request });
        const data = await res.json();
        if (!res.ok) return showNotification(data.error || 'Saving the poster failed', 'error');
        const img = box.querySelector('img') || box.appendChild(document.createElement('img'));
        img.src = data.poster_url;
        closeModal();
    };
    const choose = (fields) => save({ headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ type, id, ...fields }) });
    const upload = (file) => {
        if (!file?.type.startsWith('image/')) return showNotification('Not an image', 'error');
        const form = new FormData();
        Object.entries({ type, id, file }).forEach(([key, value]) => form.append(key, value));
        save({ body: form });
    };
    modal.addEventListener('dragover', (e) => e.preventDefault());
    modal.addEventListener('drop', (e) => {
        e.preventDefault();
        upload(e.dataTransfer.files[0]);
    });

    const res = await fetch(`/api/poster?${new URLSearchParams({ type, id })}`, { cache: 'no-store' });
    const data = await res.json();
    body.innerHTML = '';
    const actions = body.appendChild(document.createElement('div'));
    actions.className = 'btn-group';
    const own = actions.appendChild(document.createElement('label'));
    own.className = 'btn focusable';
    own.textContent = 'Own image…';
    const input = own.appendChild(document.createElement('input'));
    Object.assign(input, { type: 'file', accept: 'image/*', hidden: true });
    input.addEventListener('change', () => upload(input.files[0]));
    if (data.custom) {
        const reset = actions.appendChild(document.createElement('button'));
        reset.className = 'btn focusable';
        reset.textContent = 'Automatic poster';
        reset.addEventListener('click', () => choose({ reset: true }));
    }
    const hint = body.appendChild(document.createElement('p'));
    hint.textContent = data.error || (data.choices.length ? 'Click a poster, or drop an image here.' : 'No posters on TMDB. Drop an image here.');
    const grid = body.appendChild(document.createElement('div'));
    grid.className = 'poster-choices';
    (data.choices || []).forEach((path) => {
        const button = grid.appendChild(document.createElement('button'));
        button.className = 'focusable';
        const img = button.appendChild(document.createElement('img'));
        Object.assign(img, { src: `https://image.tmdb.org/t/p/w185${path}`, loading: 'lazy', alt: '' });
        button.addEventListener('click', () => choose({ path }));
    });
    if (window.SpatialNavigation) SpatialNavigation.makeFocusable();
}

// ===== SUBTITLE SEARCH =====

// Searches OpenSubtitles for the playing file; a picked result is downloaded
// and shown right away. `languages`: {code: name}, `preferred`: language codes.
async function openSubtitleSearch(video, languages, preferred) {
    if (document.fullscreenElement) await document.exitFullscreen();
    const wasPlaying = !video.paused;
    video.pause();  // also keeps Enter/space from toggling playback meanwhile
    const videoPath = video.dataset.videoPath;
    const options = Object.entries(languages).map(([code, name]) => `<option value="${code}">${name}</option>`).join('');
    const modal = openModal('Get new subtitles', `
        <form class="subtitle-search">
            <input type="search" name="q" class="focusable" aria-label="Search">
            <select name="lang" class="focusable" aria-label="Language">${options}</select>
        </form>
        <p class="subtitle-search-status"></p>
        <ul class="nf-modal-list subtitle-search-results"></ul>`);
    const form = modal.querySelector('form');
    const status = modal.querySelector('.subtitle-search-status');
    const list = modal.querySelector('.subtitle-search-results');
    form.q.value = decodeURIComponent(videoPath.split('/').pop()).replace(/\.[^.]+$/, '');
    form.lang.value = UserSettings.getItem('subtitleSearchLang') || preferred[0] || 'en';
    const readJson = (response) => response.json().catch(() => ({ error: `HTTP ${response.status}` }));
    let searchId = 0;

    async function search() {
        const id = ++searchId;
        UserSettings.setItem('subtitleSearchLang', form.lang.value);
        status.textContent = 'Searching…';
        list.replaceChildren();
        const params = new URLSearchParams({ video: videoPath, q: form.q.value, lang: form.lang.value });
        const response = await fetch(`/api/subtitles/search?${params}`);
        const results = await readJson(response);
        if (id !== searchId) return;  // a newer search is running
        if (!response.ok) {
            status.textContent = results.error;
            return;
        }
        status.textContent = results.length ? '' : 'Nothing found.';
        list.append(...results.map((result) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'focusable';
            button.disabled = result.installed;
            const name = document.createElement('span');
            name.textContent = result.name;
            const meta = document.createElement('small');
            meta.textContent = [
                result.installed && 'Installed',
                `${result.downloads} downloads`,
                result.hearing_impaired && 'hearing impaired',
                result.machine_translated && 'machine translated',
            ].filter(Boolean).join(' · ');
            const text = document.createElement('span');
            text.append(name, meta);
            button.append(text);
            button.addEventListener('click', () => download(result));
            const item = document.createElement('li');
            item.append(button);
            if (result.installed) {
                const trash = document.createElement('button');
                trash.type = 'button';
                trash.className = 'focusable subtitle-delete';
                trash.setAttribute('aria-label', 'Delete subtitles');
                trash.addEventListener('click', () => remove(result));
                item.append(trash);
            }
            return item;
        }));
    }

    async function download(result) {
        status.textContent = 'Downloading…';
        const response = await fetch('/api/subtitles/download', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ video: videoPath, file_id: result.file_id, lang: result.lang }),
        });
        const data = await readJson(response);
        if (!response.ok) {
            status.textContent = data.error;
            return;
        }
        await window.AllWebPlayer.addSubtitleFile(video, data.track);
        closeModal();
        if (wasPlaying) video.play();
        if (data.remaining != null) showNotification(`Subtitles added · ${data.remaining} OpenSubtitles downloads left today`);
    }

    async function remove(result) {
        status.textContent = 'Deleting…';
        const response = await fetch('/api/subtitles/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ video: videoPath, file_id: result.file_id }),
        });
        const data = await readJson(response);
        if (!response.ok) {
            status.textContent = data.error;
            return;
        }
        await window.AllWebPlayer.removeSubtitleFiles(video, data.removed);
        search();
    }

    form.addEventListener('submit', (e) => {
        e.preventDefault();
        search();
    });
    form.lang.addEventListener('change', search);
    modal.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') closeModal();
    });
    form.q.focus();
    search();
}

// ===== USER SWITCHER =====

function updateUserSwitcherButton() {
    const btn = document.getElementById('user-switcher-btn');
    if (!btn) return;
    const username = UserSettings.getUsername();
    btn.innerHTML = username ? `<img src="/user/${username}/avatar.svg" alt="avatar" class="user-avatar"> ${username}` : 'User: (none)';
    btn.title='Current user';
}

async function showUserSwitcher() {
    const users = await UserSettings.listUsers();
    const current = UserSettings.getUsername();

    const listHtml = users.map(u =>
        `<li class="${u === current ? 'is-active' : ''}" data-user="${u}">
            <img src="/user/${u}/avatar.svg" alt="avatar" class="user-avatar">
            ${u}
        </li>`
    ).join('');

    const modal = openModal('Switch User', `
        <ul class="nf-modal-list">${listHtml}</ul>
        <form class="add-user">
            <input name="username" maxlength="64" class="focusable" autocomplete="off" spellcheck="false" placeholder="Add user…" aria-label="Add user">
            <p class="muted" role="status"></p>
        </form>`);

    const form = modal.querySelector('form');
    form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const name = form.username.value.trim();
        if (!name) return;
        try {
            const { username } = await UserSettings.createUser(name);
            await UserSettings.switchUser(username);
        } catch (error) {
            form.querySelector('p').textContent = error.message;
        }
    });

    modal.querySelector('.nf-modal-list').addEventListener('click', async (e) => {
        const li = e.target.closest('li[data-user]');
        if (!li) return;
        const username = li.dataset.user;
        if (username === current) { closeModal(); return; }
        closeModal();
        await UserSettings.switchUser(username);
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
    
    // Detect TV based on user settings
    const settings = getPlayerSettings();
    const tvMode = localStorage.getItem(TV_MODE_KEY);
    if (tvMode ? tvMode === '1' : navigator.userAgent.toLowerCase().includes(settings.tvDetection.toLowerCase())) {
        document.body.classList.add('smart-tv');
    }
    if (settings && settings.blurSpoilers !== false) {
        document.body.classList.add('hideSpoilers');
    } else {
        document.body.classList.remove('hideSpoilers');
    }
    // Arm the transition only after the first paint so the initial blur
    // doesn't fade in on load — it should be there immediately.
    requestAnimationFrame(() => {
        requestAnimationFrame(() => {
            document.body.classList.add('spoilers-ready');
        });
    });
    updateTvModeButton();
    updateConsoleDebugButton();
    
    // Initialize video player if present
    if (typeof initializeVideoPlayer !== 'undefined') {
        initializeVideoPlayer();
    }
    
    // Initialize watch buttons if on media page
    initializeWatchButton();
    initializeWatchlistButton();
}

// Initialize when DOM is ready (must wait for UserSettings)
async function _startApp() {
    if (window.UserSettings) await window.UserSettings.whenReady();
    initializeApp();
}
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', _startApp);
} else {
    _startApp();
}

// Library without titles: opens a folder to put them in
async function openSource(id) {
    const res = await fetch(`/api/sources/${encodeURIComponent(id)}/open`, { method: 'POST' });
    if (res.status === 403) showNotification('This folder is on the computer Nerdflix runs on, open it there');
    else if (!res.ok) showNotification('This folder is not there', 'error');
}

// Show notification function
function showNotification(message, type = 'info') {
    const notification = document.createElement('div');
    notification.className = `notification ${type}`;
    notification.textContent = message;
    document.body.appendChild(notification);
    
    setTimeout(() => {
        notification.remove();
    }, 3000);
}

// Make functions globally available for onclick handlers
window.toggleSettings = toggleSettings;
window.toggleKeypressDebug = toggleKeypressDebug;
window.toggleConsoleDebug = toggleConsoleDebug;
window.toggleTvMode = toggleTvMode;
window.toggleLibraryView = toggleLibraryView;
window.openModal = openModal;
window.closeModal = closeModal;
window.openSubtitleSearch = openSubtitleSearch;
window.openPosterPicker = openPosterPicker;
window.chooseCopy = chooseCopy;
window.takeAlong = takeAlong;
window.takeAlongNext = takeAlongNext;
window.removeTakenAlong = removeTakenAlong;
window.showUserSwitcher = showUserSwitcher;
window.updateUserSwitcherButton = updateUserSwitcherButton;
window.rebootSystem = rebootSystem;
window.chooseTmdbMatch = chooseTmdbMatch;
window.ignoreFolder = ignoreFolder;
window.toggleWatched = toggleWatched;
window.toggleWatchedFromButton = toggleWatchedFromButton;
window.updateWatchButton = updateWatchButton;
window.initializeWatchButton = initializeWatchButton;
window.initializeWatchlistButton = initializeWatchlistButton;
window.getPlayerSettings = getPlayerSettings;
window.showNotification = showNotification;
