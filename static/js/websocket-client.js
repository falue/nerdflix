// WebSocket Client JavaScript - All WebSocket related functionality

// Global status client variable
let statusClient;

// ===== WEBSOCKET STATUS CLIENT =====

class StatusClient {
    constructor() {
        this.socket = io(`${window.location.protocol}//${window.location.hostname}:5001`);
        this.statusIndicator = document.getElementById('status-indicator');
        this.statusDot = document.getElementById('status-dot');
        this.statusText = document.getElementById('status-text');
        this.isConnected = false;
        this.lastStatus = null;
        this.setupEventHandlers();
    }
    
    setupEventHandlers() {
        this.socket.on('connect', () => {
            console.log('🔌 WebSocket connected');
            this.isConnected = true;
            this.updateStatus({status: 'connected', message: 'Connected'});
        });
        
        this.socket.on('disconnect', () => {
            console.log('❌ WebSocket disconnected');
            this.isConnected = false;
            this.updateStatus({status: 'disconnected', message: 'Disconnected from media library'});
        });
        
        this.socket.on('status', (data) => {
            console.log('📡 WebSocket status received:', data);
            this.updateStatus(data);
            // Problems with titles new to the library: on computers only, not in TV mode
            if (data.preflight && !window.TvMode.on && matchMedia('(pointer: fine)').matches) {
                Preflight.show(data.preflight, { title: 'Problems with new titles', errorsOnly: true });
            }
        });
        
        this.socket.on('error', (data) => {
            console.log('🚨 WebSocket error received:', data);
            this.updateStatus({status: 'error', message: data.message || 'Unknown error'});
        });
        
        this.socket.on('connect_error', (error) => {
            console.log('🚨 WebSocket connection error:', error);
            this.updateStatus({status: 'error', message: 'Connection failed'});
        });
    }
    
    startConnectionCheck() {
        setInterval(() => {
            if (!this.isConnected) {
                this.updateStatus({status: 'disconnected', message: 'Not connected'});
            }
        }, 5000);
    }
    
    updateStatus(data) {
        const status = data.status || 'idling';
        const message = data.message || '';
        const showNotification = data.showNotification || false;
        // Loaded cards are outdated; core.js nav then loads pages instead of filtering
        if (data.libraryUpdated) this.libraryUpdated = true;

        if (this.statusDot) {
            this.statusDot.style.display = 'block';
            this.statusDot.className = 'status-dot';
            
            if (status === 'scanning') {
                this.statusDot.classList.add('scanning');
                this.statusIndicator.classList.remove('idling');
            } else if (status === 'generating') {
                this.statusDot.classList.add('generating');
                this.statusIndicator.classList.remove('idling');
            } else if (status === 'error') {
                this.statusDot.classList.add('error');
                this.statusIndicator.classList.remove('idling');
            } else if (status === 'disconnected') {
                this.statusDot.classList.add('error');
                this.statusIndicator.classList.remove('idling');
            } else if (status === 'connected' || status === 'idling') {
                this.statusIndicator.classList.add('idling');
                this.statusDot.style.background = '#4ade80';
                this.statusDot.style.animation = 'pulse 2s infinite';
            }
        }
        
        if (this.statusText) {
            if (message) {
                this.statusText.textContent = message;
            } else if (status === 'connected') {
                this.statusText.textContent = 'Connected';
            } else if (status === 'disconnected') {
                this.statusText.textContent = 'Disconnected';
            } else if (status === 'idling') {
                this.statusText.textContent = 'Idling';
            } else {
                const statusStr = String(status);
                this.statusText.textContent = statusStr.charAt(0).toUpperCase() + statusStr.slice(1);
            }
        }

        // Posters of updated titles, not on title pages (/media/...)
        this.statusIndicator.querySelectorAll('.status-poster').forEach(img => img.remove());
        if (!location.pathname.startsWith('/media/')) {
            for (const url of data.posters || []) {
                const img = document.createElement('img');
                img.className = 'status-poster';
                img.src = url;
                this.statusIndicator.append(img);
            }
        }

        if(showNotification) {
            window.showNotification(this.statusText.textContent, status);
        }
    }
    
    sendCommand(command, payload) {
        if (this.isConnected) {
            const msg = Object.assign({command: command}, payload || {});
            console.log('📤 Sending WebSocket command:', msg);
            this.socket.emit('command', msg);
        } else {
            console.error('❌ Cannot send command: WebSocket not connected');
        }
    }
}

// ===== SYSTEM FUNCTIONS USING WEBSOCKET =====

function regenerateAll() {
    // Close settings popover first
    if (typeof window.toggleSettings === 'function') {
        window.toggleSettings();
    }
    
    if (statusClient && statusClient.isConnected) {
        statusClient.sendCommand('regenerate');
        if (typeof window.showNotification === 'function') {
            window.showNotification('Library regeneration initiated', 'success');
        }
    } else {
        if (typeof window.showNotification === 'function') {
            window.showNotification('WebSocket not connected. Cannot send command.', 'error');
        }
    }
}

function showTmdbIdDialog() {
    if (!window.currentMediaInfo) return;
    
    const currentTmdbId = prompt(
        `Enter TMDB ID for "${window.currentMediaInfo.title}":\n\nYou can enter:\n- A pure number (e.g., 1236153)\n- A TMDB URL (e.g., https://www.themoviedb.org/movie/1236153-mercy)`,
        ''
    );
    
    if (currentTmdbId !== null) {
        let tmdbId = currentTmdbId.trim();
        
        if (tmdbId.includes('themoviedb.org/')) {
            const match = tmdbId.match(/\/(\d+)(?:-[^\/]*)?(?:\/|$)/);
            if (match) {
                tmdbId = match[1];
            } else {
                alert('Invalid TMDB URL format');
                return;
            }
        }
        
        if (!/^\d+$/.test(tmdbId)) {
            alert('TMDB ID must be a valid number');
            return;
        }
        
        if (statusClient) {
            statusClient.socket.emit('command', {
                command: 'set_tmdb_id',
                media_path: window.currentMediaInfo.path,
                tmdb_id: parseInt(tmdbId)
            });
        }
    }
}

// ===== WEBSOCKET INITIALIZATION =====

function initializeWebSocketClient() {
    if (typeof io !== 'undefined') {
        statusClient = new StatusClient();
        window.statusClient = statusClient;
    }
}

// Export functions for global access
window.regenerateAll = regenerateAll;
window.showTmdbIdDialog = showTmdbIdDialog;
window.initializeWebSocketClient = initializeWebSocketClient;
