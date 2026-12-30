# ReelDrop

For the optional private cloud preview via Vercel and Render Free, see [DEPLOYMENT.md](DEPLOYMENT.md). The instructions below describe the original local Windows mode.

Extract the ZIP first. Install.cmd copies the project to %LOCALAPPDATA%\ReelDrop and runs Start.cmd. For portable use, run Start.cmd from this folder. Open http://127.0.0.1:8917/ on this PC. Keep the terminal open during downloads. Press Ctrl+C to stop.

Requires Python 3.11+, FFmpeg and ffprobe on PATH. Start.cmd installs yt-dlp if missing. For extractor updates run python -m pip install -U "yt-dlp[default]" in a terminal. Node.js is used for sites that require JavaScript.

Paste a public video URL, select quality, and click Download video. The browser saves the file according to its download settings. Play Afterglow on the homepage or use Save sample to process the same local eight-second silent 540p MP4. The separate three-second test pattern is used in automated tests. The original container or merged MP4/MKV is used. Direct files without resolution metadata can exceed the selected maximum. Separate video/audio tracks have independent progress. Site rules, region limits, authentication, network access and extractor changes affect availability.

Use only with trusted links and permission. Local single-user use only. Keep bound to loopback. Do not expose to the Internet. Two simultaneous jobs, 30 minutes per job. Allow space in the Windows temporary folder for source tracks and merged files. Each file link is single-use. The server removes the temporary copy after transfer or disconnect. Unclaimed files expire after 30 minutes while running. Forced shutdown can leave ReelDrop- folders in TEMP. Browser history stores the last 20 prepared file names and times locally.

Run python test_worker.py for an isolated HTTP fixture test. It mocks the network guard only inside the test process to allow the loopback fixture.

Use Video details to inspect duration, resolutions and estimated size before downloading. Details depend on the source and selected quality. Download speed and remaining time apply to the current track. The server checks for 128 MiB of free temporary space before starting and during download progress updates. Large files and merging may require much more space.

Video details reuses the last 20 successful lookups or downloads for up to 10 minutes in server memory. The same link and quality use the same entry. Restarting the server clears it.

## Finding videos

Paste an individual public link for normal extraction, or use **Scan page for videos** on a trusted page. A generic page can offer up to 20 sources, including alternate encodings of the same video. Choose one to see its details, then click Download video. Change the quality and use Video details to update estimates. The server retains selection URLs in memory for up to 10 minutes of reuse. Refresh the scan for expired links.

Site-specific yt-dlp extractors handle recognized links. Generic discovery reads up to 2 MiB of HTML and checks video elements, media links, lazy attributes, common embed frames, metadata, JSON-LD and simple script values. A thumbnail appears if the source offers a small compatible poster. A preview can be incomplete. HLS and DASH are for accessible on-demand streams. A missing fragment stops the job instead of silently accepting an incomplete video.

For JavaScript rendering, Start.cmd attempts to install playwright-core locally with npm if necessary. Use Node.js, npm and a recent Edge or Chrome. Explicit page scans and fallback discovery on unsupported generic pages may run page scripts in a fresh sandboxed browser. The renderer allows a short wait and limited same-origin script and data requests through the worker. Cross-site scripts, interaction-only players, login, protected video and live broadcasts may be unavailable. Browser startup failures still allow static discovery.

## Verification

Run `python -B test_worker.py` and `python -B test_sources.py`. These use real FFmpeg and temporary loopback fixtures. The test-only validation exceptions are scoped to the fixture. To include the dynamic browser test, set `$env:REELDROP_BROWSER_TEST='1'` in PowerShell before running the second command. The fallback tests intentionally exercise unsupported URLs before trying an embedded source.

## Download ad

The browser shows a single local ReelDrop demo ad for five visible seconds after a file is ready, including the sample. Switching tabs pauses the countdown. Escape or Cancel download stops the browser save. Unclaimed files follow normal expiry. Scans, previews and failed preparations have no ad. This is a frontend demo with no third-party ad network, tracking or revenue.

## Download banners

Use Scan page for videos with a trusted public landing page. ReelDrop checks clear download, direct, watch and quality labels including image alt text. It follows at most three levels and seven pages, with two browser renders per scan. Repeated links and common category, advertising and installer links are filtered. If several sources are found, choose one before downloading.

A rendered page may request a link through a visible Generate Download Link button. Only public read requests are supported. The browser does not use your signed-in profile, submit forms, invent signed links or handle verification. When a host returns a same-site options page instead of video, use Open download options. Those links may expire or be specific to the session. Confirm the file name and source on the host before continuing.
