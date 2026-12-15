# VendorVault

I built VendorVault for the way a real cloud kitchen actually runs: orders coming in over WhatsApp, cash moving in and out through the day, and one question always at the back of my mind — *am I actually making money on this?*

Most restaurant software tells you how much you sold. VendorVault tells you how much you sold, what it cost, and how much cash should be in the drawer right now. It runs on a laptop, opens on a phone over WiFi during service, and deploys to the cloud with a private owner login.

## Try It

Live demo: **[vendorvault.up.railway.app](https://vendorvault.up.railway.app)**

Sign in with `owner` / `vendorvault` to look around.

The demo is a shared sandbox — everyone signs into the same account, so anything you add is visible to the next visitor. There's a **Clear Demo Data** button on the dashboard that wipes everything and restores the starter menu, so you can start fresh anytime. That reset button exists only because this is a public prototype; a real deployment would never expose a one-click wipe.

---

## What Makes It Different

### WhatsApp Order Parser
Customers text their orders in plain language, typos and all — *"bhai 2 veg noddles n 1 chiken 65 for Rahul"*. VendorVault's parser turns that message into a clean order with the customer, items, and quantities.

```
Input:  "plz send 3 chiken 65 n 2 veg noddles from Rahul"
Output: customer = Rahul, items = [Chicken 65 ×3, Veg Noodles ×2]
```

It handles typos, informal separators ("n", "and", "+"), word quantities ("two", "three"), and greeting noise ("hi", "please", "bhai").

**Current scope: parse-only.** The parser is exposed as an authenticated API (`POST /api/whatsapp/parse` with `{"text": "..."}`) and is covered by tests. It is **not** connected to WhatsApp yet: there is no screen for it in the dashboard, and the Meta webhook routes sit behind the owner login and don't verify Meta's `X-Hub-Signature-256`, so a live WhatsApp Business number can't deliver messages to it. Wiring that up (public webhook + signature check + order creation) is future work.

### Purchase-First Costing
Every vendor purchase — chicken, eggs, oil, packaging — is logged with real quantities and prices. So a menu item's profit is based on what you actually paid, not an estimate.

### Live Cash-in-Hand
One number shows exactly how much cash should be in the drawer at any moment:

```
Cash = Starting Balance + Order Revenue − Purchases − Payouts
```

Orders add to it, purchases and payouts subtract. The cycle runs Thursday to Sunday; orders, purchases and payouts dated Monday to Wednesday don't count toward it. The starting balance is editable from the Finance tab. Editing it sets the cycle's *starting* float, not the current total, so to match a physical count you set the start to `count − (revenue − purchases − payouts so far)`.

### Weekly Cash Cycle
A cloud kitchen's week isn't Monday–Sunday. Mine runs Thursday to Sunday. On Monday you count the drawer, pull the excess over your float, and bank it. VendorVault tracks the cycle day by day — running total, expected pullout, next week's starting float.

### Stock From Purchases
Each purchase category shows the quantity from its most recent purchase, updated automatically when you log one. It is a "last restock" view, not a running balance: a new purchase replaces the figure rather than adding to it, and orders don't deduct from it (menu items aren't linked to ingredients yet).

### Optional AI Insights
Add your own Anthropic API key to turn on a weekly business digest and smart reorder alerts (the dashboard), plus a WhatsApp-style confirmation writer (API only, `POST /api/ai/confirm`). Without a key, everything else works exactly the same.

AI calls are capped so a shared demo can't run up a bill: 10 per client per hour and 100 per day for the whole app by default (`AI_MAX_CALLS_PER_CLIENT_HOUR`, `AI_MAX_CALLS_PER_DAY`). Over the cap, the endpoint returns `429`.

---

## The Interface

VendorVault is a single, fast dashboard — dark theme, sidebar navigation on desktop, a tap-friendly layout on mobile. Each section is one focused screen.

| Screen | What you do there |
|--------|-------------------|
| **Dashboard** | See today / week / month revenue, profit margin, and recent orders at a glance |
| **Orders** | Tap items off the menu grid to place an order; supports backdating |
| **Purchases** | Log vendor purchases by category, with a bulk-entry mode for restock days |
| **Finance** | Live cash-in-hand, the weekly cycle, and an end-of-day report |
| **Stock** | Current inventory levels per category, updated automatically |
| **Payouts** | Staff wages and expenses, deducted from cash |
| **Reports** | Daily, weekly, and monthly revenue, cost, and profit |
| **Profits** | Margin per menu item and revenue against cost |
| **Cost Analysis** | Spend grouped by purchase category |
| **AI Insights** | Weekly digest and reorder suggestions |
| **Settings** | Business details, currency, API key, and account |

Every screen works the same on a phone — the sidebar collapses to a menu, cards stack into a single column, and buttons stay large enough to tap during service.

---

## Architecture

```
Frontend     Single-page React (index.html) — no build step, no node_modules
Backend      Flask, Python 3.9+ — most routes in app.py, WhatsApp and AI as blueprints
Database     SQLite with WAL mode and foreign keys
Auth         Signed-session owner login, credentials from env; SameSite cookie + Origin check against CSRF
Parser       Python standard library (re + difflib)
AI           Anthropic SDK — Haiku for real-time, Sonnet for analysis (optional)
Deploy       Docker, Railway-ready
```

```
app.py                  Entry point — routes, auth, blueprint registration
start.py                Seeds the database, then starts the server
db/                     Database logic, split by concern
routes/                 Blueprints: whatsapp.py (parser API), ai.py (AI endpoints)
services/
  order_parser.py         Free-text → structured order
  ai.py                   Digest, reorder, and confirmation helpers
  ai_limits.py            Per-client and daily caps on AI calls
tests/                  Parser, finance/report, security, and AI-limit tests
index.html              The full frontend
Dockerfile              Container build
railway.toml            Railway deploy config
```

---

## Installation

**Requirements:** Python 3.9+ and pip.

```bash
git clone https://github.com/Gaurav-0704/VendorVault.git
cd VendorVault

pip install -r requirements.txt
python seed.py        # run once — creates and seeds the database
python app.py         # http://localhost:5000
```

Default login is `owner` / `vendorvault`. Change it with env vars before deploying anywhere public. To open it on your phone over the same WiFi, use **Settings → Network Access** for the exact URL.

### Environment Variables

Copy `.env.example` to `.env`. Everything has a sensible default for local use.

| Variable | Default | Purpose |
|----------|---------|---------|
| `PORT` | `5000` | Server port |
| `DEBUG` | `false` | Dev mode |
| `DB_DIR` | project root | Where the database file lives — point at a mounted volume in the cloud |
| `APP_USERNAME` | `owner` | Login username |
| `APP_PASSWORD` | `vendorvault` | Login password — change this |
| `APP_SECRET_KEY` | random per process (local only) | Signs the session cookie. **Required in production**: the app refuses to start on Railway (or with `APP_ENV=production`) without it |
| `DEMO_MODE` | `false` | Public demo only: shows and pre-fills the login on `/login` and enables the **Clear Demo Data** reset. Leave off for a real install |
| `WHATSAPP_VERIFY_TOKEN` | — | Meta webhook verification |
| `WHATSAPP_ACCESS_TOKEN` | — | Meta API access |
| `AI_MODEL_FAST` | `claude-haiku-4-5-20251001` | Model for real-time AI |
| `AI_MODEL_SMART` | `claude-sonnet-5` | Model for analysis |
| `AI_MAX_CALLS_PER_CLIENT_HOUR` | `10` | AI calls allowed per client per rolling hour (`0` = no cap) |
| `AI_MAX_CALLS_PER_DAY` | `100` | AI calls allowed per day across the app (`0` = no cap) |

The Anthropic API key isn't an env var — you add it in **Settings → AI API Key**, so it stays per-install and is never committed.

---

## Tests

```bash
python -m pytest tests/
```

- `test_order_parser.py` — clean input, typos (`noddles`→Noodles, `chiken`→Chicken), mixed separators, word quantities, customer names, greeting noise, edge cases.
- `test_finance.py` — daily/weekly/monthly reports, cash-in-hand, the Thursday–Sunday cycle, end-of-day, profits, against a throwaway SQLite DB with fixed dates.
- `test_security.py` — login never leaks the password outside demo mode, project files aren't served, secret key required in production, CSRF origin check.
- `test_ai_limits.py` — per-client and daily AI caps, and the `429` from the endpoints.

A full end-to-end check against a running server lives in `scripts/smoke_test.py`.

---

## Deployment

VendorVault ships with a `Dockerfile` and `railway.toml`. On Railway, connect the GitHub repo and it builds and runs on its own. Set `APP_PASSWORD` and `APP_SECRET_KEY` (the app won't start without the secret), set `DEMO_MODE=true` only for the public demo, and mount a volume at `/app/data` with `DB_DIR=/app/data` so data survives redeploys. The health check at `/health` confirms the app is live.

---

## License

MIT — Copyright (c) 2026 Gaurav Singh Thakur. See [LICENSE](LICENSE).
