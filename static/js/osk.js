// On-screen keyboard (per-device setting), for mouse and D-pad. Clicking a text
// field or pressing OK on it opens the keyboard. The field keeps the focus: arrows move a
// highlight over the keys, so typing on a real keyboard still works (and closes this one).
// In the library search, keys that lead to no title are dimmed, likely next letters are
// highlighted and matching names are offered.
const Osk = {
    KEY: 'nerdflix:osk',
    COLS: 12,               // of the grid (core.css)
    LIKELY: 5,              // highlighted next letters
    BOUNCE: 150,            // ms: the same key again this soon is the device's doing, not the user's
    TITLE_WEIGHT: 20,       // a title counts as much as this many names for them
    TYPES: ['text', 'search', 'password', 'number'],
    LETTERS: {
        qwertz: ['qwertzuiop', 'asdfghjkl', 'yxcvbnm,.-'],
        qwerty: ['qwertyuiop', 'asdfghjkl', 'zxcvbnm,.-'],
    },
    SYMBOLS: ['()[]{}&+=*', '!?\'":;/\\|', '@#$%^_~<>`'],
    VERSION: new URL(document.currentScript.src).search,  // cache-busting, as for the scripts

    input: null,            // the field typed into while open
    typedInto: null,        // field last typed into on a real keyboard: Enter there submits
    rows: [],               // [[{ el, char or action, start, width }]], the names first
    at: { row: 0, col: 0 }, // highlighted key
    last: {},               // last press { id, time }
    library: null,          // promise of { texts, names, folded, vocabulary } (library search)

    get on() { return localStorage.getItem(this.KEY) === '1'; },

    init() {
        window.addEventListener('keydown', (e) => this.onKeyDown(e), true);
        window.addEventListener('click', (e) => this.onClick(e), true);
        window.addEventListener('popstate', () => this.close());
        window.addEventListener('input', (e) => {
            if (!e.isTrusted) return;  // typed by this keyboard
            this.typedInto = e.target;
            this.close();
        }, true);
    },

    accepts(el) {
        return el instanceof HTMLInputElement && this.TYPES.includes(el.type)
            && !el.disabled && !el.readOnly && !el.matches('.keyboard-input');
    },

    // ===== Open, close =====

    open(input) {
        this.close();
        this.input = input;
        this.typedInto = null;
        this.startValue = input.value;
        this.isLibrary = input.matches('.search-input, #search-input');
        this.shift = this.symbols = false;
        input.inputMode = 'none';  // no keyboard of the device on top
        this.root = document.createElement('div');
        this.root.className = 'osk';
        this.root.classList.toggle('above-header', !!input.closest('header'));
        // Pressing a key leaves the focus in the field
        this.root.addEventListener('mousedown', (e) => e.preventDefault());
        this.root.addEventListener('mouseover', (e) => this.highlight(e.target.closest('button')));
        this.root.addEventListener('click', (e) => {
            const key = this.keyOf(e.target.closest('button'));
            if (!key) return;
            const id = key.name ?? key.char ?? key.action;
            if (this.isBounce(id, e.timeStamp)) return;
            if (!this.isRepeatable(key)) this.last = { id, time: e.timeStamp };
            this.press(key, false);
        });
        document.body.append(this.root);
        this.render();
        this.at = { row: 3, col: 5 };  // G
        this.update();
        document.body.style.setProperty('--osk-h', `${this.root.offsetHeight}px`);
        document.body.classList.add('osk-open');
        const { top, bottom } = input.getBoundingClientRect();
        if (bottom > this.root.getBoundingClientRect().top && !input.closest('.nf-modal, header')) {
            scrollBy({ top: top - innerHeight / 4 });
        }
        if (this.isLibrary) this.loadLibrary().then(() => this.update());
    },

    close() {
        if (!this.input) return;
        const input = this.input;
        this.input = null;
        this.root.remove();
        document.body.classList.remove('osk-open');
        input.inputMode = '';
        // The browser sends no change event for text set by a script
        if (input.value !== this.startValue) input.dispatchEvent(new Event('change', { bubbles: true }));
    },

    // ===== Keys =====

    render() {
        const letters = this.symbols ? this.SYMBOLS : this.LETTERS[navigator.language.startsWith('de') ? 'qwertz' : 'qwerty'];
        const chars = (row) => [...row].map((char) => ({ char }));
        const enter = this.input.matches('.search-input') ? 'Results' : this.input.form && this.input.type === 'search' ? 'Search' : 'Done';
        const gap = { gap: true };  // the letters start below the 1
        const rows = [
            [{ action: 'close', text: 'Esc', label: 'Close keyboard' }, ...chars('1234567890'), { action: 'back', text: '⌫', label: 'Delete' }],
            [
                { action: 'symbols', text: this.symbols ? 'abc' : '#+=', label: this.symbols ? 'Letters' : 'Symbols' },
                ...chars(letters[0]),
                { action: 'clear', text: 'Clear' },
            ],
            [gap, ...chars(letters[1]), { action: 'enter', text: enter, width: 2 }],
            [this.isLibrary ? gap : { action: 'shift', text: '⇧', label: 'Capitals' }, ...chars(letters[2])],
            [
                gap,
                { char: ' ', text: 'Space', width: 8 },
                { action: 'left', text: '◀', label: 'Cursor left' },
                { action: 'right', text: '▶', label: 'Cursor right' },
            ],
        ];
        this.root.replaceChildren(document.createElement('div'));
        this.root.firstChild.className = 'osk-row osk-names';
        this.root.firstChild.hidden = !this.isLibrary;
        this.rows = [[], ...rows.map((keys) => this.addRow(keys))];
    },

    addRow(keys) {
        const row = this.root.appendChild(document.createElement('div'));
        row.className = 'osk-row';
        return this.addKeys(row, keys);
    },

    addKeys(row, keys) {
        let start = 0;
        return keys.flatMap(({ width = 1, text, label, gap, ...key }) => {
            start += width;
            if (gap) return [];
            const el = row.appendChild(document.createElement('button'));
            el.type = 'button';
            el.tabIndex = -1;
            el.textContent = text ?? key.char;
            if (label) el.ariaLabel = label;
            el.style.gridColumn = `${start - width + 1} / span ${width}`;
            return { ...key, el, width, start: start - width };
        });
    },

    keyOf(el) {
        return el && this.rows.flat().find((key) => key.el === el);
    },

    // The key at the highlight; right of the last name: the last name
    current() {
        const row = this.rows[this.at.row];
        return row.find((key) => this.at.col < key.start + key.width) || row.at(-1);
    },

    highlight(el) {
        const row = this.rows.findIndex((keys) => keys.some((key) => key.el === el));
        if (row < 0) return;
        this.at = { row, col: this.keyOf(el).start };
        this.markCurrent();
    },

    markCurrent() {
        this.root.querySelector('.is-at')?.classList.remove('is-at');
        this.current().el.classList.add('is-at');
    },

    // Left and right wrap around; up from the top row leaves the keyboard
    move(key) {
        const { row } = this.at;
        if (key === 'ArrowUp' || key === 'ArrowDown') {
            const next = row + (key === 'ArrowUp' ? -1 : 1);
            if (next === this.rows.length) return;
            if (next < 0 || !this.rows[next].length) {
                this.leave();
                return;
            }
            this.at.row = next;
        } else {
            const keys = this.rows[row];
            const step = key === 'ArrowLeft' ? -1 : 1;
            this.at.col = keys.at((keys.indexOf(this.current()) + step) % keys.length).start;
        }
        this.markCurrent();
    },

    isRepeatable: (key) => ['back', 'left', 'right'].includes(key.action),

    // Some mice and remotes send one press several times
    isBounce(id, time) {
        if (id !== this.last.id || time - this.last.time >= this.BOUNCE) return false;
        this.last.time = time;
        return true;
    },

    press(key, byDpad) {
        const { input } = this;
        input.focus();
        // Number fields have no cursor to read: typing goes to the end
        const end = input.selectionEnd ?? input.value.length;
        const start = input.selectionStart ?? end;
        if (key.name) {
            this.replace(key.name, 0, input.value.length);
            this.submit(byDpad);
        } else if (key.char) {
            this.replace(this.shift ? key.char.toUpperCase() : key.char, start, end);
        } else if (key.action === 'back') {
            this.replace('', start === end ? Math.max(0, start - 1) : start, end);
        } else if (key.action === 'clear') {
            this.replace('', 0, input.value.length);
        } else if (key.action === 'left' || key.action === 'right') {
            const to = Math.max(0, end + (key.action === 'left' ? -1 : 1));
            if (input.type !== 'number') input.setSelectionRange(to, to);
            this.update();
        } else if (key.action === 'close') {
            this.close();
        } else if (key.action === 'enter') {
            this.submit(byDpad);
        } else {
            this[key.action] = !this[key.action];  // shift, symbols
            this.render();
            this.update();
        }
    },

    replace(text, start, end) {
        const { input } = this;
        if (input.type === 'number') {
            if (/\D/.test(text)) return;
            input.value = input.value.slice(0, start) + text + input.value.slice(end);
        } else {
            input.setRangeText(text, start, end, 'end');
        }
        input.dispatchEvent(new Event('input', { bubbles: true }));
        this.update();
    },

    submit(byDpad) {
        const { input } = this;
        this.close();
        if (input.matches('.search-input')) this.showResults(byDpad);
        else input.form?.requestSubmit();
    },

    async showResults(focus) {
        window.mediaLibrary.handleSearch();
        await window.mediaLibrary.searchReady;
        const card = [...document.querySelectorAll('.media-grid .media-item')].find((el) => el.style.display !== 'none');
        if (focus && card) SpatialNavigation.focus(card);
    },

    leave() {
        if (this.input.matches('.search-input')) this.submit(true);
        else this.close();
    },

    onClick(e) {
        if (this.input && !this.root.contains(e.target) && e.target !== this.input) this.close();
        if (!this.on || !this.accepts(e.target)) return;
        if (e.target === this.input) this.update();  // the cursor moved
        else this.open(e.target);
    },

    onKeyDown(e) {
        if (e.ctrlKey || e.altKey || e.metaKey || document.querySelector('.stills-screensaver')) return;
        if (e.key === 'Enter' && this.isBounce('Enter', e.timeStamp)) {
            TvMode.stop(e);
        } else if (!this.input) {
            if (e.key !== 'Enter' || e.repeat || !this.on || !this.accepts(e.target) || e.target === this.typedInto) return;
            TvMode.stop(e);
            this.last = { id: 'Enter', time: e.timeStamp };
            this.open(e.target);
            if (e.target.type !== 'number') e.target.setSelectionRange(e.target.value.length, e.target.value.length);
            this.update();
        } else if (e.key.startsWith('Arrow')) {
            TvMode.stop(e);
            this.move(e.key);
        } else if (e.key === 'Enter') {
            TvMode.stop(e);
            const key = this.current();
            if (e.repeat && key.action !== 'back') return;
            if (!this.isRepeatable(key)) this.last = { id: 'Enter', time: e.timeStamp };
            this.press(key, true);
        } else if (['Escape', 'GoBack', 'BrowserBack'].includes(e.key)) {
            TvMode.stop(e);
            this.close();
        } else if (e.key === 'Tab') {
            this.close();
        }
    },

    // ===== Library search: dimmed and likely keys, names =====

    loadLibrary() {
        this.library ??= (async () => {
            const [index, names] = await Promise.all([`/search-index.json${this.VERSION}`, `/api/search-names${this.VERSION}`]
                .map(async (url) => (await fetch(url)).json()));
            const titles = Object.keys(index).map(foldText);
            const folded = names.map(foldText);
            return this.library = {
                texts: Object.values(index).map(foldText).join('\n'),
                names,
                folded,
                vocabulary: [[titles.join('\n'), this.TITLE_WEIGHT], [folded.join('\n'), 1]],
            };
        })();
        return Promise.resolve(this.library);
    },

    likelyNext(query) {
        const next = new RegExp(`(?<![\\p{L}\\d])${escapeRegExp(query)}([\\p{L}\\d])`, 'gu');
        const counts = {};
        this.library.vocabulary.forEach(([text, weight]) => {
            for (const [, char] of text.matchAll(next)) counts[char] = (counts[char] || 0) + weight;
        });
        return Object.keys(counts).sort((a, b) => counts[b] - counts[a]).slice(0, this.LIKELY);
    },

    // Shows the state of the keys for the text typed so far
    update() {
        if (!this.input) return;
        const { input, library } = this;
        const query = foldText(input.value).trimStart();
        const hints = this.isLibrary && library?.texts && query && input.selectionEnd === input.value.length;
        const likely = hints ? this.likelyNext(query) : [];
        const names = [];
        for (let i = 0; hints && i < library.names.length && names.length < this.COLS / 2; i++) {
            if (` ${library.folded[i]}`.includes(` ${query}`)) names.push({ name: library.names[i], text: library.names[i], width: 2 });
        }
        this.root.firstChild.replaceChildren();
        this.rows[0] = this.addKeys(this.root.firstChild, names);
        if (!this.rows[this.at.row].length) this.at.row++;
        this.rows.slice(1).flat().forEach(({ el, char, action }) => {
            if (char) {
                el.classList.toggle('is-dim', !!hints && !library.texts.includes(query + char));
                el.classList.toggle('is-likely', likely.includes(char));
                if (char !== ' ') el.textContent = this.shift ? char.toUpperCase() : char;
            } else {
                el.classList.toggle('is-on', action === 'shift' && this.shift);
            }
        });
        this.markCurrent();
    },
};
Osk.init();
window.Osk = Osk;
