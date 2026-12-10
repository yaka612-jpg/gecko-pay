"""Entry point to start the GeckoPay HTTP server."""

from __future__ import annotations

from http.server import ThreadingHTTPServer

from geckopay.app import GeckoPayApp, make_handler
from geckopay.config import load_settings


def main() -> None:
    settings = load_settings()
    app = GeckoPayApp(settings)
    server = ThreadingHTTPServer((settings.host, settings.port), make_handler(app))
    print(f"GeckoPay running at http://{settings.host}:{settings.port}")
    print(f"Solana cluster: {settings.solana_cluster} ({settings.solana_rpc_url})")
    print(f"CoinGecko tier: {settings.coingecko_api_tier}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down GeckoPay...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
