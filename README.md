# Longsniff

**A Solana token safety agent.** Paste any Solana mint address (or token symbol) and Longsniff answers the question every degen asks two seconds too late: *what am I about to buy?*

It finds the token's most active on-chain pool, reads the SPL mint account straight from Solana RPC, and returns a sniff report: liquidity, volume, trade balance, pool age, holder concentration, honeypot status, and a risk verdict scored from 0 to 100.

```
=== LONGSNIFF: MOONCAT (MOONCAT) ===
mint: QrrPFUEtVZ3AWRFxZNgkbMmvQoyjEjcwGzq5gHvZmXF
price: $6.55e-05   pool: MOONCAT / SOL
liquidity: $106.0k   24h vol: $6.5M   pool age: 17h
...
  ! Pool is 17h old: brand-new listing  (-20)
  ! Top 10 wallets hold 100% of supply  (-15)

VERDICT: CAUTION (65/100)
```

## Setup

```bash
pip install -r requirements.txt
cp env.example .env        # then put your Coingecko API key in .env
python longsniff.py BONK
python longsniff.py DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263
python longsniff.py BONK --json   # machine-readable output
```

Works with any Coingecko API key (the hackathon's Analyst key covers everything used here).

## Web UI

A single-file front-end ships with the repo (`index.html`): dark UI, score gauge, flags, on-chain authority chips. No JavaScript build step, no dependencies.

```bash
python app.py             # stdlib-only server, nothing to pip install
# open http://localhost:8000
```

- Served by `app.py`, the page does live lookups through the `/api/sniff` proxy and your Coingecko key never leaves the server.
- Hosted statically (GitHub Pages), it runs in **demo mode** with three baked-in sample reports: a healthy large-cap (Bonk, GREEN-ish), a brand-new pool flagged for age and wallet concentration (MOONCAT, CAUTION), and a token with live mint AND freeze authority (ANT, AVOID at score 0).

## How Coingecko API is used

Longsniff is a data agent: every number in the report comes from the Coingecko API, and the agent's job is turning it into a decision.

| Report field | Endpoint |
| --- | --- |
| Resolve a symbol to a token + its pools | `/onchain/search/pools` |
| Deepest pool: liquidity, volume, FDV, market cap, price changes, 1h buys/sells, pool age | `/onchain/networks/solana/pools/{address}` |
| Token identity, trust score, holder count and top-10 concentration, developer holding, honeypot flag, socials | `/onchain/networks/solana/tokens/{mint}/info` |
| Social footprint: watchlist users, community sentiment votes, whether it is trending on Solana and globally | `/coins/{id}`, `/search/trending`, `/onchain/networks/solana/trending_pools` |

The scoring engine weighs each of these into red flags (thin liquidity, brand-new pool, sell pressure, vertical pumps, wallet concentration) and a 0-100 verdict.

### The social-engineering pass

On-chain data tells you the token is toxic. Social data tells you how you got tricked. Longsniff cross-checks the social footprint and flags manufactured hype:

- **Fake socials**: the X "account" is a single status link, the "website" is really a scanner page (gmgn, dexscreener and friends). Real projects own their links.
- **Hype without a crowd**: a vertical pump while almost nobody has the coin on a watchlist.
- **Coordinated pump pattern**: trending on Solana + week-old pool + concentrated top-10 holders.

Real-world catch on first day: a token at CAUTION on pure on-chain data scored HIGH RISK (30/100) once the social pass found its X link was one post and its "website" was a gmgn scanner page.

## How Solana is used

Longsniff reads the SPL mint account directly on-chain via Solana JSON-RPC (`getAccountInfo` on mainnet-beta) and decodes the binary layout itself, so the mint and freeze authority verdict is *proof*, not a cached field. If an owner can still mint supply or freeze holders' tokens, the report shows it as a critical red flag even when everything else looks fine.

## Notes

- Keep your API key in `.env`; `env.example` shows the shape. Longsniff reads it from the environment.
- Data by Coingecko API, shown wherever data appears. On-chain authority checks via Solana RPC.
- Not financial advice. It is the opposite of a financial advisor, which is why it is useful.
