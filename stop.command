#!/bin/bash

# Media Library Stop Script
# This script stops all media library processes
# Use --skip-flask to skip killing the Flask main.py process (for API-initiated shutdowns)

SKIP_FLASK=false
if [ "$1" = "--skip-flask" ]; then
    SKIP_FLASK=true
fi

echo "🛑 Stopping Media Library..."

TRANS_PID_LIST=$(pgrep -f "python.*scripts/transcode_server.py" || true)

# Stop Python processes
echo "⏹️  Stopping Python servers..."
if [ -n "$TRANS_PID_LIST" ]; then
    echo "$TRANS_PID_LIST" | while read -r PID; do
        [ -n "$PID" ] || continue
        pkill -TERM -P "$PID" 2>/dev/null || true
    done
    sleep 1
    echo "$TRANS_PID_LIST" | while read -r PID; do
        [ -n "$PID" ] || continue
        pkill -KILL -P "$PID" 2>/dev/null || true
    done
fi
if [ "$SKIP_FLASK" = false ]; then
    pkill -f "python.*main.py" 2>/dev/null && echo "✅ Main server stopped" || echo "ℹ️  Main server not running"
else
    echo "ℹ️  Skipping Flask main.py process (API-initiated shutdown)"
fi
pkill -f "python.*scripts/transcode_server.py" 2>/dev/null && echo "✅ Transcode server stopped" || echo "ℹ️  Transcode server not running"
pkill -f "python.*http.server" 2>/dev/null && echo "✅ HTTP server stopped" || echo "ℹ️  HTTP server not running"
lsof -ti:5001 | xargs kill -9 2>/dev/null && echo "✅ Port 5001 killed" || echo "ℹ️  Port 5001 not in use"

# Stop lingering ffmpeg workers started by the transcode server
pkill -f "ffmpeg.*frag_keyframe\+empty_moov\+default_base_moof" 2>/dev/null && echo "✅ Live MP4 transcodes stopped" || echo "ℹ️  No live MP4 ffmpeg transcodes running"
pkill -f "ffmpeg.*/tmp/transcode_hls/" 2>/dev/null && echo "✅ HLS ffmpeg jobs stopped" || echo "ℹ️  No HLS ffmpeg jobs running"
pkill -f "ffmpeg.*/tmp/transcode_segments/" 2>/dev/null && echo "✅ Seek-cache ffmpeg jobs stopped" || echo "ℹ️  No seek-cache ffmpeg jobs running"
pkill -f "ffmpeg.*/tmp/transcode_stills/" 2>/dev/null && echo "✅ Still-image ffmpeg jobs stopped" || echo "ℹ️  No still-image ffmpeg jobs running"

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
# NOTE: cache/tmdb is preserved across restarts so the UI works offline.
#       start.command aborts if cache/ grows beyond a sane size.
echo "🗑️  Clearing cache..."
rm -rf output/api/* 2>/dev/null && echo "✅ API cache cleared" || echo "ℹ️  API cache already empty"
rm -rf api/* 2>/dev/null && echo "✅ Old API cache cleared" || echo "ℹ️  Old API cache already empty"
find . -name "*.pyc" -delete 2>/dev/null && echo "✅ Python bytecode cleared" || echo "ℹ️  No Python bytecode to clear"
find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null && echo "✅ Python cache directories cleared" || echo "ℹ️  No Python cache directories to clear"

sleep 2

# Check if any processes are still running
REMAINING=$(pgrep -f "python.*main.py\|python.*scripts/transcode_server.py\|caddy\|python.*http.server\|python.*crawler.py\|ffmpeg.*frag_keyframe\+empty_moov\+default_base_moof\|ffmpeg.*/tmp/transcode_hls/\|ffmpeg.*/tmp/transcode_segments/\|ffmpeg.*/tmp/transcode_stills/" | wc -l)
if [ "$REMAINING" -eq 0 ]; then
    echo "✅ All processes stopped successfully"
else
    echo "⚠️  Some processes may still be running:"
    pgrep -fal "python.*main.py\|python.*scripts/transcode_server.py\|caddy\|python.*http.server\|python.*crawler.py\|ffmpeg.*frag_keyframe\+empty_moov\+default_base_moof\|ffmpeg.*/tmp/transcode_hls/\|ffmpeg.*/tmp/transcode_segments/\|ffmpeg.*/tmp/transcode_stills/" | head -5
fi

echo ""
echo "🎬 Media Library stopped"
