"""CoinGecko REST API v3 & Onchain (GeckoTerminal) client with TTL caching."""

from __future__ import annotations

import json
import math
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from .config import Settings

SUPPORTED_FIATS: dict[str, dict[str, str]] = {
    "usd": {"symbol": "$", "name": "US Dollar"},
    "hkd": {"symbol": "HK$", "name": "Hong Kong Dollar"},
    "eur": {"symbol": "€", "name": "Euro"},
    "gbp": {"symbol": "£", "name": "British Pound"},
    "jpy": {"symbol": "¥", "name": "Japanese Yen"},
    "sgd": {"symbol": "S$", "name": "Singapore Dollar"},
    "twd": {"symbol": "NT$", "name": "Taiwan Dollar"},
    "aud": {"symbol": "A$", "name": "Australian Dollar"},
    "cad": {"symbol": "C$", "name": "Canadian Dollar"},
    "myr": {"symbol": "RM", "name": "Malaysian Ringgit"},
    "php": {"symbol": "₱", "name": "Philippine Peso"},
    "ngn": {"symbol": "₦", "name": "Nigerian Naira"},
}

CURATED_SOLANA_TOKENS: list[dict[str, Any]] = [
    {
        "symbol": "SOL",
        "name": "Solana",
        "mint": "So11111111111111111111111111111111111111112",
        "coingecko_id": "solana",
        "decimals": 9,
        "native": True,
    },
    {
        "symbol": "USDC",
        "name": "USD Coin",
        "mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
        "coingecko_id": "usd-coin",
        "decimals": 6,
        "native": False,
    },
    {
        "symbol": "USDT",
        "name": "Tether",
        "mint": "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
        "coingecko_id": "tether",
        "decimals": 6,
        "native": False,
    },
    {
        "symbol": "JUP",
        "name": "Jupiter",
        "mint": "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",
        "coingecko_id": "jupiter-exchange-solana",
        "decimals": 6,
        "native": False,
    },
    {
        "symbol": "BONK",
        "name": "Bonk",
        "mint": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
        "coingecko_id": "bonk",
        "decimals": 5,
        "native": False,
    },
    {
        "symbol": "PYTH",
        "name": "Pyth Network",
        "mint": "HZ1JovNiVvGrGNiiYvEozEVgZ58xaU3RKwX8eACQBCt3",
        "coingecko_id": "pyth-network",
        "decimals": 6,
        "native": False,
    },
    {
        "symbol": "WIF",
        "name": "dogwifhat",
        "mint": "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm",
        "coingecko_id": "dogwifcoin",
        "decimals": 6,
        "native": False,
    },
]

CURATED_BY_MINT = {t["mint"]: t for t in CURATED_SOLANA_TOKENS}
CURATED_BY_SYMBOL = {t["symbol"]: t for t in CURATED_SOLANA_TOKENS}


class CoinGeckoError(RuntimeError):
    """Raised when a CoinGecko API request fails."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class _CacheEntry:
    expires_at: float
    value: Any


class CoinGeckoClient:
    """Thread-safe CoinGecko API v3 + Onchain Solana client with short TTL cache."""

    def __init__(self, settings: Settings, timeout_sec: float = 12.0) -> None:
        self.settings = settings
        self.timeout_sec = timeout_sec
        self._cache: dict[str, _CacheEntry] = {}
        self._lock = threading.Lock()

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "User-Agent": "GeckoPay/0.1 (+https://github.com/geckopay)",
        }
        if self.settings.coingecko_api_key:
            if self.settings.coingecko_api_tier == "pro":
                headers["x-cg-pro-api-key"] = self.settings.coingecko_api_key
            elif self.settings.coingecko_api_tier == "demo":
                headers["x-cg-demo-api-key"] = self.settings.coingecko_api_key
        return headers

    def _fetch_cached_json(
        self,
        url: str,
        headers: dict[str, str],
        label: str,
        ttl_sec: int = 30,
    ) -> Any:
        now = time.monotonic()
        with self._lock:
            entry = self._cache.get(url)
            if entry and entry.expires_at > now:
                return entry.value

        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                raw = resp.read().decode("utf-8")
                payload = json.loads(raw)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise CoinGeckoError(
                f"CoinGecko HTTP {exc.code} on {label}: {detail}",
                status_code=exc.code,
            ) from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise CoinGeckoError(f"CoinGecko request failed on {label}: {exc}") from exc

        with self._lock:
            self._cache[url] = _CacheEntry(expires_at=now + ttl_sec, value=payload)
        return payload

    def get_json(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        ttl_sec: int = 30,
    ) -> Any:
        """Execute a cached GET request against CoinGecko API v3."""
        query = urllib.parse.urlencode(
            {k: v for k, v in (params or {}).items() if v is not None}
        )
        url = f"{self.settings.coingecko_base_url}{path}"
        if query:
            url = f"{url}?{query}"
        return self._fetch_cached_json(url, self._headers(), path, ttl_sec=ttl_sec)

    def get_geckoterminal_json(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        ttl_sec: int = 45,
    ) -> Any:
        """Fallback to CoinGecko's public GeckoTerminal API v2 when no CG API key is set."""
        query = urllib.parse.urlencode(
            {k: v for k, v in (params or {}).items() if v is not None}
        )
        url = f"https://api.geckoterminal.com/api/v2{path}"
        if query:
            url = f"{url}?{query}"
        headers = {
            "Accept": "application/json",
            "User-Agent": "GeckoPay/0.1 (+https://github.com/geckopay)",
        }
        return self._fetch_cached_json(url, headers, f"geckoterminal:{path}", ttl_sec=ttl_sec)

    def get_simple_prices(
        self,
        coin_ids: list[str],
        vs_currencies: list[str],
    ) -> dict[str, dict[str, Any]]:
        """Fetch CoinGecko simple/price for market tokens across fiat currencies."""
        return self.get_json(
            "/simple/price",
            params={
                "ids": ",".join(coin_ids),
                "vs_currencies": ",".join(c.lower() for c in vs_currencies),
                "include_24hr_change": "true",
                "include_last_updated_at": "true",
            },
            ttl_sec=90,
        )

    def get_fiat_per_usd(self, fiat: str) -> float:
        """Derive fiat/USD exchange rate using CoinGecko, with live FX fallback on shared-IP 429."""
        fiat_l = fiat.lower()
        if fiat_l == "usd":
            return 1.0
        try:
            data = self.get_simple_prices(["usd-coin"], ["usd", fiat_l])
            usdc = data.get("usd-coin", {})
            usd_val = float(usdc.get("usd") or 0)
            fiat_val = float(usdc.get(fiat_l) or 0)
            if usd_val > 0 and fiat_val > 0:
                return fiat_val / usd_val
        except CoinGeckoError as exc:
            if exc.status_code != 429:
                raise

        # Live FX fallback when public-tier CoinGecko IP is rate-limited
        fx = self._fetch_cached_json(
            "https://open.er-api.com/v6/latest/USD",
            {"Accept": "application/json", "User-Agent": "GeckoPay/0.1"},
            "open-er-api",
            ttl_sec=600,
        )
        rate = _to_float_or_none((fx.get("rates") or {}).get(fiat.upper()))
        if not rate or rate <= 0:
            raise CoinGeckoError(f"Fiat rate unavailable for {fiat.upper()}")
        return rate

    def get_onchain_token_price(self, mint_address: str) -> dict[str, Any]:
        """Fetch live onchain USD price and 24h metrics for any Solana mint."""
        if self.settings.coingecko_api_key:
            try:
                payload = self.get_json(
                    f"/onchain/simple/networks/solana/token_price/{mint_address}",
                    params={
                        "include_market_cap": "true",
                        "include_24hr_vol": "true",
                        "include_24hr_price_change": "true",
                    },
                    ttl_sec=30,
                )
                attrs = (payload.get("data") or {}).get("attributes") or {}
                prices = attrs.get("token_prices") or {}
                changes = attrs.get("h24_price_change_percentage") or {}
                vols = attrs.get("h24_volume_usd") or {}
                mcaps = attrs.get("market_cap_usd") or {}
                raw_price = prices.get(mint_address)
                if raw_price is None:
                    for k, v in prices.items():
                        if k.lower() == mint_address.lower():
                            raw_price = v
                            break
                if raw_price is not None:
                    return {
                        "mint": mint_address,
                        "price_usd": float(raw_price),
                        "change_24h_pct": _to_float_or_none(changes.get(mint_address)),
                        "volume_24h_usd": _to_float_or_none(vols.get(mint_address)),
                        "market_cap_usd": _to_float_or_none(mcaps.get(mint_address)),
                    }
            except CoinGeckoError as exc:
                if exc.status_code not in (401, 403):
                    raise

        # Public-tier fallback via CoinGecko's GeckoTerminal API v2
        gt = self.get_geckoterminal_json(
            f"/networks/solana/tokens/{mint_address}",
            ttl_sec=30,
        )
        t_attr = (gt.get("data") or {}).get("attributes") or {}
        vol_h24 = _to_float_or_none((t_attr.get("volume_usd") or {}).get("h24"))
        return {
            "mint": mint_address,
            "price_usd": _to_float_or_none(t_attr.get("price_usd")),
            "change_24h_pct": None,
            "volume_24h_usd": vol_h24,
            "market_cap_usd": _to_float_or_none(t_attr.get("market_cap_usd") or t_attr.get("fdv_usd")),
            "coingecko_coin_id": t_attr.get("coingecko_coin_id"),
        }

    def get_onchain_token_details(self, mint_address: str) -> dict[str, Any]:
        """Fetch onchain token profile, security metadata, and top liquidity pools."""
        use_cg = bool(self.settings.coingecko_api_key)
        token_attrs: dict[str, Any] = {}
        info_attrs: dict[str, Any] = {}
        pools_raw: list[dict[str, Any]] = []

        if use_cg:
            try:
                token_resp = self.get_json(
                    f"/onchain/networks/solana/tokens/{mint_address}",
                    ttl_sec=60,
                )
                token_attrs = (token_resp.get("data") or {}).get("attributes") or {}
                try:
                    info_resp = self.get_json(
                        f"/onchain/networks/solana/tokens/{mint_address}/info",
                        ttl_sec=120,
                    )
                    info_attrs = (info_resp.get("data") or {}).get("attributes") or {}
                except CoinGeckoError:
                    info_attrs = {}
                try:
                    pools_resp = self.get_json(
                        f"/onchain/networks/solana/tokens/{mint_address}/pools",
                        params={"page": 1},
                        ttl_sec=60,
                    )
                    pools_raw = pools_resp.get("data") or []
                except CoinGeckoError:
                    pools_raw = []
            except CoinGeckoError as exc:
                if exc.status_code not in (401, 403):
                    raise
                use_cg = False

        if not use_cg:
            token_resp = self.get_geckoterminal_json(
                f"/networks/solana/tokens/{mint_address}",
                ttl_sec=60,
            )
            token_attrs = (token_resp.get("data") or {}).get("attributes") or {}
            try:
                info_resp = self.get_geckoterminal_json(
                    f"/networks/solana/tokens/{mint_address}/info",
                    ttl_sec=120,
                )
                info_attrs = (info_resp.get("data") or {}).get("attributes") or {}
            except CoinGeckoError:
                info_attrs = {}
            try:
                pools_resp = self.get_geckoterminal_json(
                    f"/networks/solana/tokens/{mint_address}/pools",
                    params={"page": 1},
                    ttl_sec=60,
                )
                pools_raw = pools_resp.get("data") or []
            except CoinGeckoError:
                pools_raw = []

        pools_list: list[dict[str, Any]] = []
        for item in pools_raw[:5]:
            p_attr = item.get("attributes") or {}
            pools_list.append(
                {
                    "name": p_attr.get("name") or "DEX Pool",
                    "address": p_attr.get("address") or "",
                    "reserve_in_usd": _to_float_or_none(p_attr.get("reserve_in_usd")) or 0.0,
                    "volume_24h_usd": _to_float_or_none(
                        (p_attr.get("volume_usd") or {}).get("h24")
                    )
                    or 0.0,
                    "pool_created_at": p_attr.get("pool_created_at"),
                    "price_change_24h_pct": _to_float_or_none(
                        (p_attr.get("price_change_percentage") or {}).get("h24")
                    ),
                }
            )

        return {
            "token": token_attrs,
            "info": info_attrs,
            "pools": pools_list,
        }

    def get_market_chart_7d(self, coin_id: str) -> list[list[float]]:
        """Fetch 7-day USD price series for sparkline rendering."""
        data = self.get_json(
            f"/coins/{coin_id}/market_chart",
            params={"vs_currency": "usd", "days": 7},
            ttl_sec=300,
        )
        return data.get("prices") or []

    def quote_token_for_fiat(
        self,
        fiat_currency: str,
        fiat_amount: float,
        mint_address: str,
    ) -> dict[str, Any]:
        """Compute live token quote for a fiat invoice using CoinGecko prices."""
        fiat_l = fiat_currency.lower()
        if fiat_l not in SUPPORTED_FIATS:
            raise ValueError(f"Unsupported currency: {fiat_currency}")
        if fiat_amount <= 0:
            raise ValueError("Amount must be greater than zero")

        fiat_per_usd = self.get_fiat_per_usd(fiat_l)
        usd_amount = fiat_amount / fiat_per_usd

        curated = CURATED_BY_MINT.get(mint_address)
        token_price_usd: float | None = None
        change_24h_pct: float | None = None
        symbol = curated["symbol"] if curated else "TOKEN"
        name = curated["name"] if curated else "Solana Token"
        decimals = curated["decimals"] if curated else 6
        sparkline: list[float] = []

        if curated:
            try:
                all_ids = [t["coingecko_id"] for t in CURATED_SOLANA_TOKENS]
                prices = self.get_simple_prices(all_ids, ["usd"])
                entry = prices.get(curated["coingecko_id"], {})
                token_price_usd = _to_float_or_none(entry.get("usd"))
                change_24h_pct = _to_float_or_none(entry.get("usd_24h_change"))
            except CoinGeckoError:
                token_price_usd = None
            try:
                series = self.get_market_chart_7d(curated["coingecko_id"])
                step = max(1, len(series) // 28)
                sparkline = [float(f"{pt[1]:.6g}") for pt in series[::step]][-28:]
            except CoinGeckoError:
                sparkline = []

        if token_price_usd is None:
            onchain = self.get_onchain_token_price(mint_address)
            token_price_usd = onchain["price_usd"]
            if change_24h_pct is None:
                change_24h_pct = onchain["change_24h_pct"]
            cg_id = onchain.get("coingecko_coin_id")
            if cg_id and not sparkline:
                try:
                    series = self.get_market_chart_7d(cg_id)
                    step = max(1, len(series) // 28)
                    sparkline = [float(f"{pt[1]:.6g}") for pt in series[::step]][-28:]
                except CoinGeckoError:
                    sparkline = []

        if not token_price_usd or token_price_usd <= 0:
            raise CoinGeckoError(f"Could not resolve live USD price for mint {mint_address}")

        token_amount = usd_amount / token_price_usd
        is_stable = symbol in {"USDC", "USDT"}
        fx_risk = compute_fx_volatility_cushion(sparkline, is_stable=is_stable)
        fx_risk["protected_token_amount"] = round(
            token_amount * (1.0 + fx_risk["var99_2m_cushion_bps"] / 10000.0),
            6,
        )
        return {
            "fiat_currency": fiat_l.upper(),
            "fiat_symbol": SUPPORTED_FIATS[fiat_l]["symbol"],
            "fiat_amount": round(fiat_amount, 2),
            "usd_amount": round(usd_amount, 4),
            "fiat_per_usd": round(fiat_per_usd, 6),
            "mint": mint_address,
            "symbol": symbol,
            "name": name,
            "decimals": decimals,
            "token_price_usd": token_price_usd,
            "token_amount": token_amount,
            "change_24h_pct": change_24h_pct,
            "sparkline_7d_usd": sparkline,
            "fx_risk_model": fx_risk,
        }

    def price_wallet_holdings(
        self,
        holdings: list[dict[str, Any]],
        fiat_currency: str,
        invoice_fiat_amount: float,
    ) -> dict[str, Any]:
        """Batch-price Solana wallet balances in local fiat & USD via CoinGecko/GeckoTerminal."""
        fiat_l = fiat_currency.lower()
        if fiat_l not in SUPPORTED_FIATS:
            raise ValueError(f"Unsupported currency: {fiat_currency}")
        fiat_per_usd = self.get_fiat_per_usd(fiat_l)
        fiat_sym = SUPPORTED_FIATS[fiat_l]["symbol"]

        # 1. Price curated tokens via /simple/price
        curated_present = [
            CURATED_BY_MINT[h["mint"]]
            for h in holdings
            if h["mint"] in CURATED_BY_MINT
        ]
        simple_map: dict[str, dict[str, Any]] = {}
        if curated_present:
            ids = sorted({c["coingecko_id"] for c in curated_present})
            try:
                simple_map = self.get_simple_prices(ids, ["usd", fiat_l])
            except CoinGeckoError:
                simple_map = {}

        # 2. Batch-price any non-curated (or rate-limited) SPL/Token-2022 mints via GeckoTerminal multi endpoint
        extra_mints = [
            h["mint"]
            for h in holdings
            if h["ui_amount"] > 0
            and (
                h["mint"] not in CURATED_BY_MINT
                or CURATED_BY_MINT[h["mint"]]["coingecko_id"] not in simple_map
            )
        ][:30]
        extra_meta: dict[str, dict[str, Any]] = {}
        if extra_mints:
            joined = ",".join(extra_mints)
            if self.settings.coingecko_api_key:
                try:
                    resp = self.get_json(
                        f"/onchain/simple/networks/solana/token_price/{joined}",
                        params={"include_24hr_price_change": "true"},
                        ttl_sec=30,
                    )
                    attrs = (resp.get("data") or {}).get("attributes") or {}
                    prices = attrs.get("token_prices") or {}
                    for m in extra_mints:
                        p = _to_float_or_none(prices.get(m))
                        if p is not None:
                            extra_meta[m] = {"price_usd": p}
                except CoinGeckoError:
                    pass
            if not extra_meta:
                try:
                    gt_multi = self.get_geckoterminal_json(
                        f"/networks/solana/tokens/multi/{joined}",
                        ttl_sec=30,
                    )
                    for item in gt_multi.get("data") or []:
                        attr = item.get("attributes") or {}
                        addr = str(attr.get("address") or "")
                        if addr:
                            extra_meta[addr] = {
                                "price_usd": _to_float_or_none(attr.get("price_usd")),
                                "symbol": attr.get("symbol"),
                                "name": attr.get("name"),
                            }
                except CoinGeckoError:
                    pass

        priced_items: list[dict[str, Any]] = []
        total_usd = 0.0
        total_fiat = 0.0
        for h in holdings:
            mint = h["mint"]
            ui_amt = float(h["ui_amount"])
            curated = CURATED_BY_MINT.get(mint)
            symbol = curated["symbol"] if curated else (extra_meta.get(mint, {}).get("symbol") or f"{mint[:4]}..{mint[-4:]}")
            name = curated["name"] if curated else (extra_meta.get(mint, {}).get("name") or "Solana Token")
            price_usd: float | None = None
            change_24h: float | None = None

            if curated:
                entry = simple_map.get(curated["coingecko_id"], {})
                price_usd = _to_float_or_none(entry.get("usd"))
                change_24h = _to_float_or_none(entry.get("usd_24h_change"))
            if price_usd is None and mint in extra_meta:
                price_usd = extra_meta[mint].get("price_usd")

            usd_val = round(ui_amt * price_usd, 4) if price_usd else 0.0
            fiat_val = round(usd_val * fiat_per_usd, 2) if price_usd else 0.0
            total_usd += usd_val
            total_fiat += fiat_val
            can_cover = fiat_val >= invoice_fiat_amount and invoice_fiat_amount > 0

            is_stable = symbol in {"USDC", "USDT"}
            if is_stable:
                est_friction_bps = 0.0
            elif symbol == "SOL":
                est_friction_bps = 8.0
            elif curated:
                est_friction_bps = round(18.0 + min(40.0, abs(change_24h or 0.0) * 1.2), 1)
            else:
                est_friction_bps = 65.0

            priced_items.append(
                {
                    "mint": mint,
                    "symbol": symbol,
                    "name": name,
                    "program": h.get("program", "spl-token"),
                    "ui_amount": round(ui_amt, 6),
                    "decimals": h.get("decimals", 6),
                    "price_usd": price_usd,
                    "usd_value": usd_val,
                    "fiat_value": fiat_val,
                    "change_24h_pct": change_24h,
                    "can_cover": can_cover,
                    "is_stable": is_stable,
                    "est_friction_bps": est_friction_bps,
                }
            )

        priced_items.sort(key=lambda x: x["usd_value"], reverse=True)

        # Recommend minimum-friction token covering 100% of bill
        covering = [p for p in priced_items if p["can_cover"]]
        recommended = None
        if covering:
            covering_sorted = sorted(
                covering,
                key=lambda x: (x["est_friction_bps"], -x["usd_value"]),
            )
            recommended = covering_sorted[0]

        # Multi-token coverage plan: LP fractional knapsack relaxation minimizing total execution friction
        multi_token_plan: dict[str, Any] | None = None
        if not recommended and invoice_fiat_amount > 0:
            remaining = invoice_fiat_amount
            legs: list[dict[str, Any]] = []
            ordered = sorted(
                [p for p in priced_items if p["fiat_value"] > 0 and p["price_usd"]],
                key=lambda x: (x["est_friction_bps"], -x["fiat_value"]),
            )
            weighted_fric_num = 0.0
            for item in ordered:
                if remaining <= 0.005:
                    break
                take_fiat = min(item["fiat_value"], remaining)
                ratio = take_fiat / item["fiat_value"] if item["fiat_value"] > 0 else 0.0
                use_amt = round(item["ui_amount"] * ratio, 6)
                weighted_fric_num += take_fiat * item["est_friction_bps"]
                legs.append(
                    {
                        "mint": item["mint"],
                        "symbol": item["symbol"],
                        "use_ui_amount": use_amt,
                        "fiat_value": round(take_fiat, 2),
                        "pct_of_bill": round((take_fiat / invoice_fiat_amount) * 100.0, 1),
                        "est_friction_bps": item["est_friction_bps"],
                    }
                )
                remaining -= take_fiat
            covered = round(invoice_fiat_amount - max(0.0, remaining), 2)
            weighted_friction_bps = round(weighted_fric_num / covered, 1) if covered > 0 else 0.0
            multi_token_plan = {
                "possible": remaining <= 0.01,
                "covered_fiat": covered,
                "target_fiat": round(invoice_fiat_amount, 2),
                "shortfall_fiat": round(max(0.0, remaining), 2),
                "weighted_friction_bps": weighted_friction_bps,
                "legs": legs,
            }

        return {
            "fiat_currency": fiat_l.upper(),
            "fiat_symbol": fiat_sym,
            "invoice_fiat_amount": round(invoice_fiat_amount, 2),
            "total_usd_value": round(total_usd, 2),
            "total_fiat_value": round(total_fiat, 2),
            "holdings": priced_items,
            "recommended": recommended,
            "multi_token_plan": multi_token_plan,
        }


def compute_fx_volatility_cushion(
    sparkline_7d_usd: list[float],
    is_stable: bool = False,
    confidence_z: float = 2.326,
    window_minutes: float = 2.0,
) -> dict[str, Any]:
    """99% one-sided VaR checkout FX cushion scaled from 7-day CoinGecko volatility."""
    if is_stable or len(sparkline_7d_usd) < 3:
        return {"daily_vol_pct": 0.0, "var99_2m_cushion_bps": 0.0}

    log_rets: list[float] = []
    for i in range(1, len(sparkline_7d_usd)):
        p0 = float(sparkline_7d_usd[i - 1])
        p1 = float(sparkline_7d_usd[i])
        if p0 > 0 and p1 > 0:
            log_rets.append(math.log(p1 / p0))

    if len(log_rets) < 2:
        return {"daily_vol_pct": 0.0, "var99_2m_cushion_bps": 0.0}

    mean_r = sum(log_rets) / len(log_rets)
    var_r = sum((r - mean_r) ** 2 for r in log_rets) / (len(log_rets) - 1)
    sigma_step = math.sqrt(max(0.0, var_r))
    dt_days = 7.0 / max(1, len(sparkline_7d_usd) - 1)
    sigma_day = sigma_step / math.sqrt(dt_days)
    sigma_2m = sigma_day * math.sqrt(window_minutes / 1440.0)
    cushion_bps = round(min(250.0, max(1.0, confidence_z * sigma_2m * 10000.0)), 1)
    return {
        "daily_vol_pct": round(sigma_day * 100.0, 2),
        "var99_2m_cushion_bps": cushion_bps,
    }


def _to_float_or_none(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
