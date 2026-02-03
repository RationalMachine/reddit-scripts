#!/bin/bash
# Open the most recent Reddit Harvest report
# Usage: ./open_latest_report.sh

OUTPUT_DIR="/Users/aditya/Documents/Scripts/Reddit/out"

if [ -d "$OUTPUT_DIR" ]; then
    latest_md=$(ls -t "$OUTPUT_DIR"/*.md 2>/dev/null | head -1)
    if [ -n "$latest_md" ]; then
        open "$latest_md"
    else
        echo "No Markdown reports found in $OUTPUT_DIR"
    fi
else
    echo "Output directory not found: $OUTPUT_DIR"
fi
