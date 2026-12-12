# Deploying Job Hunter (public URL)

This app is a **FastAPI + SQLite** server app (with server-side scanning). That means it needs a real Python web server host.

## Best option: Render (recommended)

Vercel is not a good fit for this project because it is designed for serverless/Next.js apps, while this app uses:
- a long-running FastAPI server
- SQLite file persistence
- background scan threads

Render works well for this setup.

### 1) Push to GitHub

From the `job-hunter` folder:

```powershell
git init
git add .
git commit -m "Initial job-hunter app"
# create a new GitHub repo, then:
git remote add origin https://github.com/<your-username>/<your-repo>.git
git branch -M main
git push -u origin main
```

### 2) Deploy on Render

1. Go to https://render.com and sign in with GitHub.
2. Click **New +** → **Web Service**.
3. Select your repo.
4. Render can use these settings (also in `render.yaml`):
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
5. Add environment variables:
   - `LLM_PROVIDER=mock` (or `openai`/`anthropic`/`gemini`)
   - `OPENAI_API_KEY=...` (if using OpenAI)
   - `SECRET_KEY=<random string>`
   - `DATABASE_URL=sqlite:////tmp/job_hunter.db` (quick start)
6. Deploy. Render will give you a public `https://...onrender.com` URL.

### Important: persistence on Render free tier
- Render free web services use an **ephemeral filesystem**. A local SQLite DB in `/tmp` can be lost on restart/redeploy/sleep.
- For real persistence, use one of:
  - **Render Disk** (paid) and set `DATABASE_URL=sqlite:////var/data/job_hunter.db`
  - **Render Postgres** (recommended for hosted persistence) and set `DATABASE_URL` to the Postgres connection string (you would also add a Postgres driver like `psycopg[binary]` to `requirements.txt`)

## Option 2: Railway / Fly.io
Both work with the included `Dockerfile`.
- Railway: create a new project from GitHub repo, it will detect the Dockerfile.
- Fly.io: `fly launch` then `fly deploy`.

## Option 3: Quick access from other devices (no cloud deploy)
If you just want to open it on your phone/another computer on the same network:

```powershell
cd job-hunter
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Then find your PC's local IP (`ipconfig`) and open `http://<your-pc-ip>:8000` on the other device.
(Windows Firewall may prompt you to allow Python.)

For a temporary public URL from your local machine, use a tunnel (e.g. Cloudflare Tunnel or ngrok) pointing to `localhost:8000`.
