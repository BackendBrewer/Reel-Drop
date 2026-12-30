# Deploy ReelDrop on Vercel + Render Free

This is a private, limited cloud preview for authorized video downloads. The local Windows mode remains unchanged. Vercel publishes only the static frontend; the browser connects directly to Render for processing and files. Nothing is proxied through Vercel. Follow the providers' usage policies and the source site's access rules.

## Cloud limits

- One processing job at a time and eight authenticated prepare requests per minute globally. Up to three prepared, unclaimed files; each link is single-use and expires after five minutes.
- Final files cannot exceed 50 MiB. Individual worker files are capped on Linux too; track merging may briefly need more total disk space. The worker has a three-minute processing timeout.
- Only administrator-approved source domains (including required CDN domains) and public IP addresses are allowed. No external domains are approved by default. Use only trusted, authorized sources.
- Cloud browser rendering is disabled because of Render Free's memory constraint. Static page discovery and supported native HTTP/HLS/DASH streams remain available. The original local mode retains Playwright. Some sources may reject cloud IPs, require sign-in, or use unsupported formats.
- Render Free may sleep after inactivity, restart, or suspend services with excessive traffic. Do not use this preview for an anonymous public multi-user downloader. It is not production-hardened or guaranteed always-on.

## 1. Push the repository

Commit and push these source/config changes to the existing GitHub repository. Do not commit access keys or generated `dist` output. Existing tracked `node_modules` aren't needed by either deployment; the deployment contexts exclude them.

## 2. Create a Render backend

1. Sign in to [Render](https://dashboard.render.com/) using GitHub. Choose **New → Blueprint** and select the ReelDrop repository. Use the root `render.yaml` and keep the plan **Free**, or use **New → Web Service**, select Docker and Free, and configure the variables below manually.
2. Set `REELDROP_FRONTEND_ORIGIN` to the intended Vercel production origin, for example `https://your-reeldrop-project.vercel.app`. Adjust it later if Vercel assigns a different domain. No path or trailing slash.
3. Set `REELDROP_ALLOWED_HOSTS` to a comma-separated list of source domains you control or trust and have permission to use, along with any required CDN domains. For example, `videos.yourdomain.example,cdn.yourdomain.example`. A `*.domain.example` entry permits only its subdomains, not the root. Do not use a broad wildcard. To allow only bundled samples, omit this variable or leave it empty in a manually configured service.
4. The Blueprint automatically creates the secret `REELDROP_ACCESS_KEY`. For manual setup, set `REELDROP_CLOUD=1` and generate a private key with `python -c "import secrets; print(secrets.token_urlsafe(32))"`, then enter it under `REELDROP_ACCESS_KEY`. Never put the key in Vercel, GitHub, client code, logs or a URL. The service automatically uses Render's `PORT` and `RENDER_EXTERNAL_HOSTNAME`. If necessary, set `REELDROP_PUBLIC_HOST` to the backend hostname without scheme or path.
5. Deploy. Check `https://your-service.onrender.com/health` returns `OK`. Copy the actual Render HTTPS origin.

## 3. Create a Vercel frontend

1. Sign in to [Vercel](https://vercel.com/new) using GitHub. Import the same repository. Use the root directory and the **Other** framework preset if asked. Use the Hobby plan for personal use.
2. Add the environment variable `REELDROP_API_URL` with your actual Render HTTPS origin (no path). This is a public URL, not a secret. Never add `REELDROP_ACCESS_KEY` to Vercel.
3. The included `vercel.json` sets the build command `node build.mjs`, output directory `dist`, and skips dependency installation. Only `index.html`, `sunset.mp4`, and `sunset.webp` are published.
4. Deploy and copy the assigned production Vercel origin into Render's `REELDROP_FRONTEND_ORIGIN`. Redeploy Render if it differs from the value set earlier. Only that exact browser origin is approved; preview deployments require separate configuration.
5. Open the frontend, choose **Save sample**, and enter your private access key from Render's environment settings. Verify the sample playback, progress, ad and download. The access key stays in page memory only and disappears on reload; the cloud help dialog can also forget it. Once the sample works, test a small approved video you own.

## 4. Local verification

Run the following in the repository root:

```powershell
python -B test_worker.py
python -B test_sources.py
python -B test_cloud.py
$env:REELDROP_API_URL = 'https://your-service.onrender.com'
node build.mjs
```

The cloud tests use loopback fixtures only and test the cloud access key, CORS, file delivery, source allowlist, private-address blocking, rate limits and media tool arguments. Docker and the deployed HTTPS service must still be verified independently.

To run the original Windows downloader, leave `REELDROP_CLOUD` unset and continue using `Start.cmd`. The original `index.html` uses same-origin requests and never asks for a cloud key.
