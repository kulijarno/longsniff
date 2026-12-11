#!/usr/bin/env python3
"""Longsniff web UI.

Serves the frontend (index.html) and a small JSON API:

    /api/sniff?q=<mint or symbol>

The Coingecko API key is read from the COINGECKO_API_KEY environment variable
(copy .env.example to .env) and never leaves the server.

Run:  python app.py   then open http://localhost:8000
"""
import json, os, sys
from http.server import HTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from longsniff import analyze, search_pools, looks_like_mint


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        if self.path.startswith("/api/sniff"):
            q = (parse_qs(urlparse(self.path).query).get("q") or [""])[0].strip()
            if not q:
                return self._json(400, {"error": "pass ?q=<mint or symbol>"})
            mint = q
            if not looks_like_mint(q):
                pools = search_pools(q)
                cand = None
                for p in pools:
                    base = ((p.get("relationships") or {}).get("base_token") or {}).get("data", {}).get("id", "")
                    if base.startswith("solana_"):
                        cand = base[len("solana_"):]; break
                if not cand:
                    return self._json(404, {"error": "no pools found for '%s' on Solana" % q})
                mint = cand
            try:
                d, err = analyze(mint)
            except Exception as e:
                return self._json(500, {"error": str(e)})
            if err:
                return self._json(404, {"error": err})
            return self._json(200, d)
        return super().do_GET()

    def _json(self, code, obj):
        body = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print("Longsniff UI on http://localhost:%d" % port)
    HTTPServer(("0.0.0.0", port), Handler).serve_forever()
