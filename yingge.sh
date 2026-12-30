#!/usr/bin/env bash
set -eu

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
python=./.venv/Scripts/python.exe
if [[ ! -f "$python" ]]; then
    echo '找不到 Windows Python，请按 README.md 中的 PowerShell 步骤创建 .venv。' >&2
    exit 1
fi

mode=${1:-run}
if (( $# )); then shift; fi
case "$mode" in
    run)   exec "$python" -B yingge.py "$@" ;;
    test)  exec "$python" -X utf8 -B -m unittest discover -s tests -t . "$@" ;;
    diagnose) exec "$python" -X utf8 -B yingge.py --diagnose "$@" ;;
    debug) exec "$python" -X utf8 -B -m pdb yingge.py "$@" ;;
    *)     echo '用法：./yingge.sh [run|test|debug|diagnose]' >&2; exit 2 ;;
esac
