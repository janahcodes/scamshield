#!/usr/bin/env bash
# Package the Chrome extension pointed at a deployed ScamShield server.
#   scripts/package-extension.sh                 (reads app_url from terraform output)
#   scripts/package-extension.sh https://scamshield.example.com
#
# Writes dist/scamshield-extension/ (load it unpacked in chrome://extensions)
# and dist/scamshield-extension.zip. The copy in extension/ stays pointed at
# the local stack, so local development is unchanged.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
URL="${1:-$(cd "$ROOT/infra/live" && terraform output -raw app_url)}"
URL="${URL%/}"
case "$URL" in http://*|https://*) ;; *) echo "not a web address: $URL" >&2; exit 1 ;; esac

OUT="$ROOT/dist/scamshield-extension"
rm -rf "$OUT" "$OUT.zip"
mkdir -p "$ROOT/dist"
cp -R "$ROOT/extension" "$OUT"

python3 - "$OUT" "$URL" <<'PY'
import json, sys
from pathlib import Path
out, url = Path(sys.argv[1]), sys.argv[2]
LOCAL = "http://localhost:8090"
for name in ("background.js", "popup.js"):
    p = out / name
    s = p.read_text()
    assert LOCAL in s, f"{name}: default server not found"
    p.write_text(s.replace(LOCAL, url))
m = json.loads((out / "manifest.json").read_text())
m["host_permissions"] = [f"{url}/*"]   # only the deployed server, no localhost
(out / "manifest.json").write_text(json.dumps(m, indent=2) + "\n")
PY

(cd "$ROOT/dist" && zip -qr scamshield-extension.zip scamshield-extension)
echo "Extension now checks links with $URL"
echo "  load unpacked: $OUT"
echo "  zip:           $OUT.zip"
