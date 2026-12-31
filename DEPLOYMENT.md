# Deploy ReelDrop on Vercel + Render Free

This is a private, limited cloud preview for authorized video downloads. The local Windows mode remains unchanged. Vercel publishes only the static frontend; the browser connects directly to Render for processing and files. Nothing is proxied through Vercel. Follow the providers' usage policies and the source site's access rules.

## Cloud limits

- One processing job at a time and eight authenticated prepare requests per minute globally. Up to three prepared, unclaimed files; each link is single-use and expires after five minutes.
- Final files cannot exceed 50 MiB. Individual worker files are capped on Linux too; track merging may briefly need more total disk space. The worker has a three-minute processing timeout.
- Only administrator-approved source domains (including required CDN domains) and public IP addresses are allowed. No external domains are approved by default. Use only trusted, authorized sources.
- For a private application permitted by its host, the optional `REELDROP_ENABLED_PLATFORMS` setting accepts comma-separated profiles: `youtube`, `instagram`, `facebook`, `tiktok`, `twitter` (X), `vimeo`, `dailymotion`, `reddit`, `pinterest`, `twitch`, `snapchat`, `rumble`, `bilibili`, `bluesky`, `linkedin`, `telegram`, and `vk`. The explicit value `all` selects every curated profile in the installed version (including future profiles added through an update); it does not allow arbitrary websites. Each profile allows known page hosts and selected associated media CDN/API hosts for the worker. CDN hosts are not direct entry points by default. Only request videos you own or have explicit permission to download; do not use it to fetch protected music or content restricted by the source's access rules. Support remains best-effort, not guaranteed for every post or link; new CDN hostnames may need individual review. Login, DRM, live streams and bypassing site restrictions are unsupported.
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
5. Open the frontend, choose **Play sample** then **Save sample**, and enter your private access key from the backend's environment settings once. Select **Keep me signed in for 7 days** only on a trusted device. The server exchanges it for an opaque `Secure; HttpOnly; Partitioned` session cookie, with no access key or login token in browser Web Storage. Sessions are stored as hashes in a private local SQLite file (`REELDROP_SESSION_DB`, defaults to `~/.config/reeldrop/sessions.sqlite3`) so they survive process restarts when that storage persists. Rotating the key invalidates previous sessions. The cloud help dialog signs out and revokes the session. Browsers must accept the cross-site partitioned cookie. Verify the sample playback, progress and download. Once the sample works, test a small approved video you own.

## 4. Local verification

Run the following in the repository root:

```powershell
python -B test_worker.py
python -B test_formats.py
python -B test_sources.py
python -B test_cloud.py
python -B test_linkedin.py
$env:REELDROP_API_URL = 'https://your-service.onrender.com'
node build.mjs
```

The cloud tests use loopback fixtures only and test the cloud access key, CORS, file delivery, source allowlist, private-address blocking, rate limits and media tool arguments. Docker and the deployed HTTPS service must still be verified independently.

Output conversion uses the same installed FFmpeg tools and shared processing time budget. It tries stream copying first, then encoding if required. Cloud jobs remain limited to one at a time and a 50 MiB output; conversion needs temporary space for both the source and converted file. Encoding may consume significant CPU on free plans, so use smaller videos or lower quality if jobs time out.

To run the original Windows downloader, leave `REELDROP_CLOUD` unset and continue using `Start.cmd`. The original `index.html` uses same-origin requests and never asks for a cloud key.

## Uppcoder Spark preview

LinkedIn public video posts support full `linkedin.com` URLs and `lnkd.in` short share links. The `linkedin` profile (or `all`) must be enabled. A short share URL must resolve to a LinkedIn video post; a login wall, unrelated destination, or unavailable post is not accepted.

For the Python development environment, the observed `/app/` route forwards to port 8000. Set `PORT=8000`, the exact backend hostname (no scheme or path), and the Vercel frontend origin. Vercel's `REELDROP_API_URL` includes `/app`, while `REELDROP_PUBLIC_HOST` does not. Keep the access key outside the repository and the guarded FFmpeg/FFprobe wrappers outside the Pixi binary directory. Launch the backend with the `python-dev` Pixi environment. If using the YouTube profile on a permitted workload, a supported Node.js runtime must also be available in that environment. The bundled samples need no external network access.

Ask Uppcoder to confirm this authorized-video processing workload is permitted under its free plan, and ask for the supported persistent startup method for a bare Python app before enabling external platform profiles. Do not run an anonymous downloader, relay or workaround to the account's resource limits. A manual background process is not guaranteed to survive container restarts. Profiles default to disabled; keep them disabled until the host has confirmed your intended use.

### One-command updates

With the existing `~/.config/reeldrop/access-key` and installed Pixi dependencies, configure `deploy-uppcoder.sh` once: `bash deploy-uppcoder.sh --configure BACKEND_HOST FRONTEND_ORIGIN`. An optional fourth argument lists approved platform profiles, and an optional fifth argument lists approved custom domains. The setup stores only configuration in `~/.config/reeldrop/uppcoder.env`, outside Git, and deploys immediately. After that, `bash deploy-uppcoder.sh` pulls the latest commit, validates the configuration, refreshes the media wrappers, restarts only this checkout's Python server and checks `/health`. Running `bash deploy-uppcoder.sh --restart-only` skips the pull. An active download is interrupted during a restart, so deploy when idle. The access key and saved session database are retained. A successful health check confirms startup, not guaranteed compatibility with every external video. This helper does not set up a system service or automatic recovery after a container restart; use the hosting provider's supported startup mechanism for that.

## Creator-provided YouTube originals

When a creator provides a direct file for a video you have permission to distribute, enable the YouTube profile and include the file host in REELDROP_ALLOWED_HOSTS. Keep any existing hosts in the list. On Uppcoder, update the existing private ~/.config/reeldrop/uppcoder.env and restart with bash deploy-uppcoder.sh --restart-only after deploying the new code.

Create ~/.config/reeldrop/originals.json outside the repository, readable only by the server owner. Example with fictional values:

    {"abcdefghijk":"https://media.example.com/authorized-video.mp4"}

Use the 11-character video ID and a direct HTTPS MP4, WebM, MKV or MOV URL. Use only files you intend to share with every authenticated ReelDrop user. No cookies, page links, or YouTube playback tokens are needed. The mapping is read on each request. Remove an entry to restore normal extraction. Original files retain their own resolution. The cloud size limit and network restrictions still apply. For an unregistered video, a verification request can still prevent downloading.
