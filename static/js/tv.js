// TV mode (body.smart-tv). Browse: OK on a poster plays, holding OK, the Info key
// or the caption open the title page (Info). Watch is the title page with #play:
// the player fills the screen. Back walks the browser history.
const TvMode = {
    COLS: [8, 10, 12, 16],  // posters per row, as in settings.html
    DEFAULT_COLS: 12,
    HOLD_MS: 600,           // holding OK this long opens Info
    COLS_KEY: 'nerdflix:tvCols',
    FOCUS_KEY: 'nerdflix:tvFocus',
    // Remotes that send only legacy key codes (LG, Samsung)
    KEY_CODES: { 403: 'ColorF0Red', 404: 'ColorF1Green', 427: 'ChannelUp', 428: 'ChannelDown', 457: 'Info' },
    holdTimer: null,
    handedOver: false,      // opened by a ?t= link (handOver on another device)

    get on() { return document.body.classList.contains('smart-tv'); },
    video: () => document.querySelector('video.allWebPlayer'),

    async init() {
        this.setCols(Number(localStorage.getItem(this.COLS_KEY)) || this.DEFAULT_COLS);
        window.addEventListener('keydown', (e) => this.onKeyDown(e), true);
        window.addEventListener('keyup', (e) => this.onKeyUp(e), true);
        // Back on the grid focuses the poster that was left
        window.addEventListener('pagehide', () => this.rememberFocus());
        // ?t=<seconds>: start there (read before the player sets up), used once
        const url = new URL(location.href);
        if (url.searchParams.has('t')) {
            window.mediaProgressStartTime = Number(url.searchParams.get('t')) || 0;
            this.handedOver = true;
            url.searchParams.delete('t');
            history.replaceState(history.state, '', url);
        }
        // Fully offline: no QR hand-over
        if (document.querySelector('.handover-button')) this.handOverOrigin().then((origin) => {
            if (!origin) document.querySelectorAll('.handover-button').forEach((b) => b.remove());
        });
        if (!this.on) return;
        if (document.querySelector('.media-grid')) await this.restoreFocus();
        if (document.querySelector('.detail-page')) this.initTitlePage();
    },

    // ===== Browse =====

    setCols(n) {
        document.body.dataset.tvCols = n;
        document.body.style.setProperty('--tv-cols', n);
        localStorage.setItem(this.COLS_KEY, n);
    },

    stepCols(delta) {
        const n = this.COLS[this.COLS.indexOf(Number(document.body.dataset.tvCols)) + delta];
        if (n) this.setCols(n);
    },

    rememberFocus() {
        const folder = document.activeElement?.closest?.('.media-item')?.dataset.folder;
        if (folder) sessionStorage.setItem(this.FOCUS_KEY, folder);
    },

    async restoreFocus() {
        const folder = sessionStorage.getItem(this.FOCUS_KEY);
        if (!folder) return;
        sessionStorage.removeItem(this.FOCUS_KEY);
        await window.mediaLibrary.searchReady;
        const card = document.querySelector(`.media-item[data-folder="${CSS.escape(folder)}"]`);
        if (card) SpatialNavigation.focus(card);
    },

    openCard(card, info) {
        window.mediaLibrary.handleMediaClick(card.dataset.mediaType, card.dataset.folder, info, card.dataset.episode);
    },

    // ===== Keys =====

    stop(e) {
        e.preventDefault();
        e.stopPropagation();
    },

    onKeyDown(e) {
        if (!this.on || isTypingContext(e.target)) return;
        const key = this.KEY_CODES[e.keyCode] || e.key;
        const card = e.target.closest?.('.media-item');
        if (key === 'Enter' && card) {
            // Activates on release, so that holding can open Info instead
            this.stop(e);
            if (!e.repeat) {
                this.holdTimer = setTimeout(() => {
                    this.holdTimer = null;
                    this.openCard(card, true);
                }, this.HOLD_MS);
            }
        } else if (location.hash === '#play' && (key === 'ArrowDown' || key === 'ArrowUp')) {
            // Watch: Down from the player goes to the button row, Up back to the player.
            // Not stopped: the player's own listener still shows the controls.
            e.preventDefault();
            const inRow = e.target.closest('.watch-actions');
            if (key === 'ArrowDown' && !inRow) SpatialNavigation.focus(document.querySelector('.watch-actions .btn'));
            if (key === 'ArrowUp' && inRow) SpatialNavigation.focus(AllWebPlayer.getState(this.video()).container);
        } else if (key === 'Enter' && e.target.closest('.watch-actions')) {
            // keyboard.js would turn it into play/pause while the video plays
            this.stop(e);
            if (!e.repeat) e.target.click();
        } else if (key === 'Info' || key === 'i') {
            this.stop(e);
            if (card) this.openCard(card, true);
            else if (location.hash === '#play') this.info();
        } else if (key === 'ChannelUp' || key === 'ChannelDown') {
            this.stop(e);
            this.stepCols(key === 'ChannelUp' ? 1 : -1);
        } else if (key === 'ColorF0Red') {
            this.stop(e);
            if (!card) toggleWatched();
            else if (card.dataset.mediaType === 'movie') window.mediaLibrary.markAsWatched(card.dataset.mediaId);
        } else if (key === 'ColorF1Green') {
            this.stop(e);
            const id = card ? card.dataset.mediaId : window.currentMediaId;
            if (id) toggleWatchlist(id);
        }
    },

    onKeyUp(e) {
        if (!this.holdTimer || e.key !== 'Enter') return;
        this.stop(e);
        clearTimeout(this.holdTimer);
        this.holdTimer = null;
        const card = e.target.closest('.media-item');
        if (card) this.openCard(card, false);
    },

    // ===== Title page: Info, and Watch with #play =====

    initTitlePage() {
        // Episodes play, like posters
        document.querySelectorAll('.episode-link, .ep-nav').forEach((a) => { a.hash = 'play'; });
        document.addEventListener('sn:willunfocus', (e) => this.scrollInstead(e));
        document.addEventListener('sn:navigatefailed', (e) => this.scrollInstead(e));
        window.addEventListener('popstate', () => this.applyMode());
        if (this.video()) return;  // playerReady() takes over
        // Series overview: play continues with the first unwatched episode
        const episodes = [...document.querySelectorAll('.episode-link:not([data-media-id*="-S00E"])')];
        this.nextEpisode = episodes.find((a) => !a.classList.contains('watched')) || episodes[0];
        const button = document.getElementById('tv-play-button');
        if (this.nextEpisode) button.textContent = `▶ Play ${this.nextEpisode.dataset.mediaId.split('-').pop()}`;
        else button.remove();
        if (location.hash === '#play' && this.nextEpisode) location.replace(this.nextEpisode.href);
        else this.focusTarget();
    },

    // The episode or season a breadcrumb led to, else the play button
    focusTarget() {
        const target = document.getElementById(location.hash.slice(1));
        const episode = target?.matches('.episode-link') ? target : target?.querySelector('.episode-link');
        if (episode) SpatialNavigation.focus(episode);
        else this.focusPlayButton();
    },

    // Info: Up/Down to something off screen (or to nothing) scrolls a screen instead
    scrollInstead(e) {
        const { direction, nextElement } = e.detail;
        if (location.hash === '#play' || (direction !== 'up' && direction !== 'down')) return;
        const box = nextElement?.getBoundingClientRect();
        if (box && box.bottom > 0 && box.top < innerHeight) return;
        e.preventDefault();
        scrollBy({ top: (direction === 'down' ? 0.6 : -0.6) * innerHeight, behavior: 'smooth' });
    },

    // Called by the title page once its player is set up
    playerReady() {
        const video = this.video();
        if (!video) return;  // a series overview has no player
        if (!this.on) {
            // A handed-over link or the credits' "Next episode" (#play)
            if (this.handedOver || location.hash === '#play') this.continueHere(video);
            return;
        }
        AllWebPlayer.getState(video).container.append(document.querySelector('.watch-actions'));
        this.applyMode();
    },

    // Info's play buttons: resume where the video stands (or the saved progress)
    updatePlayButtons() {
        const resumeAt = this.video().currentTime || window.mediaProgressStartTime || 0;
        document.getElementById('tv-play-button').textContent = resumeAt > 0 ? `▶ Resume at ${this.formatTime(resumeAt)}` : '▶ Play';
        document.getElementById('tv-restart-button').style.display = resumeAt > 0 ? '' : 'none';
    },

    // Plays right away if the browser allows it; fullscreen
    // needs a user gesture, so the first tap anywhere enters it (and plays)
    continueHere(video) {
        video.play().catch(() => {});
        document.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            AllWebPlayer.toggleFullscreen(video);
            video.play().catch(() => {});
        }, { capture: true, once: true });
    },

    formatTime(seconds) {
        const s = Math.floor(seconds);
        const ss = String(s % 60).padStart(2, '0');
        const m = Math.floor(s / 60) % 60;
        return s >= 3600 ? `${Math.floor(s / 3600)}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
    },

    focusPlayButton() {
        const button = document.getElementById('tv-play-button');
        if (button) SpatialNavigation.focus(button);
    },

    // Info → Watch; startAt 0 plays from the start. On a series overview: the next episode.
    play(startAt) {
        if (!this.video()) {
            location.href = this.nextEpisode.href;
            return;
        }
        if (startAt !== undefined) AllWebPlayer.seek(this.video(), startAt);
        history.pushState({ fromInfo: true }, '', '#play');
        this.applyMode();
    },

    // Watch → Info: pauses; Back resumes
    info() {
        if (history.state?.fromInfo) {
            history.back();
            return;
        }
        history.pushState(null, '', location.pathname + location.search);
        this.applyMode();
    },

    // The fullscreen key: Watch ↔ Info
    toggleWatch() {
        if (location.hash === '#play') this.info();
        else this.play();
    },

    // Pauses and shows a QR code that opens this title at the paused time, as the same user, on another
    // device. Until it is closed the playhead follows what is watched there.
    async handOver() {
        const FOLLOW_MS = 3000;
        const video = this.video();
        if (document.fullscreenElement) await document.exitFullscreen();  // or the dialog opens behind it
        video.pause();
        const origin = await this.handOverOrigin();
        const modal = openModal('', `
            <div class="handover"><div class="handover-code"></div>
                <p>Scan to continue watching on another device.</p>
                <button class="btn focusable" type="button">Close</button>
            </div>`);
        const show = () => {
            const seconds = Math.floor(AllWebPlayer.currentTime(video));
            const qr = qrcode(0, 'M');
            qr.addData(`${origin}${location.pathname}?${new URLSearchParams({ t: seconds, user: UserSettings.getUsername() })}`);
            qr.make();
            modal.querySelector('h3').textContent = `Continue at ${this.formatTime(seconds)}`;
            modal.querySelector('.handover-code').innerHTML = qr.createImgTag(8, 2, 'QR code');
        };
        show();

        const progress = () => UserSettings.getParsed('media_progress')?.[window.currentMediaId];
        let known = progress()?.lastUpdated;
        const follow = async () => {
            await UserSettings.refresh('media_progress');
            const saved = progress();
            if (!saved || saved.lastUpdated === known || !video.paused) return false;
            known = saved.lastUpdated;
            AllWebPlayer.previewSeek(video, saved.timeWatched);
            show();
            return true;
        };
        const timer = setInterval(follow, FOLLOW_MS);
        const seek = () => {
            const seconds = AllWebPlayer.currentTime(video);
            if (seconds !== video.currentTime) AllWebPlayer.seek(video, seconds);
            this.updatePlayButtons();
        };
        modal.addEventListener('close', async () => {
            clearInterval(timer);
            seek();
            if (await follow()) seek();  // what was saved since the last look
        });
        const back = document.activeElement;
        const close = modal.querySelector('button');
        close.addEventListener('click', () => {
            closeModal();
            back.focus();
        });
        close.focus();
    },

    // Where a phone reaches this page; null when the server is on no network at all
    async handOverOrigin() {
        if (!['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)) return location.origin;
        // A browser on the server itself knows only localhost: hand out the LAN address
        const info = await (await fetch('/api/network-info')).json();
        const ip = info.addresses[0]?.ip;
        return ip ? `${location.protocol}//${ip}:${location.port}` : null;
    },

    applyMode() {
        closeModal();  // Back closes the QR code along with Watch
        const video = this.video();
        const watch = location.hash === '#play';
        document.body.classList.toggle('tv-watch', watch);
        AllWebPlayer.setFilled(video, watch);
        if (watch) {
            SpatialNavigation.focus(AllWebPlayer.getState(video).container);
            // Without a user gesture the browser may refuse; OK then starts it
            video.play().catch(() => {});
        } else {
            // A fullscreen player would stay on top of Info and take every click
            if (document.fullscreenElement) document.exitFullscreen();
            video.pause();
            this.updatePlayButtons();
            this.focusPlayButton();
        }
    },
};

// A new page cannot hide the pointer before the mouse moves. So in TV mode a page that plays opens in a
// frame over this one, which knows where the pointer is. In the frame pages change as usual.
const PlayerFrame = {
    frame: null,

    init() {
        if (window.frameElement?.className === 'player-frame') {
            // The address and a reload follow the episode
            top.history.replaceState(top.history.state, '', location.href);
            return;
        }
        window.navigation?.addEventListener('navigate', (e) => {
            const { url, sameDocument } = e.destination;
            if (!TvMode.on || sameDocument || !url.endsWith('#play') || !e.cancelable
                || !['push', 'replace'].includes(e.navigationType)) return;
            e.preventDefault();
            this.open(url, e.navigationType);
        });
        // Back: load the page again, with the new progress
        window.addEventListener('popstate', () => { if (this.frame) location.reload(); });
    },

    open(url, navigationType) {
        TvMode.rememberFocus();
        TvMode.video()?.pause();
        history[`${navigationType}State`](null, '', url);
        this.frame?.remove();
        this.frame = Object.assign(document.createElement('iframe'), { className: 'player-frame', allow: 'autoplay; fullscreen', src: url });
        document.body.append(this.frame);
        this.frame.focus();
    },
};
PlayerFrame.init();

document.addEventListener('DOMContentLoaded', async () => {
    if (window.UserSettings) await window.UserSettings.whenReady();
    TvMode.init();
});
window.TvMode = TvMode;
