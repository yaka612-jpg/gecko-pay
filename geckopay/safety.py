"""Plain-English Solana token safety & liquidity assessment from CoinGecko onchain data."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def assess_token_safety(
    details: dict[str, Any],
    payment_usd: float,
    change_24h_pct: float | None = None,
    is_curated_bluechip: bool = False,
    onchain_mint: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Turn CoinGecko/GeckoTerminal onchain metrics into a jargon-free consumer verdict.

    Returns:
      - verdict: "clear" | "caution" | "high_risk"
      - headline: short human-readable summary
      - summary_points: list of plain-English bullets (no jargon)
      - metrics: numeric snapshot for transparent inspection
    """
    token = details.get("token") or {}
    info = details.get("info") or {}
    pools = details.get("pools") or []

    symbol = token.get("symbol") or "This token"
    name = token.get("name") or symbol

    top_pool = max(pools, key=lambda p: p.get("reserve_in_usd") or 0.0) if pools else None
    top_pool_liquidity = float((top_pool or {}).get("reserve_in_usd") or 0.0)
    total_liquidity = sum(float(p.get("reserve_in_usd") or 0.0) for p in pools)
    if total_liquidity <= 0 and token.get("total_reserve_in_usd"):
        try:
            total_liquidity = float(token["total_reserve_in_usd"])
        except (TypeError, ValueError):
            total_liquidity = 0.0

    gt_score = _to_float(info.get("gt_score"))
    holders_info = info.get("holders") or {}
    top_10_pct = _to_float(
        (holders_info.get("distribution_percentage") or {}).get("top_10")
    )
    mint_authority = _parse_bool_flag(info.get("mint_authority"))
    freeze_authority = _parse_bool_flag(info.get("freeze_authority"))

    # Override/enrich with live Solana RPC getAccountInfo state when available
    rpc_verified = bool((onchain_mint or {}).get("onchain_rpc_verified"))
    token_program = (onchain_mint or {}).get("token_program")
    extensions = (onchain_mint or {}).get("extensions") or []
    if rpc_verified and onchain_mint is not None:
        if "mint_authority" in onchain_mint:
            mint_authority = onchain_mint.get("mint_authority") is not None
        if "freeze_authority" in onchain_mint:
            freeze_authority = onchain_mint.get("freeze_authority") is not None

    pool_age_days = _age_days((top_pool or {}).get("pool_created_at"))

    points: list[str] = []
    risk_score = 0  # 0 = clean, 1-2 = caution, >=3 = high_risk

    # 1. Liquidity vs payment size
    if is_curated_bluechip and total_liquidity <= 0:
        points.append(f"{name} ({symbol}) is a widely traded Solana ecosystem asset.")
    elif total_liquidity >= max(100_000.0, payment_usd * 200):
        points.append(
            f"Deep trading liquidity (${total_liquidity:,.0f} across top Solana pools) — easy to convert without noticeable slippage."
        )
    elif total_liquidity >= max(15_000.0, payment_usd * 25):
        risk_score += 1
        points.append(
            f"Moderate pool liquidity (${total_liquidity:,.0f}). Fine for small payments, though larger swaps could move the price."
        )
    else:
        risk_score += 2
        points.append(
            f"Thin liquidity (${total_liquidity:,.0f} in visible Solana pools). Converting a payment could suffer high slippage."
        )

    # 2. Pool age check
    if pool_age_days is not None:
        if pool_age_days < 3:
            risk_score += 2
            points.append(
                f"Very new trading pool ({pool_age_days} days old) — brand-new tokens carry much higher sudden-drop risk."
            )
        elif pool_age_days < 30:
            risk_score += 1
            points.append(f"Relatively young trading pool ({pool_age_days} days old).")
        else:
            points.append(f"Established trading pool ({pool_age_days} days old).")

    # 3. Mint & freeze authority (skip false alarm on native SOL/USDC/USDT if info omits nuances)
    if mint_authority is True and not is_curated_bluechip:
        risk_score += 2
        points.append(
            "Creator still holds mint authority — new supply could potentially be created."
        )
    elif mint_authority is False:
        points.append("Supply is fixed (mint authority is disabled).")

    if freeze_authority is True and not is_curated_bluechip:
        risk_score += 1
        points.append("Token has freeze authority enabled (issuer can freeze balances).")

    # 3b. Direct Solana RPC Token-2022 extension checks
    if rpc_verified:
        if "transferFeeConfig" in extensions:
            risk_score += 2
            points.append(
                "On-chain Token-2022 transfer fee detected — sending this token may incur an automatic tax."
            )
        if "permanentDelegate" in extensions:
            risk_score += 2
            points.append(
                "On-chain Token-2022 permanent delegate detected — issuer has special transfer privileges."
            )
        if "nonTransferable" in extensions:
            risk_score += 3
            points.append("On-chain Token-2022 check: this token is soulbound / non-transferable.")
        if token_program == "spl-token-2022" and not any(
            x in extensions for x in ("transferFeeConfig", "permanentDelegate", "nonTransferable")
        ):
            points.append("On-chain Solana RPC verified: Token-2022 mint with no transfer-fee extension.")
        elif token_program == "spl-token" and mint_authority is False and freeze_authority is False:
            points.append("On-chain Solana RPC verified: standard SPL mint with revoked authorities.")

    # 4. Top-10 holder concentration
    if top_10_pct is not None and not is_curated_bluechip:
        if top_10_pct >= 65.0:
            risk_score += 2
            points.append(
                f"Top 10 wallets hold {top_10_pct:.1f}% of supply — concentrated ownership can cause sharp swings."
            )
        elif top_10_pct >= 40.0:
            risk_score += 1
            points.append(f"Top 10 wallets hold {top_10_pct:.1f}% of supply.")
        else:
            points.append(f"Healthy distribution (top 10 wallets hold {top_10_pct:.1f}%).")

    # 5. 24h price swing check
    if change_24h_pct is not None:
        abs_chg = abs(change_24h_pct)
        if abs_chg >= 25.0:
            risk_score += 1
            points.append(
                f"High 24h volatility ({change_24h_pct:+.1f}%) — quote value can shift quickly."
            )
        else:
            points.append(f"24h price movement: {change_24h_pct:+.2f}%.")

    established_deep = (
        total_liquidity >= 500_000.0
        and (pool_age_days or 0) >= 180
        and (gt_score is None or gt_score >= 65.0)
    )

    if risk_score == 0:
        verdict = "clear"
        headline = f"{symbol} looks healthy for payment"
    elif risk_score <= 2 or (established_deep and risk_score <= 3):
        verdict = "caution"
        headline = f"Proceed with care using {symbol}"
    else:
        verdict = "high_risk"
        headline = f"High risk detected for {symbol}"

    return {
        "verdict": verdict,
        "headline": headline,
        "summary_points": points,
        "metrics": {
            "symbol": symbol,
            "name": name,
            "total_liquidity_usd": round(total_liquidity, 2),
            "top_pool_liquidity_usd": round(top_pool_liquidity, 2),
            "pool_age_days": pool_age_days,
            "top_10_holders_pct": top_10_pct,
            "gt_score": gt_score,
            "mint_authority_enabled": mint_authority,
            "freeze_authority_enabled": freeze_authority,
            "change_24h_pct": change_24h_pct,
            "pools_checked": len(pools),
            "onchain_rpc_verified": rpc_verified,
            "token_program": token_program,
            "token_2022_extensions": extensions,
        },
    }


def _to_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _parse_bool_flag(val: Any) -> bool | None:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in {"yes", "true", "enabled", "1"}:
            return True
        if low in {"no", "false", "disabled", "0", "none", "null"}:
            return False
    return None


def _age_days(iso_ts: str | None) -> int | None:
    if not iso_ts:
        return None
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        delta = datetime.now(timezone.utc) - dt
        return max(0, delta.days)
    except ValueError:
        return None
