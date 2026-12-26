#!/bin/sh
# Runs the test files side by side, the slow OCR ones in three parts each.
# Usage: run-tests.sh PYTHON
python=${1:-python3}
logs=$(mktemp -d "${TMPDIR:-/tmp}/pdf-redact-tests.XXXXXX") || exit 1

run() { # file, part, parts
    log="$logs/$(basename "$1" .py)-$2"
    "$python" -m pytest -q --tb=short -W ignore -p no:cacheprovider \
        --shard "$2/$3" "$1" >"$log.log" 2>&1
    echo $? >"$log.code"
}

for file in tests/test_*.py; do
    case $file in
    *ocr*) for part in 1 2 3; do run "$file" $part 3 & done ;;
    *) run "$file" 1 1 & ;;
    esac
done
wait

status=0
for log in "$logs"/*.log; do
    name=$(basename "$log" .log)
    if [ "$(cat "$logs/$name.code")" = 0 ]; then
        echo "$name: $(tail -n 1 "$log")"
    else
        status=1
        echo "$name: FAILED"
        cat "$log"
    fi
done
rm -r "${logs:?}"
exit $status
