// Source check (scripts/preflight.py via /api/preflight) and the dialog with its report.
// Used when adding or checking a source (settings) and for titles new to the library.
const Preflight = {
    // check: {path, kind, entries?, health?}. Resolves the report; onProgress(checked, total) per
    // video. Throws on failure, an AbortError when `signal` cancels it.
    async run({ path, kind, entries = [], health = false }, onProgress, signal) {
        const params = new URLSearchParams({ path, kind });
        entries.forEach((entry) => params.append('entry', entry));
        if (health) params.set('health', '1');
        const res = await fetch(`/api/preflight?${params}`, { cache: 'no-store', signal });
        if (!res.ok) throw new Error((await res.json()).error || 'Checking the folder failed');
        // JSON lines: {checked, total} per video, then the report
        const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
        let buffer = '';
        let report;
        for (let chunk; !(chunk = await reader.read()).done;) {
            const lines = (buffer + chunk.value).split('\n');
            buffer = lines.pop();
            for (const event of lines.map((line) => JSON.parse(line))) {
                if (event.groups) report = event;
                else onProgress?.(event.checked, event.total);
            }
        }
        if (!report) throw new Error('Checking the folder failed');
        return report;
    },

    // Shows "<text> n/N" on a button, filled from the left as far as it got; a click cancels
    progress(button, text, checked, total) {
        button.textContent = `${text} ${checked}/${total}`;
        button.title = 'Click to cancel';
        button.classList.add('progressing');
        button.style.setProperty('--progress', `${100 * checked / total}%`);
    },

    // "Split into folders" (a button with data-path): a folder with several films into a folder
    // per film (/api/split-folder). Films there more than once and files of no film are asked
    // about first (askSplit). Resolves the new folder names, null if it failed or was cancelled.
    async split(button) {
        const label = button.textContent;
        const path = button.dataset.path;
        const failed = (error) => {
            showNotification(error || 'Splitting the folder failed', 'error');
            button.disabled = false;
            button.textContent = label;
            return null;
        };
        button.disabled = true;
        const preview = await fetch(`/api/split-folder?${new URLSearchParams({ path })}`, { cache: 'no-store' });
        const plan = await preview.json();
        if (!preview.ok) return failed(plan.error);
        const answer = plan.leftovers.length || Object.keys(plan.copies).length
            ? await this.askSplit(path, plan) : { leftovers: {}, trash_copies: [] };
        if (!answer) {
            button.disabled = false;
            return null;
        }
        button.textContent = 'Splitting…';
        const res = await fetch('/api/split-folder', {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path, ...answer }),
        });
        const result = await res.json();
        if (!res.ok) return failed(result.error);
        button.textContent = `Split into ${result.folders.length} folders`;
        return result.folders;
    },

    // A dialog over everything, with up to two tables of radio buttons:
    // - films there more than once: keep or trash each copy, the worse ones set to Trash (warned);
    //   one copy of each must stay
    // - files of no film as folded folders: "Trash" or a new folder each (a folder's sets all
    //   inside it); every file needs one
    // Resolves {leftovers: {relative path: 'trash' | folder name}, trash_copies: [relative path]},
    // null on cancel.
    askSplit(path, { folders, leftovers, copies }) {
        const add = (parent, tag, text, className) => {
            const el = parent.appendChild(document.createElement(tag));
            if (text) el.textContent = text;
            if (className) el.className = className;
            return el;
        };
        const table = (parent, columns) => {
            const t = add(parent, 'table', '', 'split-table');
            const head = add(add(t, 'thead'), 'tr');
            ['', ...columns].forEach((column) => add(head, 'th', column));
            return add(t, 'tbody');
        };
        // Outline icons (24px grid): a folder, closed or open, or a file by its type
        const FILE = 'M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8zM14 3v5h5';
        const ICONS = {
            folder: 'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z',
            open: 'M3 17V7a2 2 0 0 1 2-2h4l2 2h6a2 2 0 0 1 2 2v1M3 17a2 2 0 0 0 2 2h12l3-8H8z',
            video: `${FILE}M10 11v6l5-3z`,
            subtitle: `${FILE}M8 14h8M8 17h5`,
            image: `${FILE}M7 19l4-4 3 3 1.5-1.5L19 19M9.5 11.5h.01`,
            text: `${FILE}M8 12h8M8 15h8M8 18h5`,
            file: FILE,
        };
        const TYPES = [
            ['video', /\.(mkv|mp4|m4v|avi|mov|wmv|webm|mpe?g|ts|flv)$/i],
            ['subtitle', /\.(srt|vtt|ass|ssa|sub|idx|sup)$/i],
            ['image', /\.(jpe?g|png|gif|webp|bmp|tbn)$/i],
            ['text', /\.(txt|nfo|md|url|html?)$/i],
        ];
        const icon = (kind) => {
            const span = document.createElement('span');
            span.className = 'split-icon';
            span.innerHTML = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${ICONS[kind]}"/></svg>`;
            return span;
        };
        // A long name shortened in the middle ("Army of Darkn…264.YIFY.mp4"), whole in its tooltip,
        // after the icon of its type (`kind`: else from its name) and `before` ([text, class])
        const middle = (parent, text, kind = TYPES.find(([, type]) => type.test(text))?.[0] || 'file', before = []) => {
            const box = add(parent, 'span', '', 'split-name');
            box.title = text;
            box.append(icon(kind));
            before.forEach(([part, className]) => add(box, 'span', part, className));
            const tail = Math.min(16, Math.floor(text.length / 2));
            add(box, 'span', text.slice(0, -tail), 'split-name-start');
            add(box, 'span', text.slice(-tail), 'split-name-end');
            return box;
        };
        const radio = (td, name, label, onChange) => {
            const box = add(td, 'input', '', 'focusable');
            box.type = 'radio';
            box.name = name;
            box.setAttribute('aria-label', label);
            box.addEventListener('change', onChange);
            return box;
        };
        const backdrop = add(document.body, 'div', '', 'nf-modal-backdrop');
        const modal = add(backdrop, 'div', '', 'nf-modal split-dialog');
        add(modal, 'h3', 'Before splitting');
        const folderName = path.split(/[\\/]/).pop();
        const update = [];  // redraws of the tables
        const ready = [];   // checks that must pass to split

        // Films there more than once: the best copy (first) kept, the others to the Trash
        const trash = new Set(Object.values(copies).flatMap((videos) => videos.slice(1).map((v) => v.file)));
        if (Object.keys(copies).length) {
            add(modal, 'p', `⚠ Some films are in "${folderName}" more than once. What to do?`, 'split-intro');
            const body = table(modal, ['Keep', 'Trash']);
            Object.entries(copies).forEach(([film, videos], n) => {
                add(add(body, 'tr'), 'td', film, 'split-film').colSpan = 3;
                const boxes = videos.map((video) => {
                    const tr = add(body, 'tr');
                    const name = add(tr, 'td');
                    name.style.paddingLeft = '22px';
                    middle(name, video.file.split('/').pop(), 'video', [[video.quality, 'split-quality'], [video.size, 'split-size']]);
                    return ['keep', 'trash'].map((action) => radio(add(tr, 'td'), `split-copy-${n}-${video.file}`,
                        action === 'keep' ? 'Keep' : 'Trash', () => {
                            trash[action === 'trash' ? 'add' : 'delete'](video.file);
                            redraw();
                        }));
                });
                update.push(() => videos.forEach((video, i) => {
                    boxes[i][0].checked = !trash.has(video.file);
                    boxes[i][1].checked = trash.has(video.file);
                }));
                ready.push(() => videos.some((video) => !trash.has(video.file)));
            });
        }

        // Files of no film; .nfo and .jpg (metadata, covers) set to Trash already
        const choice = new Map(leftovers.map((file) => [file, /\.(nfo|jpe?g)$/i.test(file) ? 'trash' : null]));
        if (leftovers.length) {
            const actions = ['trash', ...folders];
            // Rows in tree order: folders before files; a folder row knows its files
            const rows = [];
            const tree = {};
            leftovers.forEach((file) => {
                let node = tree;
                file.split('/').slice(0, -1).forEach((part) => { node = node[part] ??= {}; });
                node[file.split('/').pop()] = file;
            });
            const walk = (node, depth, parent) => Object.entries(node)
                .sort(([a, x], [b, y]) => (typeof x === 'string') - (typeof y === 'string') || a.localeCompare(b))
                .flatMap(([name, child]) => {
                    const row = { name, depth, parent, isFile: typeof child === 'string' };
                    rows.push(row);
                    row.files = row.isFile ? [child] : walk(child, depth + 1, row);
                    return row.files;
                });
            walk(tree, 0, null);
            add(modal, 'p', `The following files and folders in "${folderName}" belong to none of the films specifically. What to do?`, 'split-intro');
            const body = table(modal, actions.map((action) => (action === 'trash' ? 'Trash' : `→ ${action}`)));
            const hidden = (row) => row.parent && (!row.parent.open || hidden(row.parent));
            const common = (row) => {
                const first = choice.get(row.files[0]);
                return row.files.every((file) => choice.get(file) === first) ? first : null;
            };
            rows.forEach((row, i) => {
                row.tr = add(body, 'tr');
                const name = add(row.tr, 'td');
                name.style.paddingLeft = `${row.depth * 18 + 4}px`;
                if (row.isFile) {
                    middle(name, row.name);
                } else {
                    const toggle = add(name, 'button', '', 'split-folder-toggle focusable');
                    toggle.type = 'button';
                    const label = middle(toggle, `${row.name}/`, 'folder');
                    toggle.addEventListener('click', () => {
                        row.open = !row.open;
                        label.querySelector('.split-icon').replaceWith(icon(row.open ? 'open' : 'folder'));
                        redraw();
                    });
                }
                row.boxes = actions.map((action) => radio(add(row.tr, 'td'), `split-row-${i}`,
                    action === 'trash' ? 'Trash' : `Move to ${action}`, () => {
                        row.files.forEach((file) => choice.set(file, action));
                        redraw();
                    }));
            });
            update.push(() => rows.forEach((row) => {
                row.tr.hidden = hidden(row);
                const action = common(row);
                // A folder whose files went different ways has no choice of its own
                const mixed = new Set(row.files.map((file) => choice.get(file))).size > 1;
                row.boxes.forEach((box, i) => {
                    box.checked = actions[i] === action;
                    box.disabled = mixed;
                });
            }));
            ready.push(() => ![...choice.values()].includes(null));
        }

        const buttons = add(modal, 'div', '', 'btn-group');
        const split = add(buttons, 'button', 'Split', 'btn btn-primary focusable');
        const cancel = add(buttons, 'button', 'Cancel', 'btn focusable');
        const redraw = () => {
            update.forEach((draw) => draw());
            split.disabled = !ready.every((check) => check());
        };
        redraw();
        requestAnimationFrame(() => backdrop.classList.add('is-open'));
        return new Promise((resolve) => {
            const close = (result) => {
                backdrop.remove();
                resolve(result);
            };
            split.addEventListener('click', () => close({ leftovers: Object.fromEntries(choice), trash_copies: [...trash] }));
            cancel.addEventListener('click', () => close(null));
            backdrop.addEventListener('click', (e) => { if (e.target === backdrop) close(null); });
            backdrop.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(null); });
            cancel.focus();
        });
    },

    // Resolves true for "Add" (adding: a source is about to be added), else false.
    // errorsOnly: warnings are not shown. Healthy files (after the health check) get a checkmark. "Check health" runs the check again with the
    // health check and shows its report in the same dialog.
    show(report, { title = 'Media check', adding = false, errorsOnly = false } = {}) {
        return new Promise((resolve) => {
            const modal = openModal(title, '');
            const body = modal.querySelector('.nf-modal-body');
            body.classList.add('source-preflight');
            let run = null;  // AbortController of the running health check
            const done = (result) => {
                run?.abort();
                closeModal();
                resolve(result);
            };
            modal.addEventListener('click', (e) => { if (e.target === modal) done(false); });

            const add = (parent, tag, text, className) => {
                const el = parent.appendChild(document.createElement(tag));
                if (text) el.textContent = text;
                if (className) el.className = className;
                return el;
            };
            const render = () => {
                body.replaceChildren();
                const problems = report.groups.filter((group) => group.level === 'error' || (!errorsOnly && group.level === 'warn'));
                add(body, 'p', `${report.path}: ${report.titles} titles, ${report.videos} videos${report.health ? ', health checked' : ''}`);
                if (!problems.length) add(body, 'p', 'No problems found.');
                [...problems, ...report.groups.filter((group) => group.level === 'ok' || (!errorsOnly && group.level === 'note'))].forEach((group) => {
                    const section = add(body, 'div', '', `preflight-${group.level}`);
                    add(section, 'h4', `${group.label}: ${group.items.length}`);
                    if (group.solution) add(section, 'p', group.solution);
                    const details = add(section, 'details');
                    details.open = group.items.length <= 10;
                    add(details, 'summary', 'Show all', 'focusable');
                    const list = add(details, 'ul');
                    group.items.forEach((item) => {
                        const li = add(list, 'li');
                        if (report.can_reveal && item.paths.length) {
                            const link = add(li, 'a', item.text, 'focusable');
                            link.href = '#';
                            link.title = 'Show in its folder';
                            link.addEventListener('click', (e) => {
                                e.preventDefault();
                                fetch('/api/reveal', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ paths: item.paths }) });
                            });
                        } else {
                            li.textContent = item.text;
                        }
                        if (item.split?.length && CAN_MANAGE) {
                            const split = add(li, 'button', 'Split into folders', 'btn btn-sm focusable split-folder');
                            split.dataset.path = item.paths[0];
                            split.title = item.split.join('\n');
                            split.addEventListener('click', () => this.split(split));
                        }
                    });
                });

                const buttons = add(body, 'div', '', 'btn-group');
                if (!report.health && report.videos) {
                    const health = add(buttons, 'button', 'Check health of the video files', 'btn focusable');
                    health.addEventListener('click', async () => {
                        if (run) return run.abort();
                        run = new AbortController();
                        this.progress(health, 'Checking health…', 0, report.videos);
                        try {
                            report = { ...await this.run({ path: report.path, kind: report.kind, entries: report.entries, health: true },
                                (checked, total) => this.progress(health, 'Checking health…', checked, total), run.signal),
                                entries: report.entries };
                            run = null;
                            render();
                        } catch (e) {
                            run = null;
                            health.classList.remove('progressing');
                            health.textContent = 'Check health of the video files';
                            if (e.name !== 'AbortError') showNotification(e.message, 'error');
                        }
                    });
                }
                if (problems.some((group) => group.naming)) {
                    const help = add(buttons, 'button', 'Naming conventions', 'btn focusable');
                    help.addEventListener('click', () => document.getElementById('naming-dialog').showModal());
                }
                const close = add(buttons, 'button', adding ? 'Abort' : 'Close', 'btn focusable');
                close.addEventListener('click', () => done(false));
                if (adding) {
                    const ok = add(buttons, 'button', problems.length ? 'Add anyway' : 'Add', 'btn btn-primary focusable');
                    ok.addEventListener('click', () => done(true));
                }
                if (window.SpatialNavigation) SpatialNavigation.makeFocusable();
                buttons.lastElementChild.focus();
            };
            render();
        });
    },
};
window.Preflight = Preflight;
