// Media Library Core JavaScript
// This file contains the core media library functionality including:
// - Media item management and navigation
// - Search and filtering
// - Progress tracking (localStorage)
// - Watchlist management

// Filter selects above the grid, by their name (also the URL parameter)
const FILTER_NAMES = ['type', 'genre', 'year', 'rating', 'watched', 'source'];

// Search text: lowercase and without accents ("Almodóvar" is found by "almodovar")
const PLAIN_LETTERS = { ø: 'o', ł: 'l', đ: 'd', ß: 'ss', æ: 'ae', œ: 'oe' };
function foldText(text) {
    return text.toLowerCase().normalize('NFD').replace(/\p{M}/gu, '').replace(/[øłđßæœ]/g, (c) => PLAIN_LETTERS[c]);
}

function escapeRegExp(text) {
    return text.replace(/[\\^$.*+?()[\]{}|/]/g, '\\$&');
}

class MediaLibrary {
    constructor() {
        this.currentMedia = null;
        this.video = null;
        this.lastWinner = null;         // card the dice picked last
        this.cardInfo = new Map();      // card element -> { title, alt, search } (foldText)
        this.orderDirty = false;        // cards are not in their original order
        this.viewSearch = '';           // URL parameters of the view shown
        this.searchDebounce = null;     // timer: filters once typing pauses
        this.searchLoaded = false;      // search-index.json applied to cardInfo
        this.searchReady = Promise.resolve();
        // console.log('MediaLibrary initialized');
        this.init();
    }
    
    init() {
        // console.log('Setting up event listeners');
        this.setupEventListeners();
        this.loadUserProgress();
        this.initSearchAndFiltersFromUrl();
        this.markAvailableLetters();
        this.trackLetter();
    }
    
    setupEventListeners() {
        // console.log('Looking for media items...');
        // Media item clicks
        const mediaItems = document.querySelectorAll('.media-item');
        console.log(`Found ${mediaItems.length} media items`);
        
        mediaItems.forEach((item, index) => {
            // Remember initial (alphabetic) DOM order so we can restore it
            // after "Recent" sorting is applied.
            if (item.dataset.origIndex === undefined) {
                item.dataset.origIndex = String(index);
            }
            this.cardInfo.set(item, {
                title: foldText(item.querySelector('.media-title')?.getAttribute('title') || ''),
                alt: foldText(item.dataset.altTitle || ''),  // the other-language title
                search: '',
            });
            // console.log(`Setting up click for item ${index}: ${item.dataset.mediaId}`);
            item.addEventListener('click', (e) => {
                if (e.target && e.target.closest && e.target.closest('a')) {
                    return;
                }
                e.preventDefault();
                // TV mode: the caption opens Info, the poster plays
                this.handleMediaClick(item.dataset.mediaType, item.dataset.folder, !!e.target.closest('.media-info'));
            });
        });
        
        this.searchReady = this.loadSearchIndex();

        // Navigation link handlers for soft navigation
        this.setupNavigationHandlers();
        
        // Video player controls
        this.video = document.querySelector('video');
        
        // Set current media ID if on media page
        this.setCurrentMediaFromPage();
    }
    
    setupNavigationHandlers() {
        // Only setup soft navigation on index page
        if (!window.location.pathname.includes('index.html')) {
            return;
        }
        
        const navLinks = document.querySelectorAll('nav a');
        navLinks.forEach(link => {
            link.addEventListener('click', (e) => {
                const href = link.getAttribute('href');
                if (href && href.includes('/index.html')) {
                    // Check if we're already on the main index page
                    const currentPath = window.location.pathname;
                    const isOnMainIndex = currentPath === '/' || currentPath === '/index.html';
                    
                    if (isOnMainIndex && !window.statusClient?.libraryUpdated) {
                        // We're on the main index, so apply filters locally
                        e.preventDefault();
                        this.handleNavigationClick(href);
                    } else {
                        // We're on another page (like series/movie page), so navigate normally
                        // The navigation will work as expected with URL parameters
                        return; // Allow normal navigation
                    }
                } else {
                    // For non-index pages, allow normal navigation
                    return; // Allow normal navigation
                }
            });
        });
        
        // Handle mobile navigation dropdown
        const mobileNav = document.querySelector('.mobile-nav');
        if (mobileNav) {
            mobileNav.addEventListener('change', (e) => {
                const value = e.target.value;
                if (value && value.includes('/index.html')) {
                    // Check if we're already on the main index page
                    const currentPath = window.location.pathname;
                    const isOnMainIndex = currentPath === '/' || currentPath === '/index.html';
                    
                    if (isOnMainIndex && !window.statusClient?.libraryUpdated) {
                        // We're on the main index, so apply filters locally
                        e.preventDefault();
                        this.handleNavigationClick(value);
                    } else {
                        // We're on another page, so navigate normally
                        return; // Allow normal navigation
                    }
                } else if (value) {
                    return; // Allow normal navigation
                }
            });
        }
    }
    
    handleNavigationClick(href) {
        const url = new URL(href, location.origin);
        const q = (document.querySelector('.search-input')?.value || '').trim();
        // A typed search stays; the watchlist and recent views are not searched
        if (q && !url.searchParams.has('watchlist') && !url.searchParams.has('recent')) url.searchParams.set('q', q);
        if (url.search !== location.search) history.pushState({}, '', url);
        this.applyUrlView();
    }

    // Highlights the nav link of the view in the URL
    markNavLink() {
        const params = new URLSearchParams(location.search);
        const id = params.has('watchlist') ? 'watchlist-link' : params.has('recent') ? 'recent-link'
            : params.has('type') ? `${params.get('type')}-link` : params.get('watched') === 'in_progress' ? 'progress-link'
            : params.toString() ? '' : 'library-link';
        document.querySelectorAll('nav a').forEach((link) => link.classList.toggle('active', link.id === id));
    }

    setCurrentMediaFromPage() {
        // Use the media ID set by the template
        if (window.currentMediaId) {
            this.currentMedia = window.currentMediaId;
            console.log(`Set current media to: ${this.currentMedia}`);
            
            // Load progress for this media
            this.loadProgress(this.currentMedia);
        } else {
            // Fallback to URL parsing for older pages
            const path = window.location.pathname;
            
            if (path.includes('/media/movies/') || path.includes('/media/series/')) {
                // Extract folder name from URL path
                const pathParts = path.split('/');
                let mediaId = null;
                
                // Handle both /media/movies/Movie Name/ and /media/movies/Movie Name/index.html
                if (pathParts.length >= 4) {
                    const mediaTypeIndex = pathParts.indexOf('media') + 1;
                    if (mediaTypeIndex > 0 && pathParts.length > mediaTypeIndex + 1) {
                        mediaId = decodeURIComponent(pathParts[mediaTypeIndex + 1]);
                    }
                }
                
                if (mediaId) {
                    this.currentMedia = mediaId;
                    console.log(`Set current media to: ${mediaId} (fallback)`);
                    
                    // Load progress for this media
                    this.loadProgress(mediaId);
                }
            }
        }
    }
    
    // Opens the title page; in TV mode it plays (#play) unless `info`
    handleMediaClick(mediaType, folder, info = false, episode = '') {
        const page = `/media/${mediaType === 'series' ? 'series' : 'movies'}/${encodeURIComponent(folder)}/${episode ? `${episode.toLowerCase()}.html` : ''}`;
        window.location.href = window.TvMode?.on && !info ? `${page}#play` : page;
    }

    // Letter button of a card: the first letter of its sort title (accents dropped), "0" for a digit, else "#"
    cardLetter(card) {
        const ch = card.dataset.sort.trim().charAt(0).normalize('NFD').charAt(0).toLowerCase();
        return /[a-z]/.test(ch) ? ch : /\d/.test(ch) ? '0' : '#';
    }

    markAvailableLetters() {
        const available = new Set();
        document.querySelectorAll('.media-item').forEach((card) => available.add(this.cardLetter(card)));
        document.querySelectorAll('.filters.letters .letter').forEach(btn => {
            if (!available.has(btn.dataset.letter)) {
                btn.classList.remove('focusable');
                btn.classList.add('disabled');
                btn.setAttribute('tabindex', '-1');
                btn.setAttribute('aria-disabled', 'true');
                btn.removeAttribute('onclick');
            }
        });
    }

    // The filters' values ({type, genre, year, watched, source}; '' = any)
    selectedFilters() {
        return Object.fromEntries(FILTER_NAMES.map((name) => [name, document.querySelector(`.filters [name="${name}"]`)?.value || '']));
    }

    setFilters(valueOf) {
        FILTER_NAMES.forEach((name) => {
            const field = document.querySelector(`.filters [name="${name}"]`);
            if (field) field.value = valueOf(name);
        });
        this.showRating();
    }

    // Filters the grid by search text `q` and the selects, and puts both in the URL
    filterBy(q) {
        const filters = { q, ...this.selectedFilters() };
        this.updateFilterCount();
        this.updateUrlParams(filters);
        this.applySearchAndFilters(filters);
    }

    // Cards shown by the filters, in grid order
    visibleCards() {
        return [...document.querySelectorAll('.media-grid .media-item')].filter((card) => card.style.display !== 'none');
    }

    // Letter rail: scrolls to the first shown card with that letter
    jumpToLetter(letter) {
        const card = this.visibleCards().find((card) => this.cardLetter(card) === letter);
        if (!card) return;
        card.scrollIntoView({ block: 'start', behavior: 'smooth' });
        if (window.TvMode?.on) card.focus({ preventScroll: true });
    }

    // Letter rail: highlights the letter of the first card below the header while scrolling
    trackLetter() {
        const buttons = document.querySelectorAll('.filters.letters .letter');
        if (!buttons.length) return;
        let pending = false;
        const update = () => {
            pending = false;
            const top = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--header-h')) || 0;
            const cards = this.visibleCards();
            // Cards are in rows from top to bottom: binary search for the first one not above the header
            let lo = 0, hi = cards.length;
            while (lo < hi) {
                const mid = (lo + hi) >> 1;
                if (cards[mid].getBoundingClientRect().bottom > top) hi = mid;
                else lo = mid + 1;
            }
            const letter = cards[lo] && this.cardLetter(cards[lo]);
            buttons.forEach((btn) => btn.classList.toggle('current', btn.dataset.letter === letter));
        };
        const schedule = () => {
            if (!pending) requestAnimationFrame(update);
            pending = true;
        };
        document.addEventListener('scroll', schedule, { capture: true, passive: true });
        window.addEventListener('resize', schedule);
        schedule();
    }

    handleSearch() {
        clearTimeout(this.searchDebounce);  // a second search would move the cards and drop their focus
        const q = (document.querySelector('.search-input')?.value || '').trim();
        this.filterBy(q);
        this.updateClearSearchVisibility(q);
    }

    clearSearch() {
        const searchInput = document.querySelector('.search-input');
        if (searchInput) searchInput.value = '';
        this.filterBy('');
        this.updateClearSearchVisibility('');
    }

    clearFilters() {
        this.setFilters(() => '');
        this.filterBy((document.querySelector('.search-input')?.value || '').trim());
    }

    // TV and desktop with the search in the header: the filters show on demand
    toggleFilters() {
        document.querySelector('.search-section').classList.toggle('filters-open');
    }

    // ===== Rating filter: the menu's stars and up / down set the field `rating` =====

    initRating() {
        const slider = document.querySelector('.star-slider');
        if (!slider) return;
        const apply = () => {
            this.readRating();
            this.handleSearch();
        };
        let before;  // value at the press; null once the drag changed it
        slider.addEventListener('pointerdown', () => { before = slider.value; });
        slider.addEventListener('input', () => {
            before = null;
            apply();
        });
        slider.addEventListener('click', () => {
            if (slider.value !== before) return;
            slider.value = 0;  // the same star again
            apply();
        });
        const direction = document.querySelector('.star-direction');
        direction.addEventListener('change', apply);

        // Remote and arrow keys in the menu: left and right change the stars, OK or down goes
        // on to up / down; moving out of the menu closes it (the focus returns to the button)
        const button = document.querySelector('.rating-button');
        const menu = document.getElementById('rating-menu');
        button.addEventListener('sn:enter-down', (e) => e.stopPropagation());  // the browser's own Enter opens it
        slider.addEventListener('sn:enter-down', (e) => {
            e.stopPropagation();
            direction.focus();
        });
        slider.addEventListener('sn:willmove', (e) => {
            e.preventDefault();
            if (e.detail.direction === 'down') direction.focus();
            else if (e.detail.direction === 'up') menu.hidePopover();
            else {
                if (e.detail.direction === 'left') slider.stepDown();
                else slider.stepUp();
                apply();
            }
        });
        direction.addEventListener('sn:willmove', (e) => {
            e.preventDefault();
            if (e.detail.direction === 'left') slider.focus();
            else if (e.detail.direction !== 'right') menu.hidePopover();
        });
    }

    readRating() {
        const slider = document.querySelector('.star-slider');
        const down = document.querySelector('.star-direction').value === 'down';
        const stars = Number(slider.value);
        const label = document.querySelector('.rating-button .stars');
        [slider, label].forEach((el) => el.style.setProperty('--stars', stars));
        label.hidden = !stars;
        document.querySelector('.rating-text').textContent = stars ? `and ${down ? 'down' : 'up'}` : 'All Ratings';
        document.querySelector('.filters [name="rating"]').value = stars * (down ? -1 : 1) || '';
    }

    showRating() {
        const slider = document.querySelector('.star-slider');
        if (!slider) return;
        const rating = Number(document.querySelector('.filters [name="rating"]').value) || 0;
        slider.value = Math.abs(rating);
        document.querySelector('.star-direction').value = rating < 0 ? 'down' : 'up';
        this.readRating();
    }

    // Number of active filters, on the "Filters" button
    updateFilterCount() {
        const count = document.querySelector('.filter-count');
        if (count) count.textContent = Object.values(this.selectedFilters()).filter(Boolean).length || '';
    }

    updateClearSearchVisibility(q) {
        const btn = document.querySelector('#clear-search-btn');
        if (!btn) return;
        btn.style.display = q ? 'block' : 'none';
    }

    initSearchAndFiltersFromUrl() {
        const searchInput = document.querySelector('.search-input');

        if (searchInput) {
            searchInput.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') {
                    this.handleSearch();
                }
            });
            searchInput.addEventListener('input', (e) => {
                const val = (e.target.value || '').trim();
                this.updateClearSearchVisibility(val);
                // Filter once typing pauses, not on every keystroke
                clearTimeout(this.searchDebounce);
                this.searchDebounce = setTimeout(() => this.onSearchInput(val), 150);
            });
        }
        document.querySelectorAll('.filters select[name]').forEach((select) => select.addEventListener('change', () => this.handleSearch()));
        this.initRating();
        // A roll's result stays until a click anywhere but on its cards or the dice, Escape, or
        // Back (the TV remote's too): the winner has its own history entry
        document.addEventListener('click', (e) => {
            if (!e.target.closest('.media-grid.dice-confetti .media-item, .dice-btn')) this.leaveDice();
        });
        // A remote's Back sent as Escape must not also go back a page
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && this.leaveDice()) e.preventDefault(); });
        window.addEventListener('popstate', () => {
            if (!this.leaveDice() && location.search !== this.viewSearch) this.applyUrlView();
        });
        this.applyUrlView();
    }

    onSearchInput(val) {
        if (val.length >= 2) {
            this.handleSearch();
        } else if (val.length === 0) {
            this.clearSearch();
        } else {
            this.filterBy('');
        }
        window.scrollTo(0, 0);  // new results from the top
    }

    // Shows the view in the URL: at page load, after a nav link and on Back
    applyUrlView() {
        const params = new URLSearchParams(location.search);
        const q = (params.get('q') || '').trim();
        this.viewSearch = location.search;
        this.markNavLink();
        const searchInput = document.querySelector('.search-input');
        if (!searchInput) return;  // a page without the grid
        clearTimeout(this.searchDebounce);
        searchInput.value = q;
        this.setFilters((name) => (params.get(name) || '').trim());
        this.updateClearSearchVisibility(q);
        this.updateFilterCount();
        if (params.has('watchlist')) {
            this.applyWatchlistFilter();
        } else {
            this.applySearchAndFilters({ q, ...this.selectedFilters() });
            if (params.has('recent')) this.applyRecentSorting();
        }
    }

    applyWatchlistFilter() {
        const mediaGrid = document.querySelector('.media-grid');
        if (!mediaGrid) return;
        
        // Remove any dice effects when filtering
        mediaGrid.classList.remove('wheel-of-the-worst', 'dice-confetti');
        // Restore alphabetic order in case "Recent" sorting was previously applied
        // (this also removes any previously created episode clones)
        this.restoreOriginalOrder();
        
        const mediaItems = Array.from(mediaGrid.querySelectorAll('.media-item:not([data-episode-clone="true"])'));
        const watchlistData = this.getWatchlistData();
        const watchlistKeys = Object.keys(watchlistData).filter(k => watchlistData[k] === true);
        let found = 0;
        
        mediaItems.forEach(item => {
            const mediaId = item.dataset.mediaId;
            const mediaType = item.dataset.mediaType;
            
            // For series, also look for per-episode watchlist keys like "<tmdbId>-S01E01"
            if (mediaType === 'series') {
                const prefix = `${mediaId}-`;
                const episodeKeys = watchlistKeys.filter(k => k.startsWith(prefix));
                const hasBareSeries = watchlistData[mediaId] === true;
                
                if (hasBareSeries) {
                    item.style.display = '';
                    found++;
                } else {
                    item.style.display = 'none';
                }
                
                // Insert a cloned card for each watchlisted episode that links to the episode page.
                if (episodeKeys.length) this.orderDirty = true;
                episodeKeys.forEach(key => {
                    const ep = key.substring(prefix.length); // e.g. "S01E01"
                    const clone = this.buildEpisodeClone(item, ep);
                    item.parentNode.insertBefore(clone, item.nextSibling);
                    found++;
                });
            } else {
                const isInWatchlist = watchlistData[mediaId] === true;
                if (isInWatchlist) {
                    item.style.display = '';
                    found++;
                } else {
                    item.style.display = 'none';
                }
            }
        });
        
        // Update found count
        const foundCount = document.querySelector('.found-count');
        if (found > 0) {
            foundCount.textContent = `${found} watchlist items`;
            document.getElementById('nothingFound').style.display = 'none';
        } else {
            foundCount.textContent = '0 watchlist items';
            document.getElementById('nothingFound').style.display = 'block';
            document.getElementById('nothingFoundLink').style.display = 'none';
        }
    }

    // Watchlist view: every listed title onto the internal drive; of a series with only
    // episodes listed, those episodes
    takeAlongWatchlist() {
        const titles = {};
        this.visibleCards().forEach((card) => {
            const { mediaType: type, folder: id, episode } = card.dataset;
            const title = titles[`${type}/${id}`] ||= { type, id, episodes: [] };
            if (!episode) title.whole = true;
            else title.episodes.push(episode);
        });
        if (!Object.keys(titles).length) return this.showNotification('The watchlist is empty');
        takeAlong(...Object.values(titles).map(({ type, id, episodes, whole }) => whole ? { type, id } : { type, id, episodes }));
    }

    // Card for one episode of a series card (watchlist, in progress)
    buildEpisodeClone(item, ep) {
        const clone = item.cloneNode(true);
        clone.dataset.episodeClone = 'true';
        clone.dataset.episode = ep;
        clone.dataset.mediaId = `${item.dataset.mediaId}-${ep}`;
        clone.style.display = '';
        
        // Show the episode identifier on the card
        const titleEl = clone.querySelector('.media-title');
        if (titleEl) {
            const original = titleEl.textContent;
            titleEl.textContent = `${original} — ${ep}`;
            titleEl.setAttribute('title', `${original} — ${ep}`);
        }
        const badge = clone.querySelector('.series-badge');
        if (badge) badge.textContent = ep;
        
        // Cloned nodes do not inherit attached event listeners: this one opens the episode
        clone.addEventListener('click', (e) => {
            if (e.target.closest('a')) return;
            e.preventDefault();
            e.stopPropagation();
            this.handleMediaClick('series', item.dataset.folder, !!e.target.closest('.media-info'), ep);
        });
        
        return clone;
    }

    // In progress: [card, lastUpdated] for an unfinished movie; for a series a card of the
    // episode to resume or the next unwatched one after the last finished; else null
    inProgressCard(item, progress) {
        const done = (key) => progress[key]?.watched;
        const id = item.dataset.mediaId;
        if (item.dataset.mediaType !== 'series') {
            return progress[id]?.percentage > 0 && !done(id) ? [item, progress[id].lastUpdated] : null;
        }
        const episodes = item.dataset.episodes.split(' ').filter(Boolean);
        const last = episodes.reduce((a, ep) => (progress[`${id}-${ep}`]?.lastUpdated || '') > (progress[`${id}-${a}`]?.lastUpdated || '') ? ep : a, null);
        if (!progress[`${id}-${last}`]) return null;
        const ep = done(`${id}-${last}`) ? episodes.slice(episodes.indexOf(last) + 1).find((e) => !done(`${id}-${e}`)) : last;
        if (!ep) return null;
        const clone = this.buildEpisodeClone(item, ep);
        clone.classList.remove('watched');
        clone.querySelector('.progress-bar-item').style.width = `${progress[`${id}-${ep}`]?.percentage || 0}%`;
        return [clone, progress[`${id}-${last}`].lastUpdated];
    }
    
    // Per-card search text (cast, crew, plot, ...) lives in one cached JSON
    // file instead of a data attribute on every card.
    async loadSearchIndex() {
        const url = document.querySelector('.media-grid')?.dataset.searchIndex;
        if (!url) return;
        try {
            const index = await (await fetch(url)).json();
            this.cardInfo.forEach((info, el) => {
                info.search = foldText(index[el.dataset.folder] || '');
            });
        } catch (e) {
            console.warn('Search index unavailable, searching titles only:', e);
        } finally {
            this.searchLoaded = true;
        }
    }

    // Episode cards and collection headings added by the watchlist, in progress and search views
    removeEpisodeClones() {
        document.querySelectorAll('.media-grid :is([data-episode-clone="true"], .grid-heading)').forEach(el => el.remove());
    }

    // Search: the ranked results in groups: each collection whose name has the query (2 or
    // more shown films, in release order), title matches (shown title, then the other-language
    // one), the rest. Under headings when more than one group has results.
    addResultGroups(grid, cards, query) {
        const rows = new Map();  // collection -> cards, best ranked collection first
        cards.forEach((card) => {
            const name = card.dataset.collection;
            if (name && foldText(name).includes(query)) rows.set(name, [...(rows.get(name) || []), card]);
        });
        const groups = [...rows].filter(([, films]) => films.length > 1).map(([name, films]) =>
            [name, films.sort((a, b) => a.dataset.release.localeCompare(b.dataset.release)), 'Collection']);
        const inRows = new Set(groups.flatMap(([, films]) => films));
        const rest = cards.filter((card) => !inRows.has(card));
        groups.push(['Title matches', [...rest.filter((c) => c.dataset.match === 'title'), ...rest.filter((c) => c.dataset.match === 'alt')]],
                    ['All results', rest.filter((c) => !c.dataset.match)]);
        const shown = groups.filter(([, films]) => films.length);
        shown.forEach(([title, films, kind]) => {
            if (shown.length > 1) {
                const heading = Object.assign(document.createElement('h2'), { className: 'section-title grid-heading', textContent: title });
                if (kind) heading.append(' · ', Object.assign(document.createElement('span'), { className: 'muted', textContent: kind }));
                grid.append(heading);
            }
            films.forEach((card) => grid.append(card));
        });
    }

    restoreOriginalOrder() {
        // Only the sorted views (recent, search ranking, in progress, watchlist) move cards
        if (!this.orderDirty) return;
        this.orderDirty = false;
        const mediaGrid = document.querySelector('.media-grid');
        if (!mediaGrid) return;
        this.removeEpisodeClones();
        const items = Array.from(mediaGrid.querySelectorAll('.media-item'));
        if (items.length === 0) return;
        if (items[0].dataset.origIndex === undefined) return;
        items.sort((a, b) => {
            const ai = parseInt(a.dataset.origIndex, 10) || 0;
            const bi = parseInt(b.dataset.origIndex, 10) || 0;
            return ai - bi;
        });
        items.forEach(item => mediaGrid.appendChild(item));
    }

    applyRecentSorting() {
        const mediaGrid = document.querySelector('.media-grid');
        if (!mediaGrid) return;
        
        // Remove any dice effects when sorting
        mediaGrid.classList.remove('wheel-of-the-worst', 'dice-confetti');
        
        const mediaItems = Array.from(mediaGrid.querySelectorAll('.media-item'));
        
        // Sort items by added_at timestamp (newest first)
        mediaItems.sort((a, b) => {
            const aAddedAt = a.dataset.addedAt || '';
            const bAddedAt = b.dataset.addedAt || '';
            
            if (!aAddedAt && !bAddedAt) return 0;
            if (!aAddedAt) return 1;  // Items without dates go to the end
            if (!bAddedAt) return -1; // Items without dates go to the end
            
            // Compare ISO timestamps
            return new Date(bAddedAt) - new Date(aAddedAt);
        });
        
        // Clear and re-append sorted items
        mediaGrid.innerHTML = '';
        mediaItems.forEach(item => mediaGrid.appendChild(item));
        this.orderDirty = true;
        
        // Update found count to show total items
        const foundCount = document.querySelector('.found-count');
        if (foundCount) {
            foundCount.textContent = `${mediaItems.length} items (recently added)`;
        }
        
        // Hide "nothing found" message
        const nothingFound = document.getElementById('nothingFound');
        if (nothingFound) {
            nothingFound.style.display = 'none';
        }
    }

    updateUrlParams(filters) {
        const params = new URLSearchParams(window.location.search);
        ['q', ...FILTER_NAMES].forEach((name) => {
            if (filters[name]) params.set(name, filters[name]);
            else params.delete(name);
        });
        // Filters replace these views
        params.delete('watchlist');
        params.delete('recent');

        const newUrl = `${window.location.pathname}?${params.toString()}`;
        window.history.replaceState(history.state, '', newUrl);  // keeps a dice winner's entry
        this.viewSearch = location.search;
        this.markNavLink();
    }

    applySearchAndFilters(filters) {
        const { q, type, genre, year, rating, watched, source } = filters;
        if (q && !this.searchLoaded) {
            this.searchReady.then(() => this.applySearchAndFilters(filters));
            return;
        }
        // Remove any dice effects when filtering
        const mediaGrid = document.querySelector('.media-grid');
        if (mediaGrid) {
            mediaGrid.classList.remove('wheel-of-the-worst', 'dice-confetti');
        }
        const query = foldText(q || '');
        // A ranked search orders all visible cards itself; anything else
        // starts from the original (alphabetic) order.
        if (query) this.removeEpisodeClones();
        else this.restoreOriginalOrder();

        const mediaItems = document.querySelectorAll('.media-item');
        let found = 0;
        const progress = watched === 'in_progress' && this.getProgressData();
        const watchlist = watched === 'watchlist' && this.watchlistKeys();
        const inProgress = [];  // [card, lastUpdated]

        mediaItems.forEach((item) => {
            const itemType = item.dataset.mediaType || '';
            const itemYear = item.dataset.year || '';
            const itemGenres = (item.dataset.genres || '').split('|').filter(Boolean);
            const { title: itemTitle, alt: itemAlt, search: itemSearch } = this.cardInfo.get(item);
            const isWatched = item.classList.contains('watched');

            let ok = true;
            if (type && itemType !== type) ok = false;
            if (ok && year && itemYear) {
                // Check if item's year falls within the selected decade
                const itemYearNum = parseInt(itemYear);
                if (!isNaN(itemYearNum)) {
                    const decade = Math.floor(itemYearNum / 10) * 10;
                    const decadeLabel = `${decade}s`;
                    ok = decadeLabel === year;
                } else {
                    ok = false;
                }
            }
            if (ok && genre && !itemGenres.includes(genre)) ok = false;
            if (ok && rating && !this.matchesRating(item, Number(rating))) ok = false;
            if (ok && source && !item.dataset.source.split(' ').includes(source)) ok = false;
            if (ok && watched === 'unwatched') {
                if (isWatched) ok = false;
                else {
                    const progressPercent = parseInt(item.querySelector('.progress-bar-item')?.style.width?.replace('%', '') || '0');
                    if (progressPercent > 0) ok = false;
                }
            }
            if (ok && watched === 'watched' && !isWatched) ok = false;
            if (ok && watchlist && !this.onWatchlist(item, watchlist)) ok = false;
            if (ok && query) {
                // For regular search, calculate relevance score
                const titleMatch = itemTitle.includes(query);
                const altMatch = itemAlt.includes(query);
                const searchMatch = itemSearch.includes(query);
                // A film of a matching collection joins its row (addResultGroups)
                ok = titleMatch || altMatch || searchMatch || foldText(item.dataset.collection || '').includes(query);
                item.dataset.match = titleMatch ? 'title' : altMatch ? 'alt' : '';
                if (ok) {
                    // Shown titles starting with the query first, then other-language titles
                    // starting with it, then other title matches, then the rest
                    let score = itemTitle.startsWith(query) ? 10000 : itemAlt.startsWith(query) ? 5000
                        : altMatch && !titleMatch ? 1000 : 0;
                    if (titleMatch) {
                        score += 1000; // Base score for title match
                        // Bonus for exact word match (word boundary)
                        const wordRegex = new RegExp(`\\b${escapeRegExp(query)}\\b`);
                        if (wordRegex.test(itemTitle)) {
                            score += 500;
                        }
                        // Bonus for match at start of title
                        if (itemTitle.startsWith(query)) {
                            score += 300;
                        }
                        // Bonus for shorter titles (more precise match)
                        score += Math.max(0, 200 - itemTitle.length);
                        // Bonus for earlier match in title
                        const titleIndex = itemTitle.indexOf(query);
                        if (titleIndex >= 0) {
                            score += Math.max(0, 100 - titleIndex);
                        }
                    }
                    // Bonus for earlier match in search text (director before cast, etc.)
                    const searchIndex = itemSearch.indexOf(query);
                    if (searchIndex >= 0) {
                        score += Math.max(0, 50 - (searchIndex / 10));
                    }
                    item.dataset.searchPriority = score.toString();
                }
            }

            if (ok && progress) {
                const entry = this.inProgressCard(item, progress);
                if (entry) inProgress.push(entry);
                ok = false;  // shown below
            }

            item.style.display = ok ? '' : 'none';
            if (ok) found++;
        });

        if (progress) {
            // Last watched first
            inProgress.sort((a, b) => (b[1] || '').localeCompare(a[1] || ''));
            inProgress.forEach(([card]) => {
                card.style.display = '';
                mediaGrid.appendChild(card);
            });
            this.orderDirty = true;
            found = inProgress.length;
        } else if (query) {
            // Sort visible items by search priority (title matches first)
            const mediaGridEl = document.querySelector('.media-grid');
            if (mediaGridEl) {
                const visibleItems = Array.from(mediaGridEl.querySelectorAll('.media-item'))
                    .filter(el => el.style.display !== 'none');
                visibleItems.sort((a, b) =>
                    (parseInt(b.dataset.searchPriority || '0') - parseInt(a.dataset.searchPriority || '0'))
                    || (parseInt(a.dataset.origIndex, 10) - parseInt(b.dataset.origIndex, 10)));
                this.addResultGroups(mediaGridEl, visibleItems, query);
                this.orderDirty = true;
            }
        }

        // Update found count
        const foundCount = document.querySelector('.found-count');
        if(found === mediaItems.length) {
            foundCount.textContent = "";
            document.getElementById('nothingFound').style.display = 'none';
            document.getElementById('nothingFoundLink').style.display = 'none';
        } else if(found) {
            foundCount.textContent = found + " found";
            document.getElementById('nothingFound').style.display = 'none';
            document.getElementById('nothingFoundLink').style.display = 'none';
        } else {
            document.getElementById('nothingFound').style.display = 'block';
            if(query.length >= 2) {
                document.getElementById('nothingFoundLink').style.display = 'inline';
                document.getElementById('nothingFoundLink').href = 'https://thepiratebay.org/search/'+encodeURIComponent(query);
            }
        }
    }
    
    
    // Finished at the credits (TheIntroDB), else at 95%
    saveProgress(mediaId, currentTime, duration, credits) {
        const aboutFinished = credits ? currentTime >= credits : Math.round((currentTime / duration) * 100) >= 95;
        const progress = {
            percentage: Math.round((currentTime / duration) * 100),
            timeWatched: Math.floor(currentTime),  // never past the end of the file
            watched: aboutFinished,
            lastUpdated: new Date().toISOString()
        };

        // Saved every 5 s of playback, and when the watched state changes
        const saved = this.getProgressData()[mediaId];
        if (saved && saved.watched === progress.watched && Math.abs(saved.timeWatched - progress.timeWatched) < 5) return;

        UserSettings.setEntry('media_progress', mediaId, progress);
        // Remove from watchlist if finished
        if(aboutFinished && this.isWatchlisted(mediaId)) {
            this.toggleWatchlist(mediaId);
        }
        
        // Update visual indicators
        this.updateProgressIndicator(mediaId, progress.percentage);
        this.updateWatchedStatus(mediaId, progress.watched);

        // Keep the watch button text/style in sync on the current media page
        if (mediaId === window.currentMediaId && typeof updateWatchButton === 'function') {
            updateWatchButton(progress.watched);
        }
    }
    
    clearProgress(mediaId) {
        if (!(mediaId in this.getProgressData())) return;
        UserSettings.setEntry('media_progress', mediaId, null);
        this.updateProgressIndicator(mediaId, 0);
        this.updateWatchedStatus(mediaId, false);
        if (mediaId === window.currentMediaId && typeof updateWatchButton === 'function') {
            updateWatchButton(false);
        }
    }

    getProgressData() {
        const saved = UserSettings.getItem('media_progress');
        if (saved) {
            return JSON.parse(saved);
        }
        return {};
    }
    
    getWatchlistData() {
        const saved = UserSettings.getItem('media_watchlist');
        if (saved) {
            return JSON.parse(saved);
        }
        return {};
    }
    
    watchlistKeys() {
        const data = this.getWatchlistData();
        return Object.keys(data).filter((key) => data[key] === true);
    }

    // The card, or of a series one of its episodes ("<id>-S01E02"), is on the watchlist
    onWatchlist(card, keys) {
        const id = card.dataset.mediaId;
        return keys.some((key) => key === id || (card.dataset.mediaType === 'series' && key.startsWith(`${id}-`)));
    }

    isWatchlisted(mediaId) {
        const watchlistData = this.getWatchlistData();
        return watchlistData[mediaId] === true;
    }
    
    toggleWatchlist(mediaId) {
        const currentlyWatchlisted = this.isWatchlisted(mediaId);
        UserSettings.setEntry('media_watchlist', mediaId, currentlyWatchlisted ? null : true);
        this.showNotification(currentlyWatchlisted ? 'Removed from watchlist' : 'Added to watchlist');
        this.updateWatchlistButton(mediaId, !currentlyWatchlisted);
    }
    
    updateWatchlistButton(mediaId, isWatchlisted) {
        // Update button state on media page if it exists
        const watchlistBtn = document.getElementById('watchlist-button');
        if (watchlistBtn && window.currentMediaId === mediaId) {
            watchlistBtn.textContent = isWatchlisted ? 'Remove from Watchlist' : 'Add to Watchlist';
        }
    }
    
    loadWatchlistStatus() {
        // Load watchlist status for all media items on index pages
        const watchlistData = this.getWatchlistData();
        Object.keys(watchlistData).forEach(mediaId => {
            if (watchlistData[mediaId]) {
                this.updateWatchlistButton(mediaId, true);
            }
        });
    }

    getMediaProgress(mediaId) {
        const progressData = this.getProgressData();
        return progressData[mediaId] || { percentage: 0, timeWatched: 0, watched: false };
    }
    
    loadProgress(mediaId) {
        const progress = this.getMediaProgress(mediaId);
        // A finished title starts over instead of reopening on its last frame
        window.mediaProgressStartTime = this.isWatched(mediaId) ? 0 : (progress.timeWatched || 0);
    }
    
    loadUserProgress() {
        const progressData = this.getProgressData();
        
        // Track watched episode counts per series for aggregate progress
        const seriesWatched = {};
        
        Object.keys(progressData).forEach(mediaId => {
            const progress = progressData[mediaId];
            
            // Check if this is an episode (format: <seriesId>-S01E01)
            const episodeMatch = mediaId.match(/^(\d+)-S\d+E\d+$/);
            if (episodeMatch && progress.watched) {
                const seriesId = episodeMatch[1];
                seriesWatched[seriesId] = (seriesWatched[seriesId] || 0) + 1;
            }
            
            // Update individual episode/movie progress
            this.updateProgressIndicator(mediaId, progress.percentage);
            if (progress.watched) {
                this.updateWatchedStatus(mediaId, true);
            }
        });
        
        // Calculate series card progress: watched episodes / local episodes
        Object.keys(seriesWatched).forEach(seriesId => {
            const card = document.querySelector(`[data-media-id="${seriesId}"]`);
            if (!card || card.dataset.mediaType !== 'series') return;
            const localEpisodes = parseInt(card.dataset.episodesLocal, 10) || 0;
            if (localEpisodes <= 0) return;
            const watched = seriesWatched[seriesId];
            const percent = Math.min(100, Math.round((watched / localEpisodes) * 100));
            this.updateProgressIndicator(seriesId, percent);
            if (watched >= localEpisodes) {
                this.updateWatchedStatus(seriesId, true);
            }
        });
    }
    
    updateWatchedStatus(mediaId, isWatched) {
        const mediaItem = document.querySelector(`[data-media-id="${mediaId}"]`);
        if (mediaItem) {
            if (isWatched) {
                mediaItem.classList.add('watched');
            } else {
                mediaItem.classList.remove('watched');
            }
        }
    }
    
    updateProgressIndicator(mediaId, percent) {
        const mediaItem = document.querySelector(`[data-media-id="${mediaId}"]`);
        if (mediaItem) {
            const progressBar = mediaItem.querySelector('.progress-bar-item');
            if (progressBar) {
                progressBar.style.width = `${percent}%`;
                // console.log(`Updated progress for ${mediaId}: ${percent}%`);
            }
        }
    }
    
    markAsWatched(mediaId) {
        if (this.isWatched(mediaId)) {
            // Toggle off → fully remove the entry
            this.clearProgress(mediaId);
            this.showNotification('Marked as unwatched');
            return;
        }

        UserSettings.setEntry('media_progress', mediaId, {
            percentage: 100,
            timeWatched: 0,
            watched: true,
            lastUpdated: new Date().toISOString()
        });

        this.updateProgressIndicator(mediaId, 100);
        this.updateWatchedStatus(mediaId, true);
        if (mediaId === window.currentMediaId && typeof updateWatchButton === 'function') {
            updateWatchButton(true);
        }
        this.showNotification('Marked as watched');
    }
    
    // A series as a whole: all its `episodes` ("S01E01" codes) watched, or (all watched)
    // unwatched again. One save for all of them.
    toggleSeriesWatched(seriesId, episodes) {
        const watched = !this.isSeriesWatched(seriesId, episodes);
        const entries = {};
        const lastUpdated = new Date().toISOString();
        episodes.forEach((code) => {
            const id = `${seriesId}-${code}`;
            entries[id] = watched ? { percentage: 100, timeWatched: 0, watched: true, lastUpdated } : null;
            this.updateProgressIndicator(id, watched ? 100 : 0);
            this.updateWatchedStatus(id, watched);
        });
        UserSettings.setEntries('media_progress', entries);
        this.updateProgressIndicator(seriesId, watched ? 100 : 0);
        this.updateWatchedStatus(seriesId, watched);
        if (seriesId === window.currentMediaId && typeof updateWatchButton === 'function') updateWatchButton(watched);
        this.showNotification(watched ? 'Series marked as watched' : 'Series marked as unwatched');
    }

    isSeriesWatched(seriesId, episodes) {
        return episodes.length > 0 && episodes.every((code) => this.isWatched(`${seriesId}-${code}`));
    }

    isWatched(mediaId) {
        const progress = this.getMediaProgress(mediaId);
        return progress.watched === true;
    }
    
    showNotification(message) {
        // Any previous notifications?
        const oldNotifications = document.querySelectorAll('.notification');
        
        const notification = document.createElement('div');
        notification.className = 'notification';
        notification.textContent = message;       
        notification.style.marginTop = (3*oldNotifications.length) + 'em';
        document.body.appendChild(notification);
        
        setTimeout(() => {
            notification.remove();
        }, 3000);
    }
    
    showError(message) {
        this.showNotification(message);
        const notification = document.querySelector('.notification');
        if (notification) {
            notification.style.background = '#f44336';
        }
    }
    
    getFilterValues() {
        return {
            query: foldText((document.querySelector('.search-input')?.value || '').trim()),
            ...this.selectedFilters(),
        };
    }
    
    // limit 4: 4 stars and up, -2.5: 2.5 stars and down; titles without a rating never match
    matchesRating(item, limit) {
        const rating = Number(item.dataset.rating);
        return rating > 0 && (limit > 0 ? rating >= limit : rating <= -limit);
    }

    itemMatchesFilters(item, filters) {
        const itemType = item.dataset.mediaType || '';
        const itemYear = item.dataset.year || '';
        const itemGenres = (item.dataset.genres || '').split('|').filter(Boolean);
        const { search: itemSearch } = this.cardInfo.get(item);
        const isWatched = item.classList.contains('watched');
        const progressBar = item.querySelector('.progress-bar-item');
        const hasProgress = progressBar && progressBar.style.width && 
                           parseInt(progressBar.style.width.replace('%', '')) > 0;
        
        let ok = true;
        if (filters.type && itemType !== filters.type) ok = false;
        if (ok && filters.year && itemYear) {
            const itemYearNum = parseInt(itemYear);
            if (!isNaN(itemYearNum)) {
                const decade = Math.floor(itemYearNum / 10) * 10;
                const decadeLabel = `${decade}s`;
                ok = decadeLabel === filters.year;
            } else {
                ok = false;
            }
        }
        if (ok && filters.genre && !itemGenres.includes(filters.genre)) ok = false;
        if (ok && filters.rating && !this.matchesRating(item, Number(filters.rating))) ok = false;
        if (ok && filters.source && !item.dataset.source.split(' ').includes(filters.source)) ok = false;
        if (ok && filters.watched === 'unwatched' && isWatched) ok = false;
        if (ok && filters.watched === 'watched' && !isWatched) ok = false;
        if (ok && filters.watched === 'watchlist' && !this.onWatchlist(item, this.watchlistKeys())) ok = false;
        if (ok && filters.query) {
            ok = itemSearch.includes(filters.query);
        }
        
        return { ok, isWatched, hasProgress };
    }
    
    getFilteredUnwatchedItems() {
        const mediaItems = document.querySelectorAll('.media-item:not([data-episode-clone="true"])');
        const filters = this.getFilterValues();
        const unwatchedItems = [];
        
        mediaItems.forEach(item => {
            const { ok, isWatched, hasProgress } = this.itemMatchesFilters(item, filters);
            if (ok && !isWatched && !hasProgress) {
                unwatchedItems.push(item);
            }
        });
        
        return unwatchedItems;
    }

    // What the dice picks from: the cards of the Watchlist view or the In progress filter
    // (shown again first, a previous roll hid them), else the unwatched titles of the filters
    diceCandidates() {
        if (document.getElementById('watchlist-link').classList.contains('active')) this.applyWatchlistFilter();
        else if (this.selectedFilters().watched === 'in_progress') this.handleSearch();
        else return this.getFilteredUnwatchedItems();
        return [...document.querySelectorAll('.media-grid .media-item')].filter((card) => card.style.display !== 'none');
    }
    
    // Back to the view the dice was rolled in; true if there was a winner
    leaveDice() {
        const grid = document.querySelector('.media-grid.dice-confetti');
        if (!grid) return false;
        const entry = history.state?.dice;
        if (document.getElementById('watchlist-link').classList.contains('active')) {
            this.applyWatchlistFilter();
        } else if (document.getElementById('recent-link').classList.contains('active')) {
            grid.querySelectorAll('.media-item').forEach((card) => { card.style.display = ''; });
            this.applyRecentSorting();
        } else {
            this.handleSearch();
        }
        if (entry) history.back();  // its popstate finds no winner any more
        return true;
    }

    // Rolling among the titles with two stars and down: the logo over the turning wheel,
    // its name while the image file is missing (it is not ours, so not in the repository)
    showWorstLogo() {
        document.querySelector('.worst-logo')?.remove();
        const logo = document.createElement('div');
        logo.className = 'worst-logo';
        logo.innerHTML = '<object data="/static/images/best-of-the-worst.png" type="image/png">Best of the Worst</object>';
        logo.addEventListener('animationend', () => logo.remove());
        document.body.append(logo);
    }

    // Spins a wheel of random titles; one wins in the middle, its neighbors can be picked too
    async rollTheDice() {
        const SLOTS = 26;  // cards that fit around the wheel (its size is in core.css)
        const grid = document.querySelector('.media-grid');
        if (grid?.classList.contains('wheel-of-the-worst')) return;  // still spinning
        const rating = Number(this.selectedFilters().rating);
        if (rating < 0 && rating >= -2) this.showWorstLogo();
        const picks = this.diceCandidates();
        if (!picks.length) {
            this.showNotification('No unwatched movies found in current view');
            return;
        }
        for (let i = picks.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));
            [picks[i], picks[j]] = [picks[j], picks[i]];
        }
        if (picks[0] === this.lastWinner) picks.push(picks.shift());  // not twice in a row
        picks.splice(SLOTS);
        const [winner] = picks;
        this.lastWinner = winner;

        document.querySelectorAll('.media-item').forEach((card) => {
            card.style.display = picks.includes(card) ? '' : 'none';
            card.classList.toggle('dice-winner', card === winner);
        });
        window.scrollTo(0, 0);
        grid.classList.remove('dice-confetti');
        grid.classList.add('wheel-of-the-worst');
        // Fewer cards than fit side by side on the screen spread out; an even number of them
        // is centered as a whole, which puts the winner a bit left of the top
        const fit = window.innerWidth / (winner.offsetWidth * 1.2);
        const step = 360 / SLOTS * Math.max(1, fit / picks.length);
        const tilt = picks.length < fit && picks.length % 2 === 0 ? -step / 2 : 0;
        // The winner on top of the wheel, the others alternately to its right and left
        picks.forEach((card, i) => {
            card.style.setProperty('--angle', `${Math.ceil(i / 2) * (i % 2 ? 1 : -1) * step + tilt}deg`);
            card.querySelector('.media-poster').loading = 'eager';
        });
        // Far enough for every card of a small selection to come by
        grid.style.setProperty('--spin', `${picks.length / 2 * step + 70}deg`);
        grid.style.setProperty('--tilt', `${tilt}deg`);
        await Promise.allSettled(grid.getAnimations().map((animation) => animation.finished));
        if (!grid.classList.contains('wheel-of-the-worst')) return;  // left by a search or filter
        grid.classList.replace('wheel-of-the-worst', 'dice-confetti');
        if (!history.state?.dice) history.pushState({ dice: true }, '');
        if (window.TvMode.on) SpatialNavigation.focus(winner);
    }
}

// Initialize when DOM is ready
document.addEventListener('DOMContentLoaded', async () => {
    if (window.UserSettings) await window.UserSettings.whenReady();
    window.mediaLibrary = new MediaLibrary();
    
    // Load user progress for index pages
    window.mediaLibrary.loadUserProgress();
    
    // Load watchlist status for index pages
    window.mediaLibrary.loadWatchlistStatus();
    
    // Add click handlers to episode links
    document.querySelectorAll('.episode-link').forEach(link => {
        link.addEventListener('click', (e) => {
            const mediaId = link.getAttribute('data-media-id');
            if (mediaId) {
                // Set current media ID for the episode page
                window.currentMediaId = mediaId;
            }
        });
    });

    // Hidden power-user shortcut: right-click an episode or a movie card to toggle watched,
    // a series card for all its episodes. These save the progress themselves.
    document.querySelectorAll('.episode-link, .media-item[data-media-type="movie"]').forEach(el => {
        el.addEventListener('contextmenu', (e) => {
            e.preventDefault();
            const mediaId = el.getAttribute('data-media-id');
            if (mediaId) {
                window.mediaLibrary.markAsWatched(mediaId);
            }
        });
    });
    document.querySelectorAll('.media-item[data-media-type="series"][data-episodes]').forEach(card => {
        card.addEventListener('contextmenu', (e) => {
            e.preventDefault();
            window.mediaLibrary.toggleSeriesWatched(card.dataset.mediaId, card.dataset.episodes.split(/\s+/).filter(Boolean));
        });
    });
    
    // Make functions globally available for onclick handlers
    window.markAsWatched = (mediaId) => {
        window.mediaLibrary.markAsWatched(mediaId);
    };
    
    window.toggleWatchlist = (mediaId) => {
        window.mediaLibrary.toggleWatchlist(mediaId);
    };
    
    window.showNotification = (message) => {
        window.mediaLibrary.showNotification(message);
    };
});

