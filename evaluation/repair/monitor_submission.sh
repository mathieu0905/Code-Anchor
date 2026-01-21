#!/bin/bash
# 监控批量提交进度

TASK_ID="$1"

if [ -z "$TASK_ID" ]; then
    echo "Usage: $0 <task_id>"
    echo ""
    echo "Current running tasks:"
    ls -1 /tmp/claude/tasks/*.output 2>/dev/null | while read f; do
        id=$(basename "$f" .output)
        echo "  $id"
    done
    exit 1
fi

OUTPUT_FILE="/tmp/claude/tasks/${TASK_ID}.output"

if [ ! -f "$OUTPUT_FILE" ]; then
    echo "Task $TASK_ID not found"
    exit 1
fi

echo "Monitoring task: $TASK_ID"
echo "Press Ctrl+C to stop monitoring"
echo ""

tail -f "$OUTPUT_FILE"
