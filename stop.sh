#!/bin/bash

# Media Library Stop Script
# This script stops all media library processes

echo "🛑 Stopping Media Library..."

# Stop Python processes
echo "⏹️  Stopping Python servers..."
pkill -f "python.*main.py" 2>/dev/null && echo "✅ Main server stopped" || echo "ℹ️  Main server not running"
pkill -f "python.*scripts/transcode_server.py" 2>/dev/null && echo "✅ Transcode server stopped" || echo "ℹ️  Transcode server not running"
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
rm -f /tmp/transcode_server.log

# Clear cache directories to prevent stale data issues
echo "🗑️  Clearing cache..."
rm -rf cache/* 2>/dev/null && echo "✅ TMDB cache cleared" || echo "ℹ️  TMDB cache already empty"
rm -rf output/api/* 2>/dev/null && echo "✅ API cache cleared" || echo "ℹ️  API cache already empty"
rm -rf api/* 2>/dev/null && echo "✅ Old API cache cleared" || echo "ℹ️  Old API cache already empty"
find . -name "*.pyc" -delete 2>/dev/null && echo "✅ Python bytecode cleared" || echo "ℹ️  No Python bytecode to clear"
find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null && echo "✅ Python cache directories cleared" || echo "ℹ️  No Python cache directories to clear"

sleep 2

# Check if any processes are still running
REMAINING=$(pgrep -f "python.*main.py\|python.*scripts/transcode_server.py\|caddy\|python.*http.server\|python.*crawler.py" | wc -l)
if [ "$REMAINING" -eq 0 ]; then
    echo "✅ All processes stopped successfully"
else
    echo "⚠️  Some processes may still be running:"
    pgrep -f "python.*main.py\|python.*scripts/transcode_server.py\|caddy\|python.*http.server\|python.*crawler.py" | head -5
fi

echo ""
echo "🎬 Media Library stopped"
