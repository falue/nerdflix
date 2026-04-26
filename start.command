#!/bin/bash

# Media Library Start Script
# This script starts the media library and opens the correct webpage

echo "🎬 Starting Media Library..."

# Get the directory where this script is located
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )"
cd "$SCRIPT_DIR"

# Guard against a runaway TMDB cache (kept across restarts for offline use)
CACHE_DIR="cache"
CACHE_MAX_BYTES=$((3 * 1024 * 1024 * 1024))  # 3 GB
if [ -d "$CACHE_DIR" ]; then
    CACHE_BYTES=$(find "$CACHE_DIR" -type f -print0 2>/dev/null | xargs -0 stat -f%z 2>/dev/null | awk '{s+=$1} END {print s+0}')
    CACHE_HUMAN=$(du -sh "$CACHE_DIR" 2>/dev/null | awk '{print $1}')
    if [ "${CACHE_BYTES:-0}" -gt "$CACHE_MAX_BYTES" ]; then
        echo "❌ Cache folder '$CACHE_DIR' is ${CACHE_HUMAN} (> 3 GB)."
        echo "   Aborting start. Inspect or prune it (e.g. 'rm -rf $CACHE_DIR/tmdb') and try again."
        exit 1
    else
        echo "ℹ️  Cache folder '$CACHE_DIR' size: ${CACHE_HUMAN:-0}"
    fi
fi

# Kill any existing processes
echo "🛑 Stopping any existing processes..."
pkill -f "python.*main.py" 2>/dev/null || true
pkill -f "python.*scripts/transcode_server.py" 2>/dev/null || true
pkill -f "caddy" 2>/dev/null || true
pkill -f "python.*http.server" 2>/dev/null || true
sleep 2

# Start with Caddy for proper video streaming
echo "🚀 Starting Caddy server for html serving..."

# Check if Caddy is available
if command -v caddy &> /dev/null; then
    # Start Caddy in background
    caddy run --config Caddyfile &
    CADDY_PID=$!
    
    # Wait a moment for Caddy to start
    sleep 3
    
    # Test if Caddy is responding
    if curl -s "http://localhost:8080" > /dev/null; then
        echo "✅ Caddy server started (PID: $CADDY_PID)"
        echo "✅ Server is running at: http://localhost:8080"
        SERVER_PID=$CADDY_PID
    else
        echo "❌ Caddy failed to start"
        exit 1
    fi
else
    echo "⚠️  Caddy not found, falling back to Python HTTP server"
    echo "⚠️  Note: MKV files and video seeking may not work properly"
    
    # Start simple HTTP server as fallback
    python3 -m http.server 8080 > /dev/null 2>&1 &
    SERVER_PID=$!
    
    # Wait a moment for server to start
    sleep 3
    
    # Test if server is responding
    if curl -s "http://localhost:8080" > /dev/null; then
        echo "✅ HTTP server started (PID: $SERVER_PID)"
        echo "✅ Server is running at: http://localhost:8080"
    else
        echo "❌ Failed to start server!"
        exit 1
    fi
fi

# Use the homebrew python3 that has Flask installed
PYTHON3=$(which python3.13 2>/dev/null || which python3.12 2>/dev/null || which python3.11 2>/dev/null || which python3)

# Detect the canonical LAN IP once and share it with the backend.
# This is the SAME value printed at the end of this script, so the frontend
# "Network Access" URL in settings matches exactly.
if command -v ipconfig &> /dev/null; then
    IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "")
elif command -v hostname &> /dev/null; then
    IP=$(hostname -I 2>/dev/null | awk '{print $1}')
else
    IP=""
fi
export NERDFLIX_NETWORK_IP="$IP"
export NERDFLIX_NETWORK_PORT="8080"

# Start Python media server with watcher and WebSocket
echo "🎬 Starting Python media server with file watcher..."
$PYTHON3 main.py server --no-caddy > /tmp/media_server.log 2>&1 &
MEDIA_SERVER_PID=$!

# Start transcode server
echo "🎞️  Starting transcode server..."
$PYTHON3 scripts/transcode_server.py > /tmp/transcode_server.log 2>&1 &
TRANSCODE_SERVER_PID=$!

# Wait a moment for media server to start
sleep 3

# Check if media server is running
if kill -0 $MEDIA_SERVER_PID 2>/dev/null; then
    echo "✅ Media server started (PID: $MEDIA_SERVER_PID)"
    echo "📁 File watcher is monitoring the media directory"
    echo "📡 WebSocket server integrated (port 5001)"
else
    echo "❌ Media server failed to start"
    echo "Check logs: tail -f /tmp/media_server.log"
    exit 1
fi

if kill -0 $TRANSCODE_SERVER_PID 2>/dev/null; then
    echo "✅ Transcode server started (PID: $TRANSCODE_SERVER_PID)"
    echo "🎞️  Transcode server is running at: http://localhost:9090"
else
    echo "❌ Transcode server failed to start"
    echo "Check logs: tail -f /tmp/transcode_server.log"
    exit 1
fi

# Wait a moment for server to start
sleep 3

# Test if server is responding
if curl -s "http://localhost:8080" > /dev/null; then
    echo "✅ Server is running at: http://localhost:8080"
    
    # Open browser
    echo "🌐 Opening browser..."
    if command -v open &> /dev/null; then
        # macOS
        open "http://localhost:8080"
    elif command -v xdg-open &> /dev/null; then
        # Linux
        xdg-open "http://localhost:8080"
    elif command -v start &> /dev/null; then
        # Windows
        start "http://localhost:8080"
    else
        echo "Could not detect browser command. Please open manually: http://localhost:8080"
    fi
    
    echo ""
    echo "🎉 Media Library is ready!"
    echo "� File watcher is monitoring for changes"
    echo "�📱 Access from other devices using your IP address"
    echo "🛑 Run './stop.command' to stop all services"
    echo "📋 Media server logs: tail -f /tmp/media_server.log"
    echo "📋 Transcode server logs: tail -f /tmp/transcode_server.log"
    
    # Show IP addresses (detected above, shared with the backend via env var)
    echo ""
    echo "🌍 Network Access:"
    echo "   Local: http://localhost:8080"
    echo "   Network: http://${IP:-Unknown}:8080"
    
else
    echo "❌ Failed to start server!"
    exit 1
fi
