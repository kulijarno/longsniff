#!/usr/bin/env python3
"""Longsniff - a Solana token safety agent.

Paste a Solana mint address (or a token symbol) and Longsniff finds the token's
most active on-chain pool, cross-checks its authorities straight on the Solana
RPC, reads the token's social footprint, and returns a sniff report:
liquidity, volume, trade balance, pool age, holder concentration, watchlist and
sentiment, trending status, and a risk verdict scored from 0 to 100.

On top of on-chain checks it runs a social-engineering pass: manufactured hype
patterns, fake or dummy social links, pump-without-a-crowd mismatches.

Data by Coingecko API (pro-api.coingecko.com). On-chain checks via Solana RPC.
"""
import base64, json, os, re, sys, urllib.request, urllib.parse
from datetime import datetime, timezone

CG = "https://pro-api.coingecko.com/api/v3"
RPC = "https://api.mainnet-beta.solana.com"
KEY = os.environ.get("COINGECKO_API_KEY", "")
HDR = {"x-cg-pro-api-key": KEY, "User-Agent": "longsniff/0.3"}

def _get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())

def cg_get(path, **params):
    qs = urllib.parse.urlencode(params)
    return _get(f"{CG}{path}" + (f"?{qs}" if qs else ""), HDR)

def post_rpc(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(RPC, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())

def looks_like_mint(s):
    return bool(re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", s or ""))

def truthy(x):
    return x is True or (isinstance(x, str) and x.strip().lower() in ("true", "yes", "1"))

def token_info(mint):
    try:
        return cg_get(f"/onchain/networks/solana/tokens/{mint}/info")["data"]["attributes"]
    except Exception:
        return {}

def search_pools(query):
    try:
        return cg_get("/onchain/search/pools", query=query, network="solana").get("data") or []
    except Exception:
        return []

def pool_detail(addr):
    d = cg_get(f"/onchain/networks/solana/pools/{addr}", include="base_token")
    attrs = d["data"]["attributes"]
    info = {}
    for inc in d.get("included") or []:
        if inc.get("type") == "token" and inc.get("attributes", {}).get("address"):
            info = inc["attributes"]
    return attrs, info

def rpc_authorities(mint):
    out = {"mint_authority": None, "freeze_authority": None, "decimals": None, "supply": None}
    try:
        res = post_rpc("getAccountInfo", [mint, {"encoding": "base64"}])
        data = res.get("result", {}).get("value", {}).get("data", [None])[0]
        if not data: return out
        b = base64.b64decode(data)
        if len(b) >= 82:
            mopt = int.from_bytes(b[0:4], "little")
            fopt = int.from_bytes(b[46:50], "little")
            out["supply"] = int.from_bytes(b[36:44], "little")
            out["decimals"] = b[44]
            out["mint_authority"] = b[4:36].hex() if mopt == 1 else None
            out["freeze_authority"] = b[50:82].hex() if fopt == 1 else None
    except Exception:
        pass
    return out

SCANNER_DOMAINS = ("gmgn.ai", "dexscreener.com", "birdeye.so", "geckoterminal.com",
                   "photon-sol", "rugcheck.xyz", "dexscreens.com", "solanaprocessing")

def coin_community(coin_id):
    """Watchlist users + community sentiment for a token that has a Coingecko coin id."""
    out = {}
    if not coin_id:
        return out
    try:
        d = cg_get(f"/coins/{coin_id}", localization="false", tickers="false",
                   community_data="true", developer_data="false")
        out["watchlist"] = d.get("watchlist_portfolio_users")
        up = d.get("sentiment_votes_up_percentage"); down = d.get("sentiment_votes_down_percentage")
        out["sentiment_up"] = up
        out["sentiment_down"] = down
        comm = d.get("community_data") or {}
        for k in ("twitter_followers", "reddit_subscribers", "telegram_channel_user_count"):
            if comm.get(k) is not None:
                out[k] = comm[k]
    except Exception:
        pass
    return out

def trending_sets():
    """Symbols trending on Coingecko globally + the trending Solana pool addresses."""
    glob, sol_pools = set(), set()
    try:
        d = _get("https://api.coingecko.com/api/v3/search/trending")
        for c in d.get("coins") or []:
            sym = ((c.get("item") or {}).get("symbol") or "").upper()
            if sym: glob.add(sym)
    except Exception:
        pass
    try:
        d = cg_get("/onchain/networks/solana/trending_pools", page="1")
        for r in d.get("data") or []:
            addr = (r.get("attributes") or {}).get("address")
            if addr: sol_pools.add(addr)
    except Exception:
        pass
    return glob, sol_pools

def age_days(created_at):
    try:
        dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - dt).total_seconds() / 86400
    except Exception:
        return None

def fnum(x):
    try: return float(x)
    except Exception: return None

def fmt_usd(x):
    x = fnum(x)
    if x is None: return "?"
    for v, s in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if abs(x) >= v: return f"${x / v:,.1f}{s}"
    return f"${x:,.0f}"

def fmt_age(d):
    if d is None: return "?"
    if d < 1: return f"{d * 24:.0f}h"
    if d < 30: return f"{d:.0f}d"
    if d < 365: return f"{d / 30:.0f}mo"
    return f"{d / 365:.1f}y"

def analyze(mint, sym=None):
    info = token_info(mint)
    name = info.get("name") or sym or mint[:8]
    sym = info.get("symbol") or sym or ""
    pools = search_pools(sym or name or mint)
    if not pools: pools = search_pools(name or mint)

    def v24(p):
        v = fnum((p["attributes"].get("volume_usd") or {}).get("h24")) or 0
        r = fnum(p["attributes"].get("reserve_in_usd")) or 0
        return v if v > 0 else r * 0.01
    pools = sorted(pools, key=v24, reverse=True)
    if not pools: return None, "no pool found on Solana"
    pool = pools[0]
    pa, _ = pool_detail(pool["attributes"]["address"])

    ch = {k: fnum(v) for k, v in (pa.get("price_change_percentage") or {}).items()}
    tx = (pa.get("transactions") or {}).get("h1", {})
    vol24 = fnum((pa.get("volume_usd") or {}).get("h24")) or 0
    liq = fnum(pa.get("reserve_in_usd")) or 0
    age = age_days(pa.get("pool_created_at") or "")
    onchain = rpc_authorities(info.get("address", mint))
    glob_trend, sol_trend = trending_sets()
    social = coin_community(info.get("coingecko_coin_id"))
    twitter = (info.get("twitter_handle") or "").strip()
    websites = info.get("websites") or []
    site_is_scanner = bool(websites) and all(any(sd in w.lower() for sd in SCANNER_DOMAINS) for w in websites)
    twitter_is_fake = bool(twitter) and ("/status/" in twitter or twitter.startswith("http"))
    discord = info.get("discord_url"); telegram = info.get("telegram_handle")
    real_socials = bool((twitter and not twitter_is_fake) or (websites and not site_is_scanner))
    watch = social.get("watchlist")
    cg_mint_auth = info.get("mint_authority")
    cg_freeze_auth = info.get("freeze_authority")
    mint_auth_on = truthy(onchain["mint_authority"]) or truthy(cg_mint_auth)
    freeze_auth_on = truthy(onchain["freeze_authority"]) or truthy(cg_freeze_auth)

    flags, score = [], 100.0
    def flag(pts, sev, text):
        nonlocal score
        flags.append({"points": pts, "severity": sev, "text": text})
        score -= pts

    if mint_auth_on:
        flag(50, "critical", "Mint authority is LIVE: the owner can print unlimited supply on-chain")
    if freeze_auth_on:
        flag(35, "critical", "Freeze authority is LIVE: the owner can freeze every holder's tokens")
    if truthy(info.get("is_honeypot")):
        flag(100, "critical", "Flagged as a honeypot")
    if liq < 10_000:
        flag(25, "high", f"Thin liquidity ({fmt_usd(liq)}): slippage and exit risk")
    elif liq < 50_000:
        flag(10, "med", f"Low liquidity ({fmt_usd(liq)})")
    if age is not None and age < 1:
        flag(20, "high", f"Pool is {fmt_age(age)} old: brand-new listing")
    elif age is not None and age < 7:
        flag(8, "med", f"Pool is only {fmt_age(age)} old")
    try:
        ratio = float(tx.get("sells") or 0) / max(float(tx.get("buys") or 1), 1)
    except Exception:
        ratio = 0
    if ratio > 2:
        flag(8, "high", f"Heavy selling: {tx.get('sells')} sells vs {tx.get('buys')} buys last hour")
    if (ch.get("h6") or 0) > 100:
        flag(10, "high", f"+{ch['h6']:.0f}% in 6h: vertical pump")
    if (ch.get("h24") or 0) < -50:
        flag(10, "med", f"{ch['h24']:.0f}% in 24h: heavy dump")
    holders = info.get("holders") or {}
    dist = holders.get("distribution_percentage") or {}
    top10 = fnum(dist.get("top_10"))
    if top10 is not None and top10 > 60:
        flag(15, "high", f"Top 10 wallets hold {top10:.0f}% of supply")
    elif top10 is not None and top10 > 40:
        flag(8, "med", f"Top 10 wallets hold {top10:.0f}% of supply")
    gt = fnum(info.get("gt_score"))
    if gt is not None and gt < 40:
        flag(10, "med", f"Weak trust score ({gt:.0f}/100)")
    if twitter_is_fake:
        flag(15, "high", "X link is a single post, not a project account: the socials look manufactured")
    if site_is_scanner:
        flag(10, "med", "The listed 'website' is a scanner link, not a project site")
    if not real_socials and not (discord or telegram):
        flag(10, "med", "No project X account, website, discord or telegram linked")
    if sol_trend and (pa.get("address") in sol_trend) and age is not None and age < 7 \
            and top10 is not None and top10 > 50:
        flag(15, "high", "Trending on Solana with a week-old pool and concentrated top-10: coordinated pump pattern")
    if watch is not None and ((ch.get("h6") or 0) > 50 or (ch.get("h24") or 0) > 150) and watch < 5000:
        flag(10, "med", f"Big pump but almost nobody is watching this coin ({watch:,} on watchlist): hype is thin")

    score = max(0.0, score)
    if any(f["severity"] == "critical" for f in flags): verdict = "AVOID"
    elif score >= 75: verdict = "GREEN-ish"
    elif score >= 50: verdict = "CAUTION"
    else: verdict = "HIGH RISK"

    return {
        "name": name, "symbol": sym, "mint": info.get("address", mint),
        "price": pa.get("base_token_price_usd"), "pool": pa.get("name"),
        "pool_age_days": age, "liquidity_usd": liq, "vol24_usd": vol24,
        "fdv_usd": pa.get("fdv_usd"), "mcap_usd": pa.get("market_cap_usd"),
        "price_change": ch, "h1_buys": tx.get("buys"), "h1_sells": tx.get("sells"),
        "gt_score": gt, "gt_verified": info.get("gt_verified"),
        "holders": holders.get("count"), "top10_pct": top10,
        "dev_holding_pct": fnum(info.get("developer_holding_percentage")),
        "websites": info.get("websites"), "twitter": info.get("twitter_handle"),
        "onchain": onchain, "flags": flags, "score": score, "verdict": verdict,
        "social": {
            "twitter": None if twitter_is_fake else twitter,
            "twitter_flag": twitter_is_fake, "website": None if site_is_scanner else (websites[0] if websites else None),
            "discord": discord, "telegram": telegram,
            "watchlist": watch, "sentiment_up": social.get("sentiment_up"),
            "trending_global": sym.upper() in glob_trend if sym else False,
            "trending_solana": bool(pa.get("address") and pa.get("address") in sol_trend),
        },
    }, None

def report(d):
    color = {"AVOID": "\033[91m", "HIGH RISK": "\033[91m", "CAUTION": "\033[93m", "GREEN-ish": "\033[92m"}.get(d["verdict"], "")
    L = [f"\n=== LONGSNIFF: {d['name']} ({d['symbol']}) ==="]
    L.append(f"mint: {d['mint']}")
    L.append(f"price: ${fnum(d['price']):.6g}   pool: {d['pool']}")
    L.append(f"liquidity: {fmt_usd(d['liquidity_usd'])}   24h vol: {fmt_usd(d['vol24_usd'])}   pool age: {fmt_age(d['pool_age_days'])}")
    L.append(f"fdv: {fmt_usd(d['fdv_usd'])}   mcap: {fmt_usd(d['mcap_usd'])}")
    bits = [f"{lbl}:{d['price_change'][k]:+.1f}%" for lbl, k in (("1h","h1"),("6h","h6"),("24h","h24")) if d["price_change"].get(k) is not None]
    if bits: L.append("price change: " + "  ".join(bits))
    L.append(f"1h trades: {d['h1_buys']} buys / {d['h1_sells']} sells")
    if d.get("holders") is not None: L.append(f"holders: {d['holders']:,}" + (f"   top 10 hold {d['top10_pct']:.0f}%" if d.get("top10_pct") is not None else ""))
    oc = d["onchain"]
    L.append(f"on-chain (solana rpc): mint authority {'ACTIVE' if oc['mint_authority'] else 'revoked'}, freeze authority {'ACTIVE' if oc['freeze_authority'] else 'revoked'}")
    if oc.get("supply") is not None:
        L.append(f"supply: {oc['supply'] / 10 ** oc['decimals']:,.0f} ({oc['decimals']} decimals)")
    if d.get("gt_score") is not None:
        L.append(f"coingecko trust score: {d['gt_score']:.0f}/100" + (" (verified)" if d.get("gt_verified") else ""))
    if d.get("dev_holding_pct") is not None:
        L.append(f"developer holding: {d['dev_holding_pct'] * 100:.1f}%")
    so = d.get("social") or {}
    parts = []
    if so.get("twitter"): parts.append("X @" + so["twitter"])
    elif so.get("twitter_flag"): parts.append("X link is fake")
    if so.get("website"): parts.append("site " + so["website"])
    if so.get("watchlist") is not None: parts.append(f"watchlist {so['watchlist']:,}")
    if so.get("sentiment_up") is not None: parts.append(f"sentiment {so['sentiment_up']:.0f}% up")
    tr = []
    if so.get("trending_solana"): tr.append("trending on Solana")
    if so.get("trending_global"): tr.append("trending globally")
    if tr: parts.append(", ".join(tr))
    if parts:
        L.append("social: " + " | ".join(parts))
    L.append("")
    if not d["flags"]:
        L.append("no red flags found. still do your own research.")
    for f in sorted(d["flags"], key=lambda x: -x["points"]):
        mark = {"critical": "!!", "high": " !", "med": " ~"}[f["severity"]]
        L.append(f" {mark} {f['text']}  (-{f['points']})")
    L.append("")
    L.append(f"VERDICT: {color}{d['verdict']} ({d['score']:.0f}/100)\033[0m")
    L.append("Data by Coingecko API | on-chain checks via Solana RPC | not financial advice")
    return "\n".join(L)

def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        print("usage: python longsniff.py <mint_address_or_symbol>  (add --json for machine output)")
        sys.exit(0)
    q = sys.argv[1]
    mint = q
    if not looks_like_mint(q):
        pools = search_pools(q)
        if not pools:
            print(f"no pools found for '{q}' on Solana"); sys.exit(1)
        cand = None
        for p in pools:
            base = ((p.get("relationships") or {}).get("base_token") or {}).get("data", {}).get("id", "")
            if base.startswith("solana_"):
                cand = base[len("solana_"):]; break
        mint = cand or q
    d, err = analyze(mint)
    if err:
        print(f"could not analyze: {err}"); sys.exit(1)
    print(json.dumps(d, indent=1, default=str) if "--json" in sys.argv else report(d))

if __name__ == "__main__":
    main()
