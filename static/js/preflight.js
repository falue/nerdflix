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

    // Shows "<text> n/N" on a button, filled from the left as far as it got
    progress(button, text, checked, total) {
        button.textContent = `${text} ${checked}/${total}`;
        button.classList.add('progressing');
        button.style.setProperty('--progress', `${100 * checked / total}%`);
    },

    // "Split into folders" (a button with data-path): a folder with several films into a folder
    // per film (/api/split-folder). Resolves the new folder names, null if it failed.
    async split(button) {
        const label = button.textContent;
        button.disabled = true;
        button.textContent = 'Splitting…';
        const res = await fetch('/api/split-folder', {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path: button.dataset.path }),
        });
        const result = await res.json();
        if (res.ok) {
            button.textContent = `Split into ${result.folders.length} folders`;
            return result.folders;
        }
        showNotification(result.error || 'Splitting the folder failed', 'error');
        button.disabled = false;
        button.textContent = label;
        return null;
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
                            link.title = 'Show in Finder';
                            link.addEventListener('click', (e) => {
                                e.preventDefault();
                                fetch('/api/reveal', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ paths: item.paths }) });
                            });
                        } else {
                            li.textContent = item.text;
                        }
                        if (item.split?.length) {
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
                        this.progress(health, 'Cancel health check', 0, report.videos);
                        try {
                            report = { ...await this.run({ path: report.path, kind: report.kind, entries: report.entries, health: true },
                                (checked, total) => this.progress(health, 'Cancel health check', checked, total), run.signal),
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
