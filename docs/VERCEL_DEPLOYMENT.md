# Hosting on Vercel

## Important Architecture Note
**Vercel hosts the single-page frontend (`frontend/public/`) globally over HTTPS**, which is ideal for viewing your Nigerian-time dashboard from desktop or mobile.

However, Vercel serverless functions **cannot** run:
- The official **MetaTrader 5 (`MetaTrader5`)** Python package (requires a Windows OS with the MT5 terminal running).
- Long-running **background monitoring loops** (`MonitorWorker`) or persistent **WebSockets** (`/ws/live`).
- A persistent local **SQLite** database file.

## Recommended Setup (Hybrid — Best & Safest)
1. **Frontend on Vercel** (uses [vercel.json](../vercel.json)):
   - Push this repository to GitHub (make sure `.env` is ignored).
   - Import the repo in Vercel — Vercel automatically reads `vercel.json` and deploys `frontend/public/`.
2. **Backend + Read-Only MT5 Bridge on your Windows PC or Windows VPS**:
   - Install Python 3.11+, copy `.env.example` to `.env`, and set:
     ```env
     ALLOWED_ORIGINS=https://your-project-name.vercel.app
     MT5_MODE=live
     ```
   - Start FastAPI locally:
     ```powershell
     cd backend
     uvicorn app.main:app --host 127.0.0.1 --port 8000
     ```
   - Expose it securely over HTTPS using **Cloudflare Tunnel** (`cloudflared tunnel --url http://127.0.0.1:8000`) or another reverse proxy.
3. **Connect the Vercel Dashboard to Your Backend**:
   - Open your Vercel site, open browser DevTools console once, and run:
     ```js
     localStorage.setItem("ethusd_api_base", "https://your-tunnel-domain.trycloudflare.com");
     location.reload();
     ```
   - Or deploy with a `config.js` script that sets `window.ETHUSD_API_BASE` to your HTTPS backend URL (never put tokens or secrets in it).

## Deploy via Vercel CLI
If you prefer the CLI (requires Node 18+ for latest Vercel CLI):
```powershell
npm i -g vercel
vercel
vercel --prod
```
