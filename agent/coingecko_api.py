#!/usr/bin/env python3
"""CoinGecko Pro API client for Longtail Scout.

Usage:
    python3 coingecko_api.py ping
    python3 coingecko_api.py get <path> [query-string]

Examples:
    python3 coingecko_api.py get /coins/markets "vs_currency=usd&per_page=5"
    python3 coingecko_api.py get /onchain/networks/solana/new_pools "page=1"

The API key comes from the COINGECKO_PRO_API_KEY environment variable
(see ../.env.example). It is never printed, logged, or written anywhere.
"""
import json
import os
import sys
import urllib.request

BASE = "https://pro-api.coingecko.com/api/v3"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def call(path: str, query: str = "") -> dict:
    key = os.environ.get("COINGECKO_PRO_API_KEY", "")
    if not key:
        raise RuntimeError(
            "COINGECKO_PRO_API_KEY is not set — copy .env.example to .env "
            "and add your CoinGecko Pro API key")
    url = BASE + path
    if query:
        url += "?" + query
    request = urllib.request.Request(url)
    request.add_header("x-cg-pro-api-key", key)
    request.add_header("Accept", "application/json")
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=30) as response:
        return json.load(response)


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    cmd = sys.argv[1]
    if cmd == "ping":
        print(json.dumps(call("/ping")))
    elif cmd == "get":
        if len(sys.argv) < 3:
            print("usage: coingecko_api.py get <path> [query-string]")
            sys.exit(2)
        path = sys.argv[2]
        if not path.startswith("/"):
            path = "/" + path
        query = sys.argv[3] if len(sys.argv) > 3 else ""
        print(json.dumps(call(path, query)))
    else:
        print(f"unknown command: {cmd}")
        sys.exit(2)


if __name__ == "__main__":
    main()
