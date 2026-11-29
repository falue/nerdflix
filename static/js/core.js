// Media Library Core JavaScript
// This file contains the core media library functionality including:
// - Media item management and navigation
// - Search and filtering
// - Progress tracking (localStorage)
// - Watchlist management

class MediaLibrary {
    constructor() {
        this.currentMedia = null;
        this.video = null;
        this.lastRandomUnwatched = null; // Track last random selection
        this.cardInfo = new Map();      // card element -> { title, search } (lowercase)
        this.orderDirty = false;        // cards are not in their original order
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
                title: (item.querySelector('.media-title')?.getAttribute('title') || '').toLowerCase(),
                search: '',
            });
            // console.log(`Setting up click for item ${index}: ${item.dataset.mediaId}`);
            item.addEventListener('click', (e) => {
                if (e.target && e.target.closest && e.target.closest('a')) {
                    return;
                }
                e.preventDefault();
                const mediaId = item.dataset.mediaId;
                const mediaType = item.dataset.mediaType;
                const folder = item.dataset.folder;
                console.log(`Clicked on media: ${mediaId} (${mediaType})`);
                this.handleMediaClick(mediaId, mediaType, folder);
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
                    
                    if (isOnMainIndex) {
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
                    
                    if (isOnMainIndex) {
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
        // Parse URL parameters
        const url = new URL(href, window.location.origin);
        const params = new URLSearchParams(url.search);
        
        // Update URL without reload
        window.history.pushState({}, '', href);
        
        // Clear all active states
        document.querySelectorAll('nav a').forEach(link => link.classList.remove('active'));
        
        // Extract filter parameters
        const type = params.get('type') || '';
        const recent = params.get('recent') === '1';
        const watchlist = params.get('watchlist') === '1';
        
        // Clear all filters first
        this.clearFilters();
        
        // Apply the appropriate filter
        if (watchlist) {
            document.getElementById('watchlist-link').classList.add('active');
            this.applyWatchlistFilter();
        } else if (recent) {
            document.getElementById('recent-link').classList.add('active');
            this.applyRecentSorting();
        } else if (type) {
            document.getElementById(type + '-link').classList.add('active');
            const typeSelect = document.querySelector('select[name="type"]');
            if (typeSelect) {
                typeSelect.value = type;
                this.handleSearch();
            }
        } else {
            document.getElementById('library-link').classList.add('active');
            this.handleSearch(); // Show everything
        }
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
    
    handleMediaClick(mediaId, mediaType, folder) {
        console.log(`Navigating to media: ${mediaId} (${mediaType})`);
        // Navigate to media folder with new structure
        if (mediaType === 'series') {
            window.location.href = `/media/series/${folder}/`;
        } else {
            window.location.href = `/media/movies/${folder}/`;
        }
    }

    markAvailableLetters() {
        const available = new Set();
        document.querySelectorAll('.media-item .media-title').forEach(el => {
            const ch = (el.getAttribute('title') || '').trim().charAt(0).toLowerCase();
            if (ch) available.add(ch);
        });
        document.querySelectorAll('.filters.letters .letter').forEach(btn => {
            const ch = (btn.textContent || '').trim().charAt(0).toLowerCase();
            if (!available.has(ch)) {
                btn.classList.remove('focusable');
                btn.classList.add('disabled');
                btn.setAttribute('tabindex', '-1');
                btn.setAttribute('aria-disabled', 'true');
                btn.removeAttribute('onclick');
            }
        });
    }

    startsWith(letter) {
        const type = document.querySelector('select[name="type"]')?.value || '';
        const genre = document.querySelector('select[name="genre"]')?.value || '';
        const year = document.querySelector('select[name="year"]')?.value || '';
        const watched = document.querySelector('select[name="watched"]')?.value || '';
        this.applySearchAndFilters({ q: letter, type, genre, year, watched, startsWith: true });
    }

    handleSearch() {
        const q = (document.querySelector('.search-input')?.value || '').trim();
        const type = document.querySelector('select[name="type"]')?.value || '';
        const genre = document.querySelector('select[name="genre"]')?.value || '';
        const year = document.querySelector('select[name="year"]')?.value || '';
        const watched = document.querySelector('select[name="watched"]')?.value || '';
        this.updateUrlParams({ q, type, genre, year, watched });
        this.applySearchAndFilters({ q, type, genre, year, watched });
        this.updateClearSearchVisibility(q);
    }

    clearSearch() {
        const searchInput = document.querySelector('.search-input');
        if (searchInput) searchInput.value = '';
        const type = document.querySelector('select[name="type"]')?.value || '';
        const genre = document.querySelector('select[name="genre"]')?.value || '';
        const year = document.querySelector('select[name="year"]')?.value || '';
        const watched = document.querySelector('select[name="watched"]')?.value || '';
        this.updateUrlParams({ q: '', type, genre, year, watched });
        this.applySearchAndFilters({ q: '', type, genre, year, watched });
        this.updateClearSearchVisibility('');
    }

    clearFilters() {
        const typeSelect = document.querySelector('select[name="type"]');
        const genreSelect = document.querySelector('select[name="genre"]');
        const yearSelect = document.querySelector('select[name="year"]');
        const watchedSelect = document.querySelector('select[name="watched"]');
        if (typeSelect) typeSelect.value = '';
        if (genreSelect) genreSelect.value = '';
        if (yearSelect) yearSelect.value = '';
        if (watchedSelect) watchedSelect.value = '';
        const q = (document.querySelector('.search-input')?.value || '').trim();
        this.updateUrlParams({ q, type: '', genre: '', year: '', watched: '' });
        this.applySearchAndFilters({ q, type: '', genre: '', year: '', watched: '' });
    }

    updateClearSearchVisibility(q) {
        const btn = document.querySelector('#clear-search-btn');
        if (!btn) return;
        btn.style.display = q ? 'block' : 'none';
    }

    initSearchAndFiltersFromUrl() {
        const searchInput = document.querySelector('.search-input');
        const typeSelect = document.querySelector('select[name="type"]');
        const genreSelect = document.querySelector('select[name="genre"]');
        const yearSelect = document.querySelector('select[name="year"]');
        const watchedSelect = document.querySelector('select[name="watched"]');

        const params = new URLSearchParams(window.location.search);
        const q = (params.get('q') || '').trim();
        const type = (params.get('type') || '').trim();
        const genre = (params.get('genre') || '').trim();
        const year = (params.get('year') || '').trim();
        const watched = (params.get('watched') || '').trim();
        const recent = params.get('recent') === '1';
        const watchlist = params.get('watchlist') === '1';
        
        // console.log('URL params:', { q, type, genre, year, watched, recent, watchlist });

        if (searchInput) searchInput.value = q;
        if (typeSelect) typeSelect.value = type;
        if (genreSelect) genreSelect.value = genre;
        if (yearSelect) yearSelect.value = year;
        if (watchedSelect) watchedSelect.value = watched;

        this.updateClearSearchVisibility(q);

        if (searchInput) {
            searchInput.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') {
                    this.handleSearch();
                }
            });
            let searchDebounce = null;
            searchInput.addEventListener('input', (e) => {
                const val = (e.target.value || '').trim();
                this.updateClearSearchVisibility(val);
                // Filter once typing pauses, not on every keystroke
                clearTimeout(searchDebounce);
                searchDebounce = setTimeout(() => this.onSearchInput(val), 150);
            });
        }
        [typeSelect, genreSelect, yearSelect, watchedSelect].forEach((el) => {
            if (!el) return;
            el.addEventListener('change', () => this.handleSearch());
        });
        this.applyInitialView({ q, type, genre, year, watched, recent, watchlist });
    }

    onSearchInput(val) {
        if (val.length >= 2) {
            this.handleSearch();
        } else if (val.length === 0) {
            this.clearSearch();
        } else {
            const type = document.querySelector('select[name="type"]')?.value || '';
            const genre = document.querySelector('select[name="genre"]')?.value || '';
            const year = document.querySelector('select[name="year"]')?.value || '';
            const watched = document.querySelector('select[name="watched"]')?.value || '';
            this.updateUrlParams({ q: '', type, genre, year, watched });
            this.applySearchAndFilters({ q: '', type, genre, year, watched });
        }
    }

    // Apply filters based on URL parameters
    applyInitialView({ q, type, genre, year, watched, recent, watchlist }) {
        if (watchlist) {
            document.getElementById('watchlist-link').classList.add('active');
            this.applyWatchlistFilter();
        } else if (recent) {
            document.getElementById('recent-link').classList.add('active');
            this.applyRecentSorting();
        } else if (q || type || genre || year || watched) {
            if(type) document.getElementById(type+'-link').classList.add('active');
            this.applySearchAndFilters({ q, type, genre, year, watched });
        } else {
            document.getElementById('library-link').classList.add('active');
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
        
        const mediaItems = Array.from(mediaGrid.querySelectorAll('.media-item:not([data-watchlist-clone="true"])'));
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
                    const clone = this.buildWatchlistEpisodeClone(item, ep);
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

    buildWatchlistEpisodeClone(item, ep) {
        const clone = item.cloneNode(true);
        clone.dataset.watchlistClone = 'true';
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
        
        const folder = item.dataset.folder || '';
        const href = `/media/series/${folder}/${ep.toLowerCase()}.html`;
        
        // Cloned nodes do not inherit attached event listeners, so wire our own
        // click handler that navigates straight to the episode page.
        clone.addEventListener('click', (e) => {
            if (e.target && e.target.closest && e.target.closest('a')) return;
            e.preventDefault();
            e.stopPropagation();
            window.location.href = href;
        });
        
        return clone;
    }
    
    // Per-card search text (cast, crew, plot, ...) lives in one cached JSON
    // file instead of a data attribute on every card.
    async loadSearchIndex() {
        const url = document.querySelector('.media-grid')?.dataset.searchIndex;
        if (!url) return;
        try {
            const index = await (await fetch(url)).json();
            this.cardInfo.forEach((info, el) => {
                info.search = (index[el.dataset.folder] || '').toLowerCase();
            });
        } catch (e) {
            console.warn('Search index unavailable, searching titles only:', e);
        } finally {
            this.searchLoaded = true;
        }
    }

    removeWatchlistClones() {
        document.querySelectorAll('.media-grid [data-watchlist-clone="true"]').forEach(el => el.remove());
    }

    restoreOriginalOrder() {
        // Only the sorted views (recent, search ranking, in progress, watchlist) move cards
        if (!this.orderDirty) return;
        this.orderDirty = false;
        const mediaGrid = document.querySelector('.media-grid');
        if (!mediaGrid) return;
        this.removeWatchlistClones();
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

    updateUrlParams({ q, type, genre, year, watched }) {
        const params = new URLSearchParams(window.location.search);
        const setOrDelete = (k, v) => {
            if (v) params.set(k, v);
            else params.delete(k);
        };
        setOrDelete('q', q);
        setOrDelete('type', type);
        setOrDelete('genre', genre);
        setOrDelete('year', year);
        setOrDelete('watched', watched);

        const newUrl = `${window.location.pathname}?${params.toString()}`;
        window.history.replaceState({}, '', newUrl);
    }

    applySearchAndFilters(filters) {
        const { q, type, genre, year, watched, startsWith } = filters;
        if (q && !this.searchLoaded) {
            this.searchReady.then(() => this.applySearchAndFilters(filters));
            return;
        }
        // Remove any dice effects when filtering
        const mediaGrid = document.querySelector('.media-grid');
        if (mediaGrid) {
            mediaGrid.classList.remove('wheel-of-the-worst', 'dice-confetti');
        }
        const query = (q || '').toLowerCase();
        // A ranked search orders all visible cards itself; anything else
        // starts from the original (alphabetic) order.
        if (query && !startsWith) this.removeWatchlistClones();
        else this.restoreOriginalOrder();

        const mediaItems = document.querySelectorAll('.media-item');
        let found = 0;

        mediaItems.forEach((item) => {
            const itemType = item.dataset.mediaType || '';
            const itemYear = item.dataset.year || '';
            const itemGenres = (item.dataset.genres || '').split('|').filter(Boolean);
            const { title: itemTitle, search: itemSearch } = this.cardInfo.get(item);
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
            if (ok && watched === 'unwatched') {
                if (isWatched) ok = false;
                else {
                    const progressPercent = parseInt(item.querySelector('.progress-bar-item')?.style.width?.replace('%', '') || '0');
                    if (progressPercent > 0) ok = false;
                }
            }
            if (ok && watched === 'watched' && !isWatched) ok = false;
            if (ok && watched === 'in_progress') {
                const progressPercent = parseInt(item.querySelector('.progress-bar-item')?.style.width?.replace('%', '') || '0');
                if (progressPercent <= 0 || progressPercent >= 95) ok = false;
            }
            if (ok && query) {
                if (startsWith) {
                    // For letter filtering, check if title starts with the letter
                    ok = itemTitle.startsWith(query);
                } else {
                    // For regular search, calculate relevance score
                    const titleMatch = itemTitle.includes(query);
                    const searchMatch = itemSearch.includes(query);
                    ok = titleMatch || searchMatch;
                    if (ok) {
                        let score = 0;
                        if (titleMatch) {
                            score += 1000; // Base score for title match
                            // Bonus for exact word match (word boundary)
                            const wordRegex = new RegExp(`\\b${query}\\b`, 'i');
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
            }

            item.style.display = ok ? '' : 'none';
            if (ok) found++;
        });

        // Sort visible items by search priority (title matches first)
        if (query && !startsWith) {
            const mediaGridEl = document.querySelector('.media-grid');
            if (mediaGridEl) {
                const visibleItems = Array.from(mediaGridEl.querySelectorAll('.media-item'))
                    .filter(el => el.style.display !== 'none');
                visibleItems.sort((a, b) =>
                    (parseInt(b.dataset.searchPriority || '0') - parseInt(a.dataset.searchPriority || '0'))
                    || (parseInt(a.dataset.origIndex, 10) - parseInt(b.dataset.origIndex, 10)));
                visibleItems.forEach(el => mediaGridEl.appendChild(el));
                this.orderDirty = true;
            }
        }

        // When filtering by "in progress", sort visible items by lastUpdated desc
        if (watched === 'in_progress') {
            const progressData = this.getProgressData();
            const mediaGridEl = document.querySelector('.media-grid');
            if (mediaGridEl) {
                const visibleItems = Array.from(mediaGridEl.querySelectorAll('.media-item'))
                    .filter(el => el.style.display !== 'none');
                visibleItems.sort((a, b) => {
                    const aTs = progressData[a.dataset.mediaId]?.lastUpdated || '';
                    const bTs = progressData[b.dataset.mediaId]?.lastUpdated || '';
                    if (!aTs && !bTs) return 0;
                    if (!aTs) return 1;
                    if (!bTs) return -1;
                    return new Date(bTs) - new Date(aTs);
                });
                visibleItems.forEach(el => mediaGridEl.appendChild(el));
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
    
    
    saveProgress(mediaId, currentTime, duration) {
        // Get existing progress data or create new object
        const progressData = this.getProgressData();

        let aboutFinished = Math.round((currentTime / duration) * 100) >= 95;
        
        const progress = {
            percentage: Math.round((currentTime / duration) * 100),
            timeWatched: Math.round(currentTime),
            watched: aboutFinished,
            lastUpdated: new Date().toISOString()
        };
        
        // Update progress for this media
        progressData[mediaId] = progress;
        
        UserSettings.setItem('media_progress', JSON.stringify(progressData));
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
        const progressData = this.getProgressData();
        if (!(mediaId in progressData)) return;
        delete progressData[mediaId];
        UserSettings.setItemImmediate('media_progress', JSON.stringify(progressData));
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
    
    saveWatchlistData(watchlistData) {
        UserSettings.setItemImmediate('media_watchlist', JSON.stringify(watchlistData));
    }
    
    isWatchlisted(mediaId) {
        const watchlistData = this.getWatchlistData();
        return watchlistData[mediaId] === true;
    }
    
    toggleWatchlist(mediaId) {
        const watchlistData = this.getWatchlistData();
        const currentlyWatchlisted = this.isWatchlisted(mediaId);
        
        if (currentlyWatchlisted) {
            delete watchlistData[mediaId];
            this.showNotification('Removed from watchlist');
        } else {
            watchlistData[mediaId] = true;
            this.showNotification('Added to watchlist');
        }
        
        this.saveWatchlistData(watchlistData);
        this.updateWatchlistButton(mediaId, !currentlyWatchlisted);
    }
    
    updateWatchlistButton(mediaId, isWatchlisted) {
        // Update button state on media page if it exists
        const watchlistBtn = document.getElementById('watchlist-button');
        if (watchlistBtn && window.currentMediaId === mediaId) {
            if (isWatchlisted) {
                watchlistBtn.textContent = 'Remove from Watchlist';
                watchlistBtn.style.background = '#f44336'; // Red color for remove
            } else {
                watchlistBtn.textContent = 'Add to Watchlist';
                watchlistBtn.style.background = '#2196F3'; // Blue color for add
            }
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
        window.mediaProgressStartTime = progress.timeWatched || 0;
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

        const progressData = this.getProgressData();
        progressData[mediaId] = {
            percentage: 100,
            timeWatched: 0,
            watched: true,
            lastUpdated: new Date().toISOString()
        };
        UserSettings.setItemImmediate('media_progress', JSON.stringify(progressData));

        this.updateProgressIndicator(mediaId, 100);
        this.updateWatchedStatus(mediaId, true);
        if (mediaId === window.currentMediaId && typeof updateWatchButton === 'function') {
            updateWatchButton(true);
        }
        this.showNotification('Marked as watched');
    }
    
    isWatched(mediaId) {
        const progress = this.getMediaProgress(mediaId);
        return progress.watched === true || progress.percentage >= 95;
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
        const searchInput = document.querySelector('.search-input');
        const typeSelect = document.querySelector('select[name="type"]');
        const genreSelect = document.querySelector('select[name="genre"]');
        const yearSelect = document.querySelector('select[name="year"]');
        const watchedSelect = document.querySelector('select[name="watched"]');
        
        return {
            query: (searchInput?.value || '').trim().toLowerCase(),
            type: typeSelect?.value || '',
            genre: genreSelect?.value || '',
            year: yearSelect?.value || '',
            watched: watchedSelect?.value || ''
        };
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
        if (ok && filters.watched === 'unwatched' && isWatched) ok = false;
        if (ok && filters.watched === 'watched' && !isWatched) ok = false;
        if (ok && filters.watched === 'in_progress') {
            const progressPercent = parseInt(progressBar?.style.width?.replace('%', '') || '0');
            if (progressPercent <= 0 || progressPercent >= 95) ok = false;
        }
        if (ok && filters.query) {
            ok = itemSearch.includes(filters.query);
        }
        
        return { ok, isWatched, hasProgress };
    }
    
    getFilteredUnwatchedItems() {
        const mediaItems = document.querySelectorAll('.media-item:not([data-watchlist-clone="true"])');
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
    
    async rollTheDice(amount) {
        const unwatchedItems = this.getFilteredUnwatchedItems();
        const availableItems = unwatchedItems.length;
        let diceRolls = availableItems >= amount ? amount : availableItems;

        if (availableItems === 0) {
            this.showNotification('No unwatched movies found in current view');
            return;
        }

        // Add shake effect to media grid
        const mediaGrid = document.querySelector('.media-grid');
        if (mediaGrid) {
            mediaGrid.classList.add('wheel-of-the-worst');
        }

        // Each pick stays up a little longer than the previous one; the final
        // pick gets the longest stay, so it is the one the shake settles on.
        for(let dice = 0; dice < diceRolls; dice++) {
            let duration = 444/(diceRolls-dice);
            let isFinalRoll = (dice === diceRolls - 1);
            let currentPickMediaId = this.pickRandomMovie(unwatchedItems, isFinalRoll);
            console.log("currentPickMediaId", currentPickMediaId);
            await new Promise(resolve => setTimeout(resolve, duration));
        }
        
        // Remove shake effect and add confetti to winner
        if (mediaGrid) {
            mediaGrid.classList.remove('wheel-of-the-worst');
            // Restore original grid display
            mediaGrid.style.display = '';
        }
        
        // Find the winning media item and add confetti to it
        const winnerItem = document.querySelector('.media-item:not([style*="display: none"])');
        console.log("Winner item found!");
        if (winnerItem) {
            mediaGrid.classList.add('dice-confetti');
        }
    }
    
    pickRandomMovie(precomputedItems = null, updateLastRandom = true) {
        const unwatchedItems = precomputedItems || this.getFilteredUnwatchedItems();
        
        if (unwatchedItems.length === 0) {
            this.showNotification('No unwatched movies found in current view');
            return;
        }
        
        // Pick a random unwatched item, avoiding the same one as last time
        let selectedItem;
        if (unwatchedItems.length === 1) {
            // Only one item available, use it
            selectedItem = unwatchedItems[0];
        } else {
            // Multiple items available, avoid the last selected one
            let attempts = 0;
            const maxAttempts = 10; // Prevent infinite loop
            
            do {
                const randomIndex = Math.floor(Math.random() * unwatchedItems.length);
                selectedItem = unwatchedItems[randomIndex];
                attempts++;
            } while (selectedItem === this.lastRandomUnwatched && attempts < maxAttempts);
            
            // If we somehow couldn't find a different item (very unlikely), just use the random one
        }
        
        // Only store the selected item for next time if this is the final roll
        if (updateLastRandom) {
            this.lastRandomUnwatched = selectedItem;
        }
        
        // Hide all items except the selected one
        let winnerMediaId = '';
        const allMediaItems = document.querySelectorAll('.media-item');
        allMediaItems.forEach(item => {
            if(item === selectedItem) {
                item.style.display = '';
                console.log("winner winner chicken dinner!", item.dataset.mediaId);
                winnerMediaId = item.dataset.mediaId;
            } else {
                item.style.display = 'none';
            }
        });

        return winnerMediaId;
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

    // Hidden power-user shortcut: right-click an episode or a movie card to toggle watched.
    // markAsWatched() toggles (mark ↔ clear) and persists to localStorage itself —
    // do NOT write progressData again here or a stale snapshot will clobber it.
    document.querySelectorAll('.episode-link, .media-item[data-media-type="movie"]').forEach(el => {
        el.addEventListener('contextmenu', (e) => {
            e.preventDefault();
            const mediaId = el.getAttribute('data-media-id');
            if (mediaId) {
                window.mediaLibrary.markAsWatched(mediaId);
            }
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

