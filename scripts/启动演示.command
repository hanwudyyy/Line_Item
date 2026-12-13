#!/bin/bash
set -e
cd "$(dirname "$0")/.."
if [[ ! -x .isolated/bin/python ]]; then
    echo '请先按 README.md 建立环境'
    exit 1
fi
if curl -fsS --max-time 2 http://127.0.0.1:8513/_stcore/health >/dev/null 2>&1; then
    open http://127.0.0.1:8513
else
    .isolated/bin/python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8513 --server.headless false
fi
