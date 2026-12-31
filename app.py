import json, os, secrets, shutil, subprocess, sys, tempfile, threading, time, webbrowser, signal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, quote, parse_qs, urljoin
import discovery
from media_profiles import PLATFORM_HOSTS, host_matches, platform_selection
import base64
import re
from ipaddress import ip_address
import socket
from hashlib import sha256
import sqlite3
from contextlib import contextmanager
from http.cookies import SimpleCookie, CookieError

ROOT = Path(__file__).resolve().parent
LOCAL_ASSETS = {
    '/': ('index.html', 'text/html'),
    '/style.css': ('style.css', 'text/css'),
    '/reeldrop.js': ('reeldrop.js', 'text/javascript'),
}
CLOUD = os.environ.get('REELDROP_CLOUD') == '1'
PORT = int(os.environ.get('PORT', '10000')) if CLOUD else 8917
HOST = (os.environ.get('REELDROP_PUBLIC_HOST') or os.environ.get('RENDER_EXTERNAL_HOSTNAME', '')).lower() if CLOUD else f"127.0.0.1:{PORT}"
URL = 'https://' + HOST if CLOUD else 'http://' + HOST
CLOUD_ORIGIN = os.environ.get('REELDROP_FRONTEND_ORIGIN', '').rstrip('/')
CLOUD_KEY = os.environ.get('REELDROP_ACCESS_KEY', '')
CLOUD_HOSTS = tuple(h.strip().lower().rstrip('.') for h in os.environ.get('REELDROP_ALLOWED_HOSTS','').split(',') if h.strip())
CLOUD_PLATFORMS = platform_selection(os.environ.get('REELDROP_ENABLED_PLATFORMS',''))
CLOUD_MAX_BYTES = 50 * 1024**2
CLOUD_TIMEOUT = 180
CLOUD_EXPIRY = 300
# Output containers and fallback encoders. Copy compatible streams first.
VIDEO_FORMATS = {
    'mp4': ('mp4', ('-c:v','libx264','-preset','veryfast','-crf','23','-c:a','aac')),
    'mkv': ('matroska', ('-c:v','libx264','-preset','veryfast','-crf','23','-c:a','aac')),
    'mov': ('mov', ('-c:v','libx264','-preset','veryfast','-crf','23','-c:a','aac')),
    'webm': ('webm', ('-c:v','libvpx-vp9','-b:v','0','-crf','32','-deadline','realtime','-cpu-used','6','-c:a','libopus')),
    'avi': ('avi', ('-c:v','mpeg4','-q:v','5','-c:a','libmp3lame')),
    'wmv': ('asf', ('-c:v','wmv2','-q:v','5','-c:a','wmav2')),
    'flv': ('flv', ('-c:v','flv','-q:v','5','-c:a','libmp3lame')),
    'ts': ('mpegts', ('-c:v','libx264','-preset','veryfast','-crf','23','-c:a','aac')),
    'mpg': ('mpeg', ('-c:v','mpeg2video','-q:v','5','-c:a','mp2','-r','25')),
    '3gp': ('3gp', ('-c:v','libx264','-preset','veryfast','-crf','23','-c:a','aac')),
}
MEDIA_INPUT_FORMATS = 'mov,matroska,webm,avi,flv,mpegts,mpeg,asf,ogg'
slots = threading.BoundedSemaphore(1 if CLOUD else 2)
files = {}
lock = threading.Lock()
request_times = []
auth_times = []
SESSION_DB = Path(os.environ.get('REELDROP_SESSION_DB', str(Path.home()/'.config'/'reeldrop'/'sessions.sqlite3')))
SESSION_COOKIE = '__Host-reeldrop_session'
SESSION_TTL = 7 * 24 * 3600
TAB_SESSION_TTL = 24 * 3600

@contextmanager
def session_db():
    # Only opaque token hashes are persisted, never the access key or session token.
    SESSION_DB.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(SESSION_DB, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
    except FileExistsError:
        pass
    if os.name == 'posix':
        SESSION_DB.chmod(0o600)
    conn = sqlite3.connect(SESSION_DB, timeout=5)
    try:
        with conn:
            conn.execute('CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, key_hash TEXT NOT NULL, expires INTEGER NOT NULL)')
            yield conn
    finally:
        conn.close()

def session_digest(value):
    return sha256(value.encode()).hexdigest()

def session_from_cookie(header):
    try:
        cookies = SimpleCookie()
        cookies.load(header)
        token = cookies[SESSION_COOKIE].value
        if re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
            return token
    except (CookieError, KeyError, ValueError):
        pass
    return None

def valid_key(header):
    return bool(CLOUD_KEY) and secrets.compare_digest(header.encode('utf8'), ('Bearer '+CLOUD_KEY).encode('utf8'))

def valid_session(token):
    if not token or not CLOUD_KEY:
        return False
    with session_db() as db:
        return db.execute('SELECT 1 FROM sessions WHERE token_hash=? AND key_hash=? AND expires>?',
                          (session_digest(token), session_digest(CLOUD_KEY), int(time.time()))).fetchone() is not None

def issue_session(remember, old_token=None):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    key_hash = session_digest(CLOUD_KEY)
    ttl = SESSION_TTL if remember else TAB_SESSION_TTL
    with session_db() as db:
        db.execute('DELETE FROM sessions WHERE expires<=? OR key_hash!=?', (now, key_hash))
        if old_token:
            db.execute('DELETE FROM sessions WHERE token_hash=?', (session_digest(old_token),))
        # Keep storage bounded even if an administrator creates many sessions.
        db.execute('DELETE FROM sessions WHERE token_hash IN (SELECT token_hash FROM sessions ORDER BY expires DESC, rowid DESC LIMIT -1 OFFSET 15)')
        db.execute('INSERT INTO sessions VALUES (?, ?, ?)', (session_digest(token), key_hash, now+ttl))
    return token

def revoke_session(token):
    if token:
        with session_db() as db:
            db.execute('DELETE FROM sessions WHERE token_hash=?', (session_digest(token),))

def session_cookie(token, remember=False, clear=False):
    # The API and Vercel frontend are on different HTTPS sites, so the cookie
    # uses CHIPS and explicit Origin/Host checks instead of SameSite=Strict.
    cookie = f'{SESSION_COOKIE}={token or ""}; Path=/; Secure; HttpOnly; SameSite=None; Partitioned'
    if remember or clear:
        cookie += f'; Max-Age={0 if clear else SESSION_TTL}'
    return cookie

def within_minute_limit(times, capacity):
    with lock:
        now = time.monotonic()
        times[:] = [t for t in times if now - t < 60]
        if len(times) >= capacity:
            return False
        times.append(now)
        return True

def auth_limit():
    return within_minute_limit(auth_times, 12)

def cloud_limit():
    return within_minute_limit(request_times, 8)

def allowed_host(host, *, entry=False):
    return host_matches(host, CLOUD_HOSTS, CLOUD_PLATFORMS, entry)

def verify_cloud_config():
    if not re.fullmatch(r'[a-z0-9.-]+', HOST) or '.' not in HOST:
        raise SystemExit('Set REELDROP_PUBLIC_HOST to the backend hostname.')
    origin = urlsplit(CLOUD_ORIGIN)
    if origin.scheme != 'https' or not origin.hostname or origin.netloc != origin.hostname or origin.path or origin.query or origin.fragment:
        raise SystemExit('Set REELDROP_FRONTEND_ORIGIN to the exact HTTPS Vercel origin (no path).')
    if len(CLOUD_KEY) < 32 or not CLOUD_KEY.isascii() or any(c.isspace() for c in CLOUD_KEY):
        raise SystemExit('Set REELDROP_ACCESS_KEY to a random, private key of at least 32 characters.')
    if any(platform not in PLATFORM_HOSTS for platform in CLOUD_PLATFORMS):
        raise SystemExit('REELDROP_ENABLED_PLATFORMS supports all or ' + ','.join(PLATFORM_HOSTS) + ' only.')
    for host in CLOUD_HOSTS:
        if not re.fullmatch(r'(?:\*\.)?(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*', host):
            raise SystemExit('REELDROP_ALLOWED_HOSTS must contain valid domain names.')

# Store display fields only, never media links or the original URL.
recent_details = {}

def details_key(data):
    return sha256(data['url'].encode()).digest(), data['quality'], data.get('format','mp4')

def remember_details(key, info):
    with lock:
        recent_details.pop(key, None)
        if len(recent_details) >= 20:
            recent_details.pop(next(iter(recent_details)))
        recent_details[key] = (time.monotonic() + 600, info)

def cached_details(key):
    with lock:
        entry = recent_details.get(key)
        if entry and entry[0] > time.monotonic():
            return entry[1]
        recent_details.pop(key, None)

def validate(url, *, entry=False):
    if not isinstance(url,str) or len(url)>8192 or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]',url):
        raise ValueError('Paste one public video link.')
    url=url.strip()
    if len(url)>1 and (url[0],url[-1]) in (('"','"'),("'","'"),('\u201c','\u201d')):
        url=url[1:-1].strip()
    markdown=re.fullmatch(r'\[([^\]\n]*)\]\((https?://[^\s]+)\)',url,re.I)
    if markdown:
        caption, target=markdown.groups()
        if re.search(r'https?://',caption,re.I) and caption!=target:
            raise ValueError('The displayed link differs from its destination. Paste the URL directly.')
        url=target
    if not url:
        raise ValueError('Video URL is required.')
    if re.match(r'https?://',url,re.I) and re.search(r'\s+[^?]*\.(mp4|webm|mov|mkv|m3u8)(?:[?#]|$)',url,re.I) and len(re.findall('https?://',url,re.I))==1:
        raise ValueError('Link contains spaces. Copy the full URL with spaces encoded as %20.')
    if any(c.isspace() for c in url) or url.startswith(('<','(')):
        links=re.findall(r"""https?://[^\s<>"']+""",url,re.I)
        if len(links)!=1:
            raise ValueError('Paste one public video link at a time.')
        url=links[0].rstrip('.,!;،۔')
        while url.endswith(')') and url.count(')')>url.count('('):
            url=url[:-1]
    if url.startswith('//'):
        url='https:'+url
    elif re.match(r'^(?:[\w-]+\.)+[a-zA-Z]{2,}(?=[:/?#]|$)',url):
        url='https://'+url
    u = urlsplit(url)
    if u.scheme not in ('https','http') or not u.hostname or u.username is not None or u.port not in (None,80,443):
        raise ValueError("Paste a public HTTP or HTTPS video link.")
    if len(url)>8192 or any(c.isspace() for c in url) or '\\' in url:
        raise ValueError("Check your link for spaces or invalid characters.")
    if CLOUD and not allowed_host(u.hostname, entry=entry):
        raise ValueError('This source is not on the approved cloud host list. Ask your ReelDrop administrator to enable an authorized source.')
    if u.hostname in ('youtu.be','www.youtu.be') and re.fullmatch(r'/[a-zA-Z0-9_-]{11}/?', u.path):
        return 'https://www.youtube.com/watch?v=' + u.path.strip('/')
    if u.hostname in ('youtube.com','www.youtube.com','m.youtube.com','music.youtube.com') and u.path.rstrip('/') in ('/playlist','/watch'):
        fields=parse_qs(u.query)
        video=fields.get('v',[''])[0]
        mix=re.fullmatch(r'RD([a-zA-Z0-9_-]{11})',fields.get('list',[''])[0])
        if not video and mix:
            video=mix[1]
        if re.fullmatch(r'[a-zA-Z0-9_-]{11}',video):
            return 'https://www.youtube.com/watch?v='+video
    return url

# Ephemeral handles prevent signed source URLs from appearing in the UI or history.
choices = {}

def list_sources(page, sources):
    now = time.monotonic()
    options = []
    with lock:
        for handle in list(choices):
            if choices[handle][0] <= now:
                choices.pop(handle)
        for item in sources[:discovery.MAX_SOURCES]:
            while len(choices) >= 200:
                choices.pop(next(iter(choices)))
            handle = secrets.token_hex(16)
            choices[handle] = (now+600, page, item)
            options.append(dict(id=handle, title=item['title'], kind=item['kind'],
                                host=urlsplit(item['url']).hostname))
    return options

def poster_data(dl, src):
    from yt_dlp.networking.exceptions import RequestError
    if not src:
        return None
    try:
        with dl.urlopen(validate(src)) as response:
            mime=response.headers.get('Content-Type','').split(';')[0].lower()
            if mime not in ('image/jpeg','image/png','image/webp'):
                return None
            raw=response.read(256001)
            if len(raw)<=256000:
                return 'data:'+mime+';base64,'+base64.b64encode(raw).decode()
    except (ValueError,OSError,RequestError):
        return None

def guard_network():
    resolve = socket.getaddrinfo
    def public_only(*args,**kw):
        host = args[0] if args else kw.get('host')
        if CLOUD and not allowed_host(host):
            # Record just a DNS name, never a request URL, query or credential.
            clean = str(host or '').lower().rstrip('.')
            if re.fullmatch(r'[a-z0-9.-]{1,253}',clean):
                print('REELDROP_BLOCKED_HOST: '+clean,file=sys.stderr,flush=True)
            raise OSError('Only approved source hosts are allowed')
        rows = resolve(*args,**kw)
        for row in rows:
            ip = ip_address(row[4][0])
            if not ip.is_global or ip.is_multicast:
                raise OSError("Private network addresses are blocked")
        return rows
    socket.getaddrinfo = public_only

def check_space(required=0):
    if shutil.disk_usage(tempfile.gettempdir()).free < required + 128 * 1024**2:
        raise ValueError('Not enough temporary disk space.')

def video_info(result):
    formats = result.get('formats') or []
    heights = sorted({f['height'] for f in formats if f.get('height') and f.get('vcodec') != 'none'}, reverse=True)
    tracks = result.get('requested_formats') or [result]
    sizes = [f.get('filesize') or f.get('filesize_approx') for f in tracks]
    return dict(title=str(result.get('title') or 'Video')[:200], duration=result.get('duration'),
                heights=heights, size=sum(sizes) if all(sizes) else None,
                height=result.get('height'), ext=result.get('ext'),
                silent=all(f.get('acodec') == 'none' for f in tracks))

def youtube_issue(message):
    """Return a safe diagnostic without exposing extractor URLs or cookies."""
    msg = message.lower().replace('\u2019', "'")
    if 'http error 429' in msg or 'too many requests' in msg:
        return ('youtube_rate_limit', 'YouTube limited requests (429). Wait before retrying.')
    if 'not a bot' in msg or 'confirm you are human' in msg:
        return ('youtube_verification', 'YouTube asked this connection to confirm it is not a bot. No video formats were returned.')
    if 'confirm your age' in msg or 'age-restricted' in msg:
        return ('youtube_age', 'YouTube requires age verification for this video.')
    if 'private video' in msg or 'video is private' in msg:
        return ('youtube_private', 'This video is private. YouTube requires an account with access.')
    if 'sign in' in msg or 'login required' in msg or 'log in' in msg:
        return ('youtube_login', 'YouTube requested sign-in. ReelDrop does not use your browser login.')
    if 'http error 403' in msg:
        return ('youtube_forbidden', 'YouTube refused the media request (403).')
    if 'challenge solving failed' in msg or 'no supported javascript runtime' in msg:
        return ('youtube_runtime', 'YouTube extraction failed at the JavaScript step. Check the runtime and yt-dlp-ejs.')
    return None


def public_youtube_details(dl, url):
    canonical = validate(url)
    if not re.fullmatch(r'https://www\.youtube\.com/watch\?v=[\w-]{11}', canonical):
        return None
    endpoint = 'https://www.youtube.com/oembed?format=json&url=' + quote(canonical, safe='')
    from yt_dlp.networking.exceptions import RequestError
    try:
        with dl.urlopen(endpoint) as response:
            item = json.loads(response.read(65536))
    except (RequestError, OSError, ValueError):
        return None
    if isinstance(item, dict) and isinstance(item.get('title'), str) and item['title'].strip():
        return dict(title=item['title'][:200], author=str(item.get('author_name') or '')[:120],
                    partial=True, heights=[])
    return None

def youtube_runtime_report():
    """Check the same environment that will start the downloader. No network requests."""
    from importlib.metadata import version, PackageNotFoundError
    parts = []
    for package in ('yt-dlp', 'yt-dlp-ejs'):
        try:
            parts.append(f'{package} {version(package)}')
        except PackageNotFoundError:
            parts.append(f'{package} missing (install requirements.txt)')
    supported = False
    for runtime, minimum in [('deno', (2, 3, 0)), ('node', (22, 0, 0))]:
        exe = shutil.which(runtime)
        if not exe:
            continue
        try:
            output = subprocess.check_output([exe, '--version'], timeout=5, text=True, stderr=subprocess.STDOUT)
            match = re.search(r'(\d+)\.(\d+)\.(\d+)', output)
            if match:
                ok = tuple(map(int, match.groups())) >= minimum
                parts.append(runtime + ' ' + match[0] + ('' if ok else ' (outdated)'))
                supported |= ok
        except (OSError, subprocess.SubprocessError):
            parts.append(runtime + ' unavailable')
    if not supported:
        parts.append('Install Node.js 22+ or Deno 2.3+ in the server environment')
    return 'YouTube setup: ' + ', '.join(parts)


def video_format(constraint, youtube=False):
    # Exclude individually oversized tracks before selection. The final size guard
    # still applies to merged files and sources that omit content lengths.
    size = f'[filesize<=?{CLOUD_MAX_BYTES}]' if CLOUD and youtube else ''
    def choices(height):
        video = 'bv' + height + size
        combined = 'b' + height + size
        if youtube:
            # Prefer broadly playable audio. Keep the original tracks as a last
            # resort if no compatible audio or combined file was published.
            audio = 'ba' + size
            return [video + '+' + audio + '[acodec!*=iamf]', combined,
                    video + '+' + audio, video]
        return [video + '+ba', combined, video]
    formats = choices(constraint)
    if constraint:
        formats.extend(choices('[height=?0]'))
    selector = '/'.join(formats)
    if CLOUD:
        selector = re.sub(r'\b(bv|ba|b)\b', r'\1[protocol~="^(https?|m3u8_native|http_dash_segments)$"]', selector)
    return selector


def resolve_linkedin_share(dl, url):
    """Resolve a LinkedIn share link before choosing the video extractor."""
    if urlsplit(url).hostname not in ('lnkd.in', 'www.lnkd.in'):
        return url
    from yt_dlp.networking.exceptions import RequestError
    from yt_dlp.extractor.linkedin import LinkedInIE
    try:
        with dl.urlopen(url) as response:
            target = validate(response.url, entry=True)
    except (RequestError, OSError, ValueError):
        raise ValueError('Could not open the LinkedIn short link. Paste the full public LinkedIn video post URL.') from None
    if urlsplit(target).hostname not in ('linkedin.com', 'www.linkedin.com') or not LinkedInIE.suitable(target):
        raise ValueError('This LinkedIn short link does not lead to an accessible video post. Paste the full public LinkedIn video post URL.')
    return target


def worker():
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError
    if CLOUD:
        # Only Python-networked handlers: native curl can resolve names without
        # passing through guard_network() and would bypass its IP checks.
        class GuardedYoutubeDL(YoutubeDL):
            def build_request_director(self, handlers, preferences=None):
                return super().build_request_director(
                    [handler for handler in handlers if handler.RH_KEY in ('Urllib','Requests')], preferences)
        YoutubeDL = GuardedYoutubeDL
    data=json.load(sys.stdin)
    guard_network()
    if CLOUD and sys.platform.startswith('linux'):
        import resource
        resource.setrlimit(resource.RLIMIT_FSIZE, (CLOUD_MAX_BYTES, CLOUD_MAX_BYTES))
    preview = data.get('preview') is True
    limit=data['quality']
    constraint = '[height<='+limit+']' if limit!='best' else ''
    last=0
    def progress(d):
        nonlocal last
        if d.get('status') != 'finished' and time.monotonic()-last<.4: return
        check_space()
        if CLOUD and (d.get('total_bytes') or d.get('total_bytes_estimate') or d.get('downloaded_bytes') or 0) > CLOUD_MAX_BYTES:
            raise ValueError('Cloud file limit is 50 MB.')
        if CLOUD and sum(p.stat().st_size for p in Path('.').glob('clip*') if p.is_file()) > CLOUD_MAX_BYTES:
            raise ValueError('Cloud file limit is 50 MB.')
        info = d.get('info_dict') or {}
        track = 'Audio' if info.get('vcodec') == 'none' else ('Video' if info.get('acodec') == 'none' else 'Media')
        last=time.monotonic()
        total=d.get('total_bytes') or d.get('total_bytes_estimate')
        done=d.get('downloaded_bytes',0)
        print(json.dumps(dict(track=track,speed=d.get("speed"),eta=d.get("eta"),mb=round(done/1048576,1),pct=min(100,round(done*100/total)) if total else None)),flush=True)
    class Logger:
        def debug(self,*a): pass
        def warning(self,msg): print(msg,file=sys.stderr)
        def error(self,msg): print(msg,file=sys.stderr)
    # Run the same format selection for both paths. Simulation stops before writing media.
    options=dict(simulate=preview,noplaylist=True,playlist_items='1',quiet=True,logger=Logger(),
        proxy='',cachedir=False,socket_timeout=20,retries=2,fragment_retries=2,
        outtmpl='clip.%(ext)s',progress_hooks=[progress],js_runtimes={'deno':{}, 'node':{}},
        format_sort=['res','vcodec:h264','acodec:aac'],merge_output_format='mp4/mkv',
        match_filter=lambda info,**kw: 'Live videos are unsupported' if info.get('is_live') else None)
    options.update(hls_prefer_native=True,skip_unavailable_fragments=False,
                   concurrent_fragment_downloads=3,allow_unplayable_formats=False)
    youtube = urlsplit(data['url']).hostname in ('youtube.com', 'm.youtube.com', 'www.youtube.com', 'youtu.be', 'www.youtu.be')
    options['format'] = video_format(constraint, youtube)
    if CLOUD:
        # Native HTTP, HLS and DASH only; no external network download subprocesses.
        options.update(max_filesize=CLOUD_MAX_BYTES, concurrent_fragment_downloads=1,
                       socket_timeout=12, retries=1, fragment_retries=1,
                       postprocessor_args={'ffmpeg_i': ['-protocol_whitelist','file,pipe']})
        if os.environ.get('REELDROP_MEDIA_TOOLS'):
            options['ffmpeg_location'] = os.environ['REELDROP_MEDIA_TOOLS']
    original=data['url']
    selected=data.get('_selected')
    def emit(**event):
        print(json.dumps(event),flush=True)
    def offer(items):
        if len(items)>1 or (items and scan and preview):
            emit(sources=items)
            return True
        return False
    def referer(page,target):
        # Avoid sending the original query or path to a different host.
        ref=urlsplit(page)
        if ref.netloc!=urlsplit(target).netloc:
            return ref.scheme+'://'+ref.netloc+'/'
        return page
    if selected:
        options['http_headers']={'Referer':referer(selected['page'],original)}
    with YoutubeDL(options) as dl:
        if not selected and urlsplit(original).hostname in ('lnkd.in', 'www.lnkd.in'):
            emit(status='Opening the LinkedIn share link.')
            original=resolve_linkedin_share(dl,original)
        provider=discovery.platform(original)
        is_page=provider=='Generic' and not discovery.MEDIA.search(original)
        items=[]
        scan=data.get('scan') is True
        if is_page and not selected:
            emit(status='Looking for videos on the page.')
            items=discovery.inspect_page(dl,original,validate,render=scan and not CLOUD,report=emit)
            if offer(items):
                return
        target=original
        def extract_item(item):
            with YoutubeDL(dict(options,http_headers={'Referer':referer(item['page'],item['url'])})) as player:
                return player.extract_info(item['url'],download=True)
        try:
            if len(items)==1 and items[0]['page']!=original:
                target=items[0]['url']
                result=extract_item(items[0])
            else:
                result=dl.extract_info(original,download=True)
        except DownloadError as error:
            if preview:
                basic=public_youtube_details(dl,original)
                if basic:
                    issue = youtube_issue(str(error))
                    if issue:
                        basic['code'], basic['reason'] = issue
                        basic['verification'] = issue[0] == 'youtube_verification'
                    emit(info=basic)
                    return
            message=str(error).lower()
            blocked = any(x in message for x in (
                    'drm','sign in','login required','log in','verification','authwall',
                    'http error 401','http error 403','http error 429','private network'))
            if not selected and provider == 'LinkedIn' and 'unable to extract video' in message and not blocked:
                emit(status='Checking public LinkedIn video metadata.')
                print('Checking embedded sources',file=sys.stderr)
                items = discovery.linkedin_video_sources(dl,original,validate)
                if not items:
                    raise ValueError('LinkedIn did not expose a public video source for this post. Check that the post contains a video and is playable without signing in.') from None
                if offer(items):
                    return
                target = items[0]['url']
                result = extract_item(items[0])
            elif selected or not is_page or blocked:
                raise
            else:
                if not items and not scan and not CLOUD:
                    emit(status='Checking the rendered page for public videos.')
                    items=discovery.inspect_page(dl,original,validate,render=True,report=emit)
                    if offer(items):
                        return
                if not items or target==items[0]['url']:
                    raise
                print('Checking embedded sources',file=sys.stderr)
                target=items[0]['url']
                result=extract_item(items[0])
        if result and result.get('entries') is not None:
            result=next(iter(result['entries']),None)
        if not result: raise ValueError("No video")
        source=selected or (items[0] if items else {})
        protocol=result.get('protocol') or ''
        kind='HLS' if 'm3u8' in protocol else 'DASH' if 'dash' in protocol else discovery.label(target)
        site=result.get('extractor_key') or provider
        display=site if site!='Generic' else urlsplit(target).hostname
        if source.get('page') and discovery.platform(source['page']) == 'LinkedIn':
            display = 'LinkedIn'
            kind = source.get('kind') or kind
            if source.get('title'):
                result['title'] = source['title']
        if preview:
            info=video_info(result)
            poster=poster_data(dl,result.get('thumbnail') or source.get('poster'))
            emit(info=dict(info,platform=display,kind=kind,poster=poster))
            return
        try:
            emit(metadata=dict(video_info(result),platform=display,kind=kind))
        except (TypeError, ValueError, AttributeError):
            pass  # Optional metadata must never block a completed download.
        print(json.dumps(dict(status='Checking the downloaded file.')),flush=True)
        Path('title.txt').write_text(result.get('title') or 'Video',encoding='utf8')

def remove_temp(directory):
    for delay in (0, .1, .5, 1):
        if delay: time.sleep(delay)
        try:
            shutil.rmtree(directory)
            return
        except FileNotFoundError:
            return
        except OSError:
            continue
    print(f'Could not delete temporary directory {directory}', file=sys.stderr)

def cleanup(token):
    with lock: item=files.pop(token,None)
    if item: remove_temp(item[0].parent)

def stop_worker(proc):
    if CLOUD and sys.platform.startswith('linux'):
        try: os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError: pass
    elif proc.poll() is None:
        proc.kill()

def media_tool(name):
    wrappers = os.environ.get('REELDROP_MEDIA_TOOLS') if CLOUD else None
    return str(Path(wrappers)/name) if wrappers else name

def media_env():
    return {k:v for k,v in os.environ.items() if k != 'REELDROP_ACCESS_KEY'} if CLOUD else None

def video_extension(path):
    # Identify the actual container even for signed CDN URLs without a file extension.
    path=path.resolve()
    probe=subprocess.run([media_tool('ffprobe'),'-v','error','-select_streams','V:0','-show_entries',
        'stream=codec_type:format=format_name:format_tags=major_brand','-of','json',
        '-protocol_whitelist','file,pipe','-format_whitelist',
        MEDIA_INPUT_FORMATS,str(path)],cwd=path.parent,env=media_env(),capture_output=True,timeout=30)
    if not probe.returncode:
        info=json.loads(probe.stdout)
        fmt=info.get('format',{})
        container=fmt.get('format_name','').split(',')[0]
        if any(stream.get('codec_type')=='video' for stream in info.get('streams',[])):
            if container=='mov':
                brand=fmt.get('tags',{}).get('major_brand','').strip()
                if brand=='qt': return '.mov'
                if brand.startswith('3gp'): return '.3gp'
                return '.mp4'
            if container=='matroska':
                with path.open('rb') as stream:
                    return '.webm' if b'\x42\x82\x84webm' in stream.read(4096) else '.mkv'
            extensions={'mpegts':'.ts','mpeg':'.mpg','avi':'.avi','flv':'.flv','asf':'.wmv','ogg':'.ogv'}
            if container in extensions: return extensions[container]
    raise ValueError('No readable video found. Try a public video page or direct video link.')

def convert_video(path, output_format, send, deadline):
    extension = video_extension(path)
    if extension == '.' + output_format:
        return path, extension

    check_space(CLOUD_MAX_BYTES if CLOUD else path.stat().st_size)
    muxer, encoders = VIDEO_FORMATS[output_format]
    output = path.with_name('clip.converted.' + output_format)
    command = [media_tool('ffmpeg'),'-hide_banner','-nostdin','-v','error','-y']
    if CLOUD:
        command += ['-threads','1','-filter_threads','1']
    command += ['-protocol_whitelist','file,pipe','-format_whitelist',MEDIA_INPUT_FORMATS,
                '-i',str(path),'-map','0:V:0','-map','0:a:0?','-map_metadata','-1','-map_chapters','-1']
    # WMV players commonly expect Windows Media codecs, not just an ASF container.
    for copy in ((False,) if output_format == 'wmv' else (True, False)):
        output.unlink(missing_ok=True)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError('Video processing timed out. Try a smaller video or a lower quality.')
        args = command + (['-c','copy'] if copy else [
            *encoders,'-vf','pad=ceil(iw/2)*2:ceil(ih/2)*2','-pix_fmt','yuv420p'])
        if CLOUD:
            args += ['-threads','1']
            if not sys.platform.startswith('linux'):
                args += ['-fs',str(CLOUD_MAX_BYTES + 1024**2)]
        if output_format in ('mp4','mov','3gp'):
            args += ['-movflags','+faststart']
        args += ['-f',muxer,str(output)]
        if CLOUD and sys.platform.startswith('linux'):
            # Apply the same per-file hard limit as the extraction worker.
            args = [sys.executable,'-c',
                    'import os,resource,signal,sys; n=int(sys.argv[1]); resource.setrlimit(resource.RLIMIT_FSIZE,(n,n)); signal.signal(signal.SIGXFSZ,signal.SIG_DFL); os.execvp(sys.argv[2],sys.argv[2:])',
                    str(CLOUD_MAX_BYTES),*args]
        status = f'Converting video to {output_format.upper()}...' if copy else f'Encoding {output_format.upper()} video. This may take longer.'
        send(dict(status=status))
        with subprocess.Popen(args,cwd=path.parent,env=media_env(),stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL) as process:
            try:
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ValueError('Video conversion timed out. Try a smaller video or a lower quality.')
                    try:
                        returncode = process.wait(timeout=min(remaining,10))
                        break
                    except subprocess.TimeoutExpired:
                        send(dict(status=status))
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        if CLOUD and output.exists() and (output.stat().st_size > CLOUD_MAX_BYTES or
                                        (returncode and output.stat().st_size == CLOUD_MAX_BYTES)):
            raise ValueError('Converted video exceeds the 50 MB cloud file limit. Try a lower quality.')
        if not returncode and output.is_file():
            try:
                actual = video_extension(output)
            except ValueError:
                continue
            if actual == '.' + output_format:
                path.unlink()
                return output, actual
    raise ValueError(f'Could not convert this video to {output_format.upper()}. Try another format or check FFmpeg.')

def worker_error_detail(raw, returncode):
    """Select a real error, ignoring empty ERROR lines and unrelated warnings."""
    raw = re.sub(r'\x1b\[[0-9;]*m', '', raw.rsplit('Checking embedded sources',1)[-1])
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    def meaningful(line):
        return line.strip(' :').lower() not in ('','error','downloaderror: error','downloaderror')
    errors = [line[6:].strip() for line in lines if line.startswith('ERROR:') and meaningful(line[6:])]
    exceptions = [line.split(': ',1)[1] for line in lines if line.startswith('REELDROP_WORKER_EXCEPTION: ')]
    useful = [line for line in exceptions if meaningful(line)]
    blocked = [line.split(': ',1)[1] for line in lines if re.fullmatch(r'REELDROP_BLOCKED_HOST: [a-z0-9.-]{1,253}',line)]
    detail = (errors or useful or [''])[-1]
    if blocked and (not detail or any(x in detail.lower() for x in ('approved source','name resolution','getaddrinfo','unable to download','downloaderror:'))):
        return 'The source requested an unapproved media host: '+blocked[-1]+'. Review this host before allowing it.'
    if not detail:
        detail = 'The processing worker stopped without a detailed error (exit code '+str(returncode)+'). The source may be unavailable or unsupported.'
    # Source URLs can include signed parameters. Never return them in errors.
    return re.sub(r'https?://[^\s]+', '[link]', detail, flags=re.I)[:320]

ORIGINALS = Path.home() / '.config' / 'reeldrop' / 'originals.json'


def youtube_id(url):
    parts = urlsplit(url)
    if parts.hostname not in ('youtube.com', 'www.youtube.com', 'm.youtube.com'):
        return None
    if parts.path == '/watch':
        value = parse_qs(parts.query).get('v', [''])[0]
        return value if re.fullmatch(r'[a-zA-Z0-9_-]{11}', value) else None
    match = re.fullmatch(r'/(?:shorts|embed)/([a-zA-Z0-9_-]{11})/?', parts.path)
    return match[1] if match else None


def creator_original(url):
    # Only the server owner can associate a video with an original file.
    video_id = youtube_id(url)
    if not video_id:
        return None
    try:
        with ORIGINALS.open(encoding='utf-8-sig') as stream:
            raw = stream.read(1048577)
        if len(raw) > 1048576:
            raise ValueError
        entries = json.loads(raw)
        if not isinstance(entries, dict):
            raise ValueError
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        raise ValueError('Cannot read the creator file list. Check originals.json.') from None
    if video_id not in entries:
        return None
    target = entries[video_id]
    try:
        if not isinstance(target, str) or not target.startswith('https://'):
            raise ValueError
        parts = urlsplit(target)
        if (parts.fragment or parts.port not in (None, 443) or
                not parts.path.lower().endswith(('.mp4', '.webm', '.mov', '.mkv')) or
                not host_matches(parts.hostname, CLOUD_HOSTS) or validate(target, entry=True) != target):
            raise ValueError
    except ValueError:
        raise ValueError('The creator file needs a direct HTTPS video URL on an explicitly approved host.') from None
    return target


def download(data,send):
    if not isinstance(data,dict):
        raise ValueError('Expected a video link and quality.')
    url=data.get('url')
    if url is None:
        raise ValueError('Video URL is required.')
    local = {'sample':('sample.mp4','ReelDrop sample',360,3),
             'afterglow':('sunset.mp4','Afterglow',540,8)}.get(url) if isinstance(url,str) else None
    if not local: data['url']=validate(url, entry=True)
    if data.get('quality') not in ('best','1080','720','480'): raise ValueError('Choose a valid quality.')
    output_format = data.get('format','mp4')
    if not isinstance(output_format,str) or output_format not in VIDEO_FORMATS:
        raise ValueError('Choose a valid video format.')
    data['format'] = output_format
    data.pop('_selected',None)
    if data.get('source'):
        if not isinstance(data['source'],str):
            raise ValueError('Invalid selection.')
        with lock:
            entry=choices.get(data['source'])
        if not entry or entry[0]<=time.monotonic() or entry[1]!=data['url']:
            raise ValueError('Selection expired. Scan the page again.')
        data['_selected']=entry[2]
        data['url']=validate(entry[2]['url'])
        data['scan']=False
    original = None if local or data.get('source') else creator_original(data['url'])
    if original:
        data = dict(data, url=original, scan=False)
        send(dict(status='Using the creator-provided original file.'))
    key = details_key(data)
    preview = data.get('preview') is True
    metadata = None
    if preview and not data.get('scan'):
        cached = cached_details(key)
        if cached:
            send(dict(info=cached))
            return
    if preview and local:
        filename,title,height,duration=local
        send(dict(info=dict(title=title,duration=duration,heights=[height],height=height,
                            size=(ROOT/filename).stat().st_size,ext='mp4',output_format=output_format,silent=url=='afterglow')))
        return
    check_space()
    if CLOUD:
        with lock:
            if len(files) >= 3:
                raise ValueError('Too many unclaimed files. Wait for them to expire or save them first.')
    directory=Path(tempfile.mkdtemp(prefix='ReelDrop-'))
    saved=False
    deadline=time.monotonic()+(CLOUD_TIMEOUT if CLOUD else 1800)
    try:
        send(dict(status='Finding video…'))
        if local:
            filename,title,_,_=local
            shutil.copyfile(ROOT/filename,directory/'clip.mp4')
        else:
            with (directory/'errors.log').open('wb') as err:
                worker_options = {}
                if CLOUD:
                    worker_options['env'] = {k:v for k,v in os.environ.items() if k != 'REELDROP_ACCESS_KEY'}
                    if sys.platform.startswith('linux'): worker_options['start_new_session'] = True
                with subprocess.Popen([sys.executable,'-X','utf8','-u',str(ROOT/'app.py'),'worker'],cwd=directory,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=err,**worker_options) as proc:
                    timer=threading.Timer(CLOUD_TIMEOUT if CLOUD else 1800,stop_worker,args=(proc,))
                    timer.start()
                    try:
                        proc.stdin.write(json.dumps(data).encode())
                        proc.stdin.close()
                        for line in proc.stdout:
                            try: update=json.loads(line)
                            except ValueError: continue
                            if 'sources' in update:
                                send(dict(choices=list_sources(data['url'],update['sources'])))
                                return
                            if original and ('info' in update or 'metadata' in update):
                                record = update.get('info') or update.get('metadata')
                                record['platform'] = 'Creator original'
                            if 'metadata' in update:
                                metadata = update['metadata']
                                continue
                            if 'info' in update:
                                update['info']['output_format'] = output_format
                            if preview and 'info' in update and not update['info'].get('partial'):
                                remember_details(key, update['info'])
                            send(update)
                        proc.wait()
                    finally:
                        timer.cancel()
                        if proc.poll() is None: stop_worker(proc)
            if proc.returncode:
                raw=(directory/'errors.log').read_text(encoding='utf8',errors='replace')
                detail=worker_error_detail(raw, proc.returncode)
                if CLOUD:
                    print('ReelDrop worker: '+detail,file=sys.stderr,flush=True)
                log=detail.lower()
                if original:
                    raise ValueError('The creator file could not be downloaded. Check the file link, size and access permissions.')
                issue = youtube_issue(log) if youtube_id(data['url']) else None
                if issue:
                    send({'error': issue[1], 'code': issue[0]})
                    return
                if 'winerror 10013' in log: raise ValueError('Windows blocked the outbound connection (10013). If using a restricted preview, launch Start.cmd from File Explorer on your PC and retry.')
                if 'private network' in log: raise ValueError('Only public links are supported.')
                if 'format is not available' in log: raise ValueError('This resolution is unavailable. Try Best available.')
                if 'no module named' in log: raise ValueError('Install yt-dlp using the setup instructions.')
                if 'linkedin did not expose a public video source' in log:
                    raise ValueError('LinkedIn did not expose a public video source for this post. Check that it contains a video and is playable without signing in.')
                for key, reason in [
                    ('unsupported url','No public video found. Try Scan page or paste a direct video link.'),
                    ('http error 403','The source refused access (403). Check that the video is publicly accessible.'),
                    ('http error 404','Video not found (404). Check the link.'),
                    ('http error 429','Too many requests (429). Wait before retrying.'),
                    ('certificate_verify_failed','Certificate verification failed. Check the PC clock and trusted certificates.'),
                    ('getaddrinfo failed','Could not resolve the site address. Check the domain and DNS.'),
                    ('timed out','The source timed out. Retry later.'),
                    ('drm protected','DRM-protected videos are unsupported.'),
                    ('challenge solving failed','Video extraction failed. Update yt-dlp and its default dependencies.'),
                    ('no space left','Not enough temporary disk space.'),
                ]:
                    if key in log: raise ValueError(reason)
                if re.search(r'\b(?:sign in|log in|login required|login is required|requires login)\b', log):
                    if CLOUD:
                        raise ValueError('The source requires sign-in or verification for cloud requests, even if the video is public. ReelDrop cannot bypass this. Try an authorized direct video link or download from the source itself.')
                    if preview:
                        raise ValueError('The site requested verification for video details. If Download video works, check details again afterwards.')
                    raise ValueError('This site requires sign-in or verification. Try a public video.')
                raise ValueError(('Video details unavailable: ' if preview else 'Download failed: ')+detail)
            if data.get('preview') is True:
                return
            title=(directory/'title.txt').read_text(encoding='utf8')
        path=next((f for f in directory.glob('clip.*') if f.name.count('.')==1
                   and f.suffix.lower() not in ('.part','.ytdl','.tmp') and f.is_file()),None)
        if not path: raise ValueError('No supported video found at this link.')
        if CLOUD and path.stat().st_size > CLOUD_MAX_BYTES:
            raise ValueError('Cloud file limit is 50 MB.')
        path, extension=convert_video(path,output_format,send,deadline)
        if metadata:
            remember_details(key, dict(metadata, size=path.stat().st_size, ext=extension.lstrip('.'),output_format=output_format))
        token=secrets.token_hex(20)
        name=''.join(c for c in title if c.isalnum() or c in ' -_')[:100].strip() or 'Video'
        name+=extension
        expiry=threading.Timer(CLOUD_EXPIRY if CLOUD else 1800,cleanup,args=(token,))
        expiry.daemon=True
        with lock: files[token]=(path,name,expiry)
        expiry.start()
        saved=True
        send(dict(file='/file/'+token,name=name,size=path.stat().st_size))
    finally:
        if not saved: remove_temp(directory)

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def setup(self):
        super().setup()
        if CLOUD: self.connection.settimeout(30)
    def end_headers(self):
        if CLOUD:
            if self.headers.get('Origin') == CLOUD_ORIGIN:
                self.send_header('Access-Control-Allow-Origin', CLOUD_ORIGIN)
                self.send_header('Access-Control-Allow-Credentials', 'true')
                self.send_header('Vary','Origin')
            if self.path in ('/session','/session/logout'):
                self.send_header('Cache-Control','no-store')
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('X-Content-Type-Options','nosniff')
        super().end_headers()

    def matching_host(self):
        return self.headers.get('Host','').lower() == HOST

    def session_token(self):
        return session_from_cookie(self.headers.get('Cookie',''))

    def session_response(self, cookie=None):
        self.send_response(204)
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.end_headers()

    def do_OPTIONS(self):
        if not CLOUD or self.path not in ('/prepare','/session','/session/logout') or not self.matching_host() or self.headers.get('Origin') != CLOUD_ORIGIN or self.headers.get('Access-Control-Request-Method') != 'POST':
            return self.send_error(403)
        self.send_response(204)
        self.send_header('Access-Control-Allow-Methods','POST')
        self.send_header('Access-Control-Allow-Headers','Authorization, Content-Type')
        self.send_header('Access-Control-Max-Age','600')
        self.end_headers()

    def do_GET(self):
        if CLOUD and self.path == '/health':
            self.send_response(200)
            self.send_header('Content-Type','text/plain')
            self.send_header('Content-Length','2')
            self.end_headers()
            self.wfile.write(b'OK')
            return
        if not self.matching_host(): return self.send_error(403)
        if CLOUD and self.path == '/session':
            if self.headers.get('Origin') != CLOUD_ORIGIN:
                return self.send_error(403)
            try:
                if valid_session(self.session_token()):
                    return self.session_response()
            except (OSError, sqlite3.Error):
                return self.send_error(503, 'Session service unavailable.')
            return self.send_error(401, 'Session expired or missing.')
        if CLOUD and not re.fullmatch(r'/file/[a-f0-9]{40}', self.path): return self.send_error(404)
        if self.path in LOCAL_ASSETS:
            filename, mime = LOCAL_ASSETS[self.path]
            try:
                self.send_file(ROOT / filename, None, mime)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            return
        elif self.path in ('/sunset.mp4','/sunset.webp'):
            return self.serve_demo(ROOT/self.path[1:])
        elif self.path.startswith('/file/'):
            # Claim once before opening the file. Expiry cannot remove an active transfer.
            with lock: item=files.pop(self.path[6:],None)
            if not item: return self.send_error(410,'File expired. Prepare it again.')
            path,name,expiry=item
            expiry.cancel()
        else: return self.send_error(404)
        try:
            self.send_file(path,name)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            remove_temp(path.parent)

    def serve_demo(self,path):
        size=path.stat().st_size
        start,end=0,size-1
        requested=self.headers.get('Range')
        if requested:
            match=re.fullmatch(r'bytes=(\d{0,16})-(\d{0,16})', requested)
            if match and any(match.groups()):
                first,last=match.groups()
                if first:
                    start=int(first)
                    if last: end=min(end,int(last))
                else:
                    start=max(0,size-int(last))
            else:
                start=size
            if start>end:
                self.send_response(416)
                self.send_header('Content-Range',f'bytes */{size}')
                self.end_headers()
                return
        self.send_response(206 if requested else 200)
        self.send_header('Content-Type','video/mp4' if path.suffix=='.mp4' else 'image/webp')
        self.send_header('Cache-Control','private, max-age=3600')
        self.send_header('Accept-Ranges','bytes')
        if requested:
            self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
        self.send_header('Content-Length',str(end-start+1))
        self.end_headers()
        with path.open('rb') as stream:
            stream.seek(start)
            try:
                remaining = end - start + 1
                while remaining:
                    chunk = stream.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
                pass

    def send_file(self, path, name, mime='application/octet-stream'):
        with path.open('rb') as stream:
            self.send_response(200)
            self.send_header('Content-Type', mime if name else mime + '; charset=utf-8')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            if not name:
                self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
            if name: self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+quote(name))
            self.send_header('Content-Length',str(path.stat().st_size))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Frame-Options','DENY')
            self.end_headers()
            shutil.copyfileobj(stream,self.wfile)
            self.wfile.flush()
    def do_POST(self):
        if self.path not in (('/prepare','/session','/session/logout') if CLOUD else ('/prepare',)) or not self.matching_host() or self.headers.get('Origin')!=(CLOUD_ORIGIN if CLOUD else URL) or self.headers.get('Content-Type')!='application/json': return self.send_error(403)
        try:
            length=int(self.headers.get('Content-Length','0'))
        except ValueError:
            return self.send_error(400)
        if not 0<length<16000: return self.send_error(400)
        if CLOUD:
            supplied = self.headers.get('Authorization','')
            try:
                if self.path in ('/session','/session/logout'):
                    if length > 512: return self.send_error(400)
                    try: payload = json.loads(self.rfile.read(length))
                    except (ValueError, UnicodeError): return self.send_error(400)
                    if not isinstance(payload,dict): return self.send_error(400)
                    if self.path == '/session/logout':
                        revoke_session(self.session_token())
                        return self.session_response(session_cookie(None, clear=True))
                    if not auth_limit(): return self.send_error(429, 'Too many sign-in attempts. Wait a minute.')
                    if not valid_key(supplied): return self.send_error(401, 'Valid access key required.')
                    remember = payload.get('remember') is True
                    token = issue_session(remember, self.session_token())
                    return self.session_response(session_cookie(token, remember))
                # Keep key-based API requests compatible with older deployments.
                if not valid_key(supplied) and not valid_session(self.session_token()):
                    return self.send_error(401, 'Valid access key or session required.')
            except (OSError, sqlite3.Error):
                return self.send_error(503, 'Session service unavailable.')
            if not cloud_limit(): return self.send_error(429, 'Too many requests. Wait a minute.')
        self.send_response(200)
        self.send_header('Content-Type','application/x-ndjson')
        self.send_header('Cache-Control','no-store')
        if CLOUD: self.send_header('X-Accel-Buffering','no')
        self.end_headers()
        def send(obj):
            self.wfile.write(json.dumps(obj).encode()+b'\n')
            self.wfile.flush()
        if not slots.acquire(False): return send(dict(error='A download is already running. Please wait.' if CLOUD else 'Two downloads are running. Please wait.'))
        try: download(json.loads(self.rfile.read(length)),send)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError): pass
        except json.JSONDecodeError: send(dict(error='Invalid request data.'))
        except ValueError as e: send(dict(error=str(e)))
        except Exception: send(dict(error='Processing failed. Check FFmpeg and available disk space.'))
        finally: slots.release()

if __name__=='__main__':
    if 'worker' in sys.argv:
        try:
            worker()
        except Exception as error:
            # Some yt-dlp failures report only an empty ERROR: line. Preserve
            # the exception type and any underlying cause for the parent.
            cause = error.__cause__ or error.__context__
            if cause is None and isinstance(getattr(error,'exc_info',None),tuple):
                cause = error.exc_info[1]
            if cause is not None and cause is not error:
                print('REELDROP_WORKER_EXCEPTION: '+type(cause).__name__+': '+str(cause),file=sys.stderr,flush=True)
            print('REELDROP_WORKER_EXCEPTION: '+type(error).__name__+': '+str(error),file=sys.stderr,flush=True)
            raise SystemExit(1)
    else:
        if CLOUD: verify_cloud_config()
        server=ThreadingHTTPServer(('0.0.0.0' if CLOUD else '127.0.0.1',PORT),Handler)
        print('ReelDrop running at',URL,'— press Ctrl+C to stop.')
        if '--open' in sys.argv and not CLOUD: webbrowser.open(URL)
        try: server.serve_forever()
        except KeyboardInterrupt: pass
        finally:
            server.server_close()
            for token in list(files): cleanup(token)



