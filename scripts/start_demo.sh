#!/usr/bin/env bash
# One container, two processes: the API (internal only) and the Streamlit UI (the public port).
set -euo pipefail
export DEMO_MODE=true
export DB_URL="${DB_URL:-sqlite:///data/matchmind.db}"
export UPLOAD_DIR="${UPLOAD_DIR:-data/uploads}"
export MATCHMIND_API_URL=http://127.0.0.1:8000

python -m scripts.build_seed
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 &
for _ in $(seq 60); do
  python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health')" 2>/dev/null && break
  sleep 1
done
# CORS/XSRF protection are off only because the Space serves the app from an iframe proxy.
exec python -m streamlit run ui/Home.py --server.address 0.0.0.0 --server.port "${PORT:-7860}" \
  --server.headless true --server.enableCORS false --server.enableXsrfProtection false
