// First setup (/settings.html?setup, opened by userSettings.js while there is no user): the
// settings page itself, showing only the rows marked data-setup="<step>", one step at a time.
const Setup = {
    STEPS: [
        ['Welcome', 'Who is watching, and what should your library be called?'],
        ['Your films and series', 'Choose the folders they are in: one folder per film or series inside. Nerdflix never changes your videos.'],
        ['Posters and plots', 'They come from TMDB, which needs a free key. Without one, films show up with their name only.'],
        ['Coming from Kodi or Jellyfin?', 'Take your watched films and episodes, resume positions and posters with you. Otherwise skip this.'],
        ['Extras', 'Scores and subtitles. Both are free and optional.'],
        ['Your taste', 'How titles and languages are shown.'],
        ['All set', 'Open Nerdflix on your TV or phone with one of these addresses. New titles get their info in the background.'],
    ],
    step: 1,
    imported: false,  // something from Kodi or Jellyfin (importFrom in settings.html)
    warned: false,  // a problem was shown; the next click goes on anyway

    start() {
        document.querySelector('label[for="newUser"]').textContent = 'Your name';
        const main = document.querySelector('.settings-main');
        main.addEventListener('input', () => this.showNext());
        main.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' && e.target.matches('input:not([type="checkbox"])')) {
                e.preventDefault();
                e.target.blur();  // saves it
                this.next();
            }
        });
        // Without a user there is only the first step
        this.show(UserSettings.getUsername() ? Number(new URLSearchParams(location.search).get('setup')) || 1 : 1);
    },

    show(step) {
        this.step = Math.min(Math.max(step, 1), this.STEPS.length);
        history.replaceState(null, '', `?setup=${this.step}`);
        const [title, text] = this.STEPS[this.step - 1];
        document.querySelector('.setup-head h1').textContent = title;
        document.querySelector('.setup-head p').textContent = text;
        document.querySelector('.setup-steps').replaceChildren(...this.STEPS.map((_, i) => {
            const dot = document.createElement('span');
            dot.classList.toggle('done', i < this.step);
            return dot;
        }));
        document.querySelectorAll('[data-setup]').forEach((row) => row.classList.toggle('setup-shown', Number(row.dataset.setup) === this.step));
        // Set up again: the user exists already
        if (UserSettings.getUsername()) document.getElementById('newUser').closest('[data-setup]').classList.remove('setup-shown');
        document.getElementById('setupBack').hidden = this.step === 1;
        this.showNext();
        window.scrollTo(0, 0);
        if (this.step !== 4 && !matchMedia('(pointer: coarse)').matches) (document.querySelector('.setup-shown #newUser') || document.querySelector('.setup-shown input[type="text"]'))?.focus();
    },

    showNext() {
        this.warned = false;
        const keys = [...document.querySelectorAll('.setup-shown .api-key')];
        const empty = this.step === 4 ? !this.imported && !document.getElementById('jellyfinName').value
            : keys.length && keys.every((key) => !key.value && key.placeholder !== 'Saved');
        document.getElementById('setupNext').textContent = this.step === this.STEPS.length ? 'Open the library' : empty ? 'Skip' : 'Next';
    },

    back() {
        this.show(this.step - 1);
    },

    async next() {
        const button = document.getElementById('setupNext');
        if (button.disabled) return;
        if (this.step === this.STEPS.length) {
            location.href = '/index.html';
            return;
        }
        button.disabled = true;
        const ready = this.warned || await this.finish();
        button.disabled = false;
        if (ready) {
            this.show(this.step + 1);
        } else if (UserSettings.getUsername()) {
            this.warned = true;
            button.textContent = 'Continue anyway';
        }
    },

    // Completes the step; false when something needs a look first
    async finish() {
        if (!UserSettings.getUsername()) {
            const username = await addUser();
            if (!username) return false;
            UserSettings.setUsername(username);
            savePlayerSettings();  // also the library name, typed before there was a user
        }
        if (this.step === 2 && newSourcePath) {
            const kind = document.getElementById('newSourceKind');
            if (kind.value) return addSource();
            showNotification('What is in the chosen folder? Pick its type', 'error');
            kind.focus();
            return false;
        }
        if (this.step === 4 && !this.imported && document.getElementById('jellyfinName').value) return importFrom('jellyfin');
        for (const check of document.querySelectorAll('.setup-shown [onclick^="checkApiKey"]')) {
            const filled = check.parentElement.querySelector('.api-key').value;
            if (filled && !await checkApiKey(check.getAttribute('onclick').match(/'(\w+)'/)[1], check)) return false;
        }
        return true;
    },
};
