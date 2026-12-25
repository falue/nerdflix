// Intro and credits times (TheIntroDB, stored at the library update) in the player:
// "Skip intro" button or automatic skip, and the action chosen for the credits.
const Segments = {
    SKIP_INTRO_SECONDS: 8, // of playback, then the button fades away

    // segments: {intro: [start, end] | null, credits: start | null} in seconds; on episodes
    // also next (episode: {href, code, skips}) and firstOfSeason (intro never skipped automatically)
    attach(video, segments) {
        if (!segments) return;
        const { next: episode, firstOfSeason } = segments;
        const settings = getPlayerSettings();
        const container = AllWebPlayer.getState(video).container;
        const intro = settings.skipIntroButton && segments.intro;
        const autoSkip = intro && settings.autoSkipIntros && !firstOfSeason;
        // Movies (no next episode) show the controls for the episode choices
        const action = !segments.credits || settings.creditsAction === 'none' ? 'none'
            : !episode ? 'controls'
            // Over missing episodes only by hand
            : episode.skips && settings.creditsAction === 'auto' ? 'next' : settings.creditsAction;

        const skip = intro && this.button(container, 'Skip intro', () => AllWebPlayer.seek(video, intro[1]));
        const next = (action === 'next' || action === 'auto') && this.button(container,
            episode.skips ? `⚠ Skip to ${episode.code} ▸` : 'Next episode ▸', () => this.go(episode.href));
        if (!skip && !next) return;
        // The buttons sit just above the controls, however tall those are (CSS --controls-top)
        const controls = container.querySelector(':scope > .controls');
        const place = () => container.style.setProperty('--controls-top',
            `${container.getBoundingClientRect().bottom - controls.getBoundingClientRect().top}px`);
        const observer = new ResizeObserver(place);
        observer.observe(container);
        observer.observe(controls);
        let autoSkipped = false;
        let hideSkipAt = Infinity;
        let inCredits = false;
        let countdown = null;

        // Any key or click elsewhere on the player keeps the button but stops the countdown
        const cancelCountdown = (e) => {
            if (!countdown || e?.target === next) return;
            clearTimeout(countdown);
            countdown = null;
            next.classList.remove('counting');
        };
        container.addEventListener('keydown', cancelCountdown);
        container.addEventListener('pointerdown', cancelCountdown);

        video.addEventListener('timeupdate', () => {
            const t = AllWebPlayer.currentTime(video);
            const inIntro = intro && t >= intro[0] && t < intro[1] - 1;
            // Only while playing: a page that is still loading reports 0 before its resume point
            if (inIntro && autoSkip && !autoSkipped && !video.paused) {
                autoSkipped = true;
                AllWebPlayer.seek(video, intro[1]);
                return;
            }
            if (!inIntro) hideSkipAt = Infinity;
            else if (!video.paused) hideSkipAt = Math.min(hideSkipAt, t + this.SKIP_INTRO_SECONDS);
            if (skip) this.show(skip, inIntro && t < hideSkipAt);
            const credits = action !== 'none' && t >= segments.credits + settings.creditsDelay;
            if (credits === inCredits) return;
            inCredits = credits;
            if (action === 'controls' && credits) AllWebPlayer.showControls(video);
            if (next) this.show(next, credits);
            if (action === 'auto' && credits) {
                // A bar fills the button while it counts down
                const seconds = settings.creditsCountdown;
                next.style.setProperty('--countdown', `${seconds}s`);
                next.classList.add('counting');
                countdown = setTimeout(() => this.go(episode.href), seconds * 1000);
            } else if (!credits) {
                cancelCountdown();
            }
        });
    },

    button(container, text, onClick) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'segment-button focusable';
        button.textContent = text;
        button.hidden = true;
        button.addEventListener('click', onClick);
        // The player's keys (Enter/Space = play/pause) must not see it
        button.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' || e.key === ' ') e.stopPropagation();
        });
        container.append(button);
        return button;
    },

    // TV: an appearing button takes the focus from the player, so OK presses it
    show(button, visible) {
        if (button.hidden !== visible) return;
        button.hidden = !visible;
        if (!window.TvMode.on) return;
        const container = button.parentElement;
        if (visible && document.activeElement === container) SpatialNavigation.focus(button);
        if (!visible && document.activeElement === button) SpatialNavigation.focus(container);
    },

    go(href) {
        location.href = `${href}#play`;
    },
};
window.Segments = Segments;
