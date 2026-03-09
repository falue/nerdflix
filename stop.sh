#!/bin/bash

# Media Library Stop Script
# This script stops all media library processes

echo "🛑 Stopping Media Library..."

# Stop Python processes
echo "⏹️  Stopping Python servers..."
pkill -f "python.*main.py" 2>/dev/null && echo "✅ Main server stopped" || echo "ℹ️  Main server not running"
pkill -f "python.*http.server" 2>/dev/null && echo "✅ HTTP server stopped" || echo "ℹ️  HTTP server not running"
lsof -ti:5001 | xargs kill -9 2>/dev/null && echo "✅ Port 5001 killed" || echo "ℹ️  Port 5001 not in use"

# Stop Caddy
echo "⏹️  Stopping Caddy..."
pkill -f "caddy" 2>/dev/null && echo "✅ Caddy stopped" || echo "ℹ️  Caddy not running"

# Stop Media Crawler
echo "⏹️  Stopping Media Crawler..."
pkill -f "python.*crawler.py" 2>/dev/null && echo "✅ Media crawler stopped" || echo "ℹ️  Media crawler not running"

# Additional cleanup
echo "🧹 Cleaning up..."
rm -f /tmp/media_server.log
sleep 2

# Check if any processes are still running
REMAINING=$(pgrep -f "python.*main.py\|caddy\|python.*http.server\|python.*crawler.py" | wc -l)
if [ "$REMAINING" -eq 0 ]; then
    echo "✅ All processes stopped successfully"
else
    echo "⚠️  Some processes may still be running:"
    pgrep -f "python.*main.py\|caddy\|python.*http.server\|python.*crawler.py" | head -5
fi

echo ""
echo "🎬 Media Library stopped"
