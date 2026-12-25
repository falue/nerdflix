// User Settings - Server-side storage client
// Replaces localStorage for all user data keys.
// Username stored in localStorage('nerdflix:user') only as identity.

(function () {
    'use strict';

    const TRANSCODE_BASE = window.TRANSCODE_SERVER_URL || `http://${window.location.hostname}:9090`;
    const USER_KEY = 'nerdflix:user';


    // Keys managed server-side (mirrors VALID_SETTINGS_KEYS on server)
    const MANAGED_KEYS = new Set([
        'media_progress',
        'media_watchlist',
        'general_settings',
        'keymap',
        'capturedStills',
        'aspect_ratio',
        'audio_track',
        'audio_offset',
        'picture_salvage',
        'audio_language',
        'nerdflix:hls-quality',
    ]);

    // In-memory cache of all settings (populated on init)
    let _cache = {};
    let _username = null;
    let _ready = false;
    let _readyPromise = null;
    let _readyResolve = null;

    // --- Public API ---

    function getUsername() {
        if (_username) return _username;
        try { _username = localStorage.getItem(USER_KEY) || null; } catch (e) {}
        return _username;
    }

    function setUsername(name) {
        _username = name;
        try { localStorage.setItem(USER_KEY, name); } catch (e) {}
    }

    function isReady() { return _ready; }
    function whenReady() { return _readyPromise; }

    // Get a settings value (sync, from cache)
    // Returns a string (like localStorage.getItem), or null if not set.
    function getItem(key) {
        if (!MANAGED_KEYS.has(key)) return null;
        const val = _cache[key];
        if (val === undefined) return null;
        if (typeof val === 'string') return val;
        return JSON.stringify(val);
    }

    // Re-read one key from the server (another device may have changed it since this
    // page loaded), then return it like getItem
    async function refresh(key) {
        try {
            const resp = await fetch(`${TRANSCODE_BASE}/user/${encodeURIComponent(getUsername())}/settings/${encodeURIComponent(key)}`);
            if (resp.ok) _cache[key] = await resp.json() ?? undefined; // null: not set
        } catch (e) {
            console.warn('[userSettings] Refresh failed:', key, e);
        }
        return getItem(key);
    }

    // Get parsed value directly
    function getParsed(key) {
        if (!MANAGED_KEYS.has(key)) return null;
        const val = _cache[key];
        return val !== undefined ? val : null;
    }

    // Set a settings value (updates cache and writes to server immediately)
    function setItem(key, value) {
        if (!MANAGED_KEYS.has(key)) return;
        let parsed;
        try { parsed = typeof value === 'string' ? JSON.parse(value) : value; } catch (e) { parsed = value; }
        _cache[key] = parsed;
        _doSave(encodeURIComponent(key), parsed);
        // Mirror general_settings to localStorage for the early sync spoiler-blur check
        if (key === 'general_settings') {
            try { localStorage.setItem(key, typeof value === 'string' ? value : JSON.stringify(parsed)); } catch (e) {}
        }
    }

    // Set entries of a map key ({entry: value}, null deletes one). Only those are sent, so
    // entries other tabs or devices saved meanwhile are kept.
    function setEntries(key, entries) {
        if (!MANAGED_KEYS.has(key)) return;
        const map = _cache[key] && typeof _cache[key] === 'object' ? _cache[key] : (_cache[key] = {});
        Object.entries(entries).forEach(([entry, value]) => {
            if (value === null) delete map[entry];
            else map[entry] = value;
        });
        _doSave(encodeURIComponent(key), entries, 'PATCH');
    }

    function setEntry(key, entry, value) {
        setEntries(key, { [entry]: value });
    }

    // Remove a settings key
    function removeItem(key) {
        if (!MANAGED_KEYS.has(key)) return;
        delete _cache[key];
        _doSave(encodeURIComponent(key), null);
    }

    // Check if a key is managed
    function isManagedKey(key) {
        return MANAGED_KEYS.has(key);
    }

    // No-op kept for API compatibility (no pending writes to flush)
    function flushAll() {}

    // List users from server
    async function listUsers() {
        const resp = await fetch(`${TRANSCODE_BASE}/user`);
        const data = await resp.json();
        return data.users || [];
    }

    // Create a user on server
    async function createUser(username) {
        const resp = await fetch(`${TRANSCODE_BASE}/user`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username }),
        });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.error || 'Failed to create user');
        }
        return (await resp.json());
    }

    // Import data blob for user
    async function importData(username, blob) {
        const resp = await fetch(`${TRANSCODE_BASE}/user/${encodeURIComponent(username)}/import`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(blob),
        });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.error || 'Import failed');
        }
        return (await resp.json());
    }

    // --- Initialization ---

    let _initCalled = false;

    async function init() {
        if (_initCalled) return _readyPromise;
        _initCalled = true;

        // ?user=<name>: a link from "Continue on another device" brings its user along
        const url = new URL(location.href);
        if (url.searchParams.has('user')) {
            setUsername(url.searchParams.get('user'));
            url.searchParams.delete('user');
            history.replaceState(history.state, '', url);
        }
        let username = getUsername();

        if (!username) {
            // Check if any users exist
            const users = await listUsers();
            if (users.length > 0) {
                username = users[0];
                setUsername(username);
            } else {
                // Prompt for new username
                username = await _promptNewUser();
                if (!username) {
                    // User cancelled - use a default
                    username = 'default';
                }
                await createUser(username).catch(() => {});
                setUsername(username);
            }
        }

        // Load all settings from server
        try {
            const resp = await fetch(`${TRANSCODE_BASE}/user/${encodeURIComponent(username)}/settings`);
            if (resp.ok) {
                _cache = await resp.json();
            } else if (resp.status === 404) {
                // User dir doesn't exist yet - create it
                await createUser(username).catch(() => {});
                _cache = {};
            }
        } catch (e) {
            console.warn('[userSettings] Failed to load from server:', e);
            _cache = {};
        }

        _ready = true;
        if (_readyResolve) _readyResolve();
    }

    function _promptNewUser() {
        return new Promise(resolve => {
            const name = prompt('Welcome! Please enter a username for your profile:');
            resolve(name ? name.trim() : null);
        });
    }

    // --- Save to server ---

    // `path`: the key, URL-encoded
    function _doSave(path, value, method = 'PUT') {
        const username = getUsername();
        if (!username) return;
        fetch(`${TRANSCODE_BASE}/user/${encodeURIComponent(username)}/settings/${path}`, {
            method,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(value),
        }).catch(e => {
            console.warn('[userSettings] Save failed:', path, e);
        });
    }

    // --- Switch user ---

    async function switchUser(username) {
        flushAll();
        setUsername(username);
        // Reload settings from server
        try {
            const resp = await fetch(`${TRANSCODE_BASE}/user/${encodeURIComponent(username)}/settings`);
            if (resp.ok) {
                _cache = await resp.json();
            } else {
                _cache = {};
            }
        } catch (e) {
            _cache = {};
        }
        // Reload page to reflect new settings
        window.location.reload();
    }

    // --- Setup ready promise ---
    _readyPromise = new Promise(resolve => { _readyResolve = resolve; });

    // --- Expose globally ---
    window.UserSettings = {
        init,
        getItem,
        refresh,
        getParsed,
        setItem,
        setItemImmediate: setItem,
        setEntry,
        setEntries,
        removeItem,
        isManagedKey,
        isReady,
        whenReady,
        getUsername,
        setUsername,
        switchUser,
        listUsers,
        createUser,
        importData,
        flushAll,
        MANAGED_KEYS,
    };
})();
