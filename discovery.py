"""Bounded discovery of public media on generic pages."""
import base64
import json
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, unquote, urldefrag

MEDIA = re.compile(r'\.(?:mp4|m4v|mov|webm|mkv|avi|ogv|m3u8|mpd|ts)(?:[?#]|$)', re.I)
MAX_PAGE = 2 * 1024 * 1024
MAX_SOURCES = 20


def platform(url):
    from yt_dlp.extractor import gen_extractor_classes
    return next((ie.ie_key() for ie in gen_extractor_classes() if ie.suitable(url)), 'Generic')


def label(url):
    path = urlsplit(url).path.lower()
    if path.endswith('.m3u8'):
        return 'HLS'
    if path.endswith('.mpd'):
        return 'DASH'
    if MEDIA.search(path):
        return path.rsplit('.', 1)[-1].upper()
    return urlsplit(url).hostname or 'Video'


class LinkedInVideoPage(HTMLParser):
    """Read explicit public video metadata, without executing post scripts."""

    def __init__(self):
        super().__init__()
        self.sources = []
        self.title = ''
        self.in_video = False
        self.json_ld = False
        self.json_parts = []

    def add(self, src, mime=''):
        if isinstance(src, str) and 0 < len(src) <= 8192 and len(self.sources) < 100:
            self.sources.append((src, str(mime or '').lower()))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'meta':
            name = (a.get('property') or a.get('name') or '').lower()
            if name == 'og:title':
                self.title = (a.get('content') or '')[:120]
            elif name in ('og:video', 'og:video:url', 'og:video:secure_url', 'twitter:player:stream'):
                self.add(a.get('content'))
        if tag == 'video':
            self.in_video = True
        media_element = tag == 'video' or (tag == 'source' and self.in_video)
        if media_element:
            for key in ('src', 'data-src'):
                self.add(a.get(key), a.get('type'))
        self.add(a.get('data-video-src'), a.get('type'))
        for key in ('data-sources', 'data-video-sources'):
            try:
                rows = json.loads(a.get(key) or '[]')
            except (ValueError, RecursionError):
                continue
            if isinstance(rows, list):
                for row in rows[:100]:
                    if not isinstance(row, dict):
                        continue
                    mime = str(row.get('type') or '').lower()
                    if media_element or key == 'data-video-sources' or mime.startswith('video/') or 'mpegurl' in mime or 'dash' in mime:
                        self.add(row.get('src') or row.get('url'), mime)
        if tag == 'script' and (a.get('type') or '').lower().split(';')[0].strip() == 'application/ld+json':
            self.json_ld = True
            self.json_parts = []

    def handle_data(self, text):
        if self.json_ld:
            self.json_parts.append(text)

    def handle_endtag(self, tag):
        if tag == 'video':
            self.in_video = False
        if tag == 'script' and self.json_ld:
            self.json_ld = False
            try:
                pending = [json.loads(''.join(self.json_parts))]
            except (ValueError, RecursionError):
                return
            # Bounded walk of structured data; arbitrary script URLs are ignored.
            for _ in range(200):
                if not pending:
                    break
                node = pending.pop()
                if isinstance(node, list):
                    pending.extend(node[:100])
                elif isinstance(node, dict):
                    types = node.get('@type', [])
                    if types == 'VideoObject' or (isinstance(types, list) and 'VideoObject' in types):
                        self.add(node.get('contentUrl'), node.get('encodingFormat'))
                        if not self.title and isinstance(node.get('name'), str):
                            self.title = node['name'][:120]
                    for key in ('@graph', 'video', 'mainEntity', 'associatedMedia', 'subjectOf'):
                        if key in node:
                            pending.append(node[key])
            self.json_parts = []


def linkedin_video_sources(dl, url, validate):
    """Fallback only to media shown by the accessible LinkedIn post itself."""
    from yt_dlp.extractor.linkedin import LinkedInIE
    from yt_dlp.networking.exceptions import RequestError
    try:
        with dl.urlopen(url) as response:
            base = validate(response.url, entry=True)
            if not LinkedInIE.suitable(base) or 'html' not in response.headers.get('Content-Type','').lower():
                return []
            html = response.read(MAX_PAGE).decode('utf8','replace')
    except (RequestError, OSError, ValueError):
        return []
    page = LinkedInVideoPage()
    page.feed(html)
    page.close()
    found = []
    seen = set()
    for src, mime in page.sources:
        try:
            target = validate(urljoin(base, src.strip()))
            parts = urlsplit(target)
            host = parts.hostname or ''
            if parts.scheme != 'https' or not (host == 'licdn.com' or host.endswith('.licdn.com')):
                continue
        except (ValueError, TypeError):
            continue
        if target in seen or (mime and not (mime.startswith('video/') or 'mpegurl' in mime or 'dash' in mime)):
            continue
        seen.add(target)
        kind = 'HLS' if 'mpegurl' in mime else 'DASH' if 'dash' in mime else label(target)
        if kind == host:
            kind = 'Video'
        found.append(dict(url=target, page=base, title=page.title or 'LinkedIn video', kind=kind, poster=None))
        if len(found) >= MAX_SOURCES:
            break
    return found


# Only explicit media actions are eligible. Never crawl menus, ads or unrelated links.
ACTION = re.compile(r'\b(?:download(?:s)?|watch(?: now| online)?|play video|direct|mirror|file link|stream now|(?:360|480|720|1080|1440|2160)p|4k)\b', re.I)
IGNORE = re.compile(r'\b(?:sponsored|advertisement|casino|premium|subscribe|login|logout|install|apk|extension|register|sign in|payment|purchase|torrent|zip|contact|telegram|request|how to|tutorial)\b',re.I)


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.items = []
        self.video = None
        self.base = None
        self.in_script = False
        self.links = 0
        self.routes = []
        self.anchor = None
        self.generate = False
        self.players = 0
        self.title = False
        self.name = ''

    def add(self, src, title='', poster=''):
        if src and len(self.items) < 200:
            self.items.append((src, title, poster))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag=='a':
            self.anchor=None
            if a.get('href'):
                self.links += 1
                if 'sponsored' not in (a.get('rel') or '').lower() and len(self.routes)<150:
                    self.anchor=[a['href'],a.get('aria-label') or a.get('title') or '']
                    self.routes.append(self.anchor)
        if tag=='img' and self.anchor:
            self.anchor[1]+=' '+(a.get('alt') or a.get('title') or '')
        if tag=='button' and a.get('data-href'):
            self.anchor=[a['data-href'],a.get('aria-label') or '']
            self.routes.append(self.anchor)
        if tag in ('video','iframe','embed'):
            self.players += 1
        src = next((a.get(k) for k in ('data-src','data-video-src','data-lazy-src','src') if a.get(k)), '')
        title = a.get('title') or a.get('aria-label') or ''
        if tag == 'base' and not self.base:
            self.base = a.get('href')
        elif tag == 'title':
            self.title = True
        elif tag == 'video':
            self.video = (title, a.get('poster'))
            self.add(src, *self.video)
        elif tag == 'source' and self.video is not None:
            self.add(src, *self.video)
        elif tag == 'meta' and (a.get('property') or a.get('name') or a.get('itemprop') or '').lower() in (
                'og:video','og:video:url','og:video:secure_url','twitter:player:stream','contenturl','embedurl'):
            self.add(a.get('content'))
        elif tag == 'a' and ('download' in a or MEDIA.search(a.get('href') or '')):
            self.add(a.get('href'), title)
        elif tag == 'iframe' and (MEDIA.search(src) or re.search(r'(?:player|embed|video|youtu\.be)', src, re.I)):
            self.add(src, title)
        elif tag == 'script':
            self.in_script = True
        for key in ('data-video','data-mp4','data-hls','data-dash'):
            self.add(a.get(key), title)

    def handle_data(self, text):
        if self.anchor and not self.in_script and len(self.anchor[1])<240:
            self.anchor[1]+=' '+text[:240]
        if not self.in_script and re.search(r'\bgenerate (?:a )?(?:secure )?download link\b',text,re.I):
            self.generate=True
        if self.title:
            self.name = text.strip()[:120]
        if self.in_script:
            # JSON-LD, player config and literal JS assignments. Never evaluate these in Python.
            text = text.replace(r'\/','/').replace(r'\u0026','&')
            # Resolve simple literal concatenations without executing any remote code.
            literal = r"""["']([^'"\s<>]{1,2048})["']"""
            pair = re.compile(r"""(?:src|file|videoUrl)\s*[:=]\s*""" + literal + r"\s*\+\s*" + literal, re.I)
            for match in pair.finditer(text):
                combined = match[1]+match[2]
                if MEDIA.search(combined):
                    self.add(combined)
            for m in re.finditer(r"""(?i)(?:["']?(contentUrl|embedUrl|file|src|url|manifest|hls|dash|videoUrl)["']?\s*[:=]\s*)["']([^'"\s<>]{1,8192})["']""", text):
                if MEDIA.search(m[2]) or m[1].lower() in ('contenturl','embedurl','videourl'):
                    self.add(m[2])

    def handle_endtag(self, tag):
        if tag in ('a','button'):
            self.anchor=None
        if tag == 'video':
            self.video = None
        elif tag == 'title':
            self.title = False
        elif tag == 'script':
            self.in_script = False


def candidates(page, base, validate):
    seen = {base}
    for src, title, poster in page.items:
        try:
            url = validate(urljoin(urljoin(base, page.base or ''), src.strip()))
            parts = urlsplit(url)
            if url in seen or parts.hostname in ('localhost', 'localhost.localdomain'):
                continue
        except (ValueError, TypeError):
            continue
        seen.add(url)
        short = unquote(parts.path.rsplit('/',1)[-1])[:90]
        yield dict(url=url, page=base, title=(title or short or page.name or 'Video')[:120],
                   kind=label(url), poster=urljoin(base,poster) if poster else None)
        if len(seen) > MAX_SOURCES:
            break


def linked_pages(page, base, validate):
    seen={urldefrag(base).url}
    def priority(pair):
        title=pair[1].strip().lower()
        if re.match(r'^direct\s*\[',title):
            return 0
        return 1 if title.startswith('direct') else 2
    for href, raw in sorted(page.routes,key=priority):
        title=' '.join(raw.split())[:120]
        if re.search(r'(?i)torrent|magnet:|download\s*\[t\]', href+' '+title):
            continue
        if not ACTION.search(title) or IGNORE.search(title) or not href or href.startswith('#'):
            continue
        try:
            link=validate(urldefrag(urljoin(urljoin(base,page.base or ''),href)).url)
            dest=urlsplit(link)
        except (TypeError,ValueError):
            continue
        if re.search(r'/(category|tag|author|page|search|genre|archive)/',dest.path,re.I):
            continue
        if not re.search(r'download|watch|direct|mirror|stream now|play video',title,re.I) and not re.match(r'^(?:hd |full hd )?(?:360|480|720|1080|1440|2160)p|^4k',title,re.I):
            continue
        if link in seen or dest.hostname in ('localhost','localhost.localdomain') or re.search(
                r'(?i)(?:\.(?:exe|msi|zip|apk|rar|pdf|jpg|png|js)$|/(?:logout|delete|remove|buy|checkout|subscribe)(?:/|$))',dest.path):
            continue
        seen.add(link)
        yield link,title
        if len(seen)>6:
            break


def host_result(base, diagnostic, validate):
    """Keep only a same-origin HTTPS page actually reached via the visible action."""
    target=diagnostic.get('optionsPage')
    if not target or not base.startswith('https://'):
        return None
    try:
        target=validate(target)
        if urlsplit(target)[:2]==urlsplit(base)[:2] and target!=base:
            return target
    except ValueError:
        pass
    return None


def inspect_page(dl, url, validate, render=False, report=None, *, _state=None, _depth=0, _label=''):
    """Follow explicit public video links with a shared page and renderer budget."""
    state=_state if _state is not None else dict(visited=set(),renders=2,issues=[],count=0,hosts=[])
    if url in state['visited'] or state['count']>=7 or _depth>3:
        return []
    state['visited'].add(url)
    state['count']+=1
    from yt_dlp.networking.exceptions import RequestError
    try:
        with dl.urlopen(url) as response:
            mime=response.headers.get('Content-Type','').split(';')[0].lower()
            base=validate(response.url)
            if base!=url and base in state['visited']:
                return []
            state['visited'].add(base)
            if 'html' not in mime:
                if _depth and (mime.startswith('video/') or mime in ('application/vnd.apple.mpegurl',
                        'application/x-mpegurl','application/dash+xml') or
                        (mime=='application/octet-stream' and MEDIA.search(response.headers.get('Content-Disposition','').strip('"')))):
                    return [dict(url=base,page=base,title=_label,kind=label(base),poster=None)]
                return []
            html = response.read(MAX_PAGE).decode('utf8','replace')
    except (RequestError, OSError, ValueError):
        return []
    page = Page()
    page.feed(html)
    page.close()
    routes=list(linked_pages(page,base,validate))
    found=list(candidates(page,base,validate))
    diagnostic={}
    if render and state['renders'] and (not routes or page.generate) and (not found or not _depth):
        state['renders']-=1
        diagnostic['state']='timeout'
        for src in rendered_sources(dl,base,html,validate,diagnostic):
            page.add(src)
        found=list(candidates(page,base,validate))
        if not found and diagnostic.get('destination'):
            # Some file hosts return extensionless links. Check headers, not the file body.
            from yt_dlp.networking import Request
            try:
                dest=validate(diagnostic['destination'])
                with dl.urlopen(Request(dest, method='HEAD')) as res:
                    if res.headers.get('Content-Type','').lower().startswith('video/'):
                        found=[dict(url=dest,page=base,kind='Video',title=_label or 'Direct video',poster=None)]
            except (RequestError, OSError, ValueError):
                pass
        for row in diagnostic.get('routes',[]):
            if isinstance(row,list) and len(row)==2:
                page.routes.append(row)
        routes=list(linked_pages(page,base,validate))
    if not found and _depth<3:
        seen=set()
        for link,title in routes:
            if link in state['visited'] or state['count']>=7:
                continue
            if state['renders']==0 and 'manual' in state['issues']:
                if urlsplit(link).hostname in {urlsplit(item['url']).hostname for item in state['hosts']}:
                    state['hosts'].append(dict(url=link,title=title,generated=False))
                continue
            if report:
                report(status='Checking linked video page on '+urlsplit(link).hostname)
            children=inspect_page(dl,link,validate,render,report,_state=state,_depth=_depth+1,_label=title)
            for child in children:
                if child['url'] in seen:
                    continue
                seen.add(child['url'])
                if title not in child['title']:
                    child['title']=(title+' / '+child['title'])[:120]
                found.append(child)
            if len(found)>=MAX_SOURCES:
                break
        found=found[:MAX_SOURCES]
    if not found:
        if diagnostic.get('manualLink') or page.generate:
            state['issues'].append('manual')
            options_url=host_result(base,diagnostic,validate)
            if options_url or (base.startswith('https://') and not urlsplit(base).query and not urlsplit(base).fragment):
                state['hosts'].append(dict(url=options_url or base,title=_label or 'File page',
                                           generated=bool(options_url)))
            if report and diagnostic:
                report(status='Checking host response.',generation={k:diagnostic[k] for k in
                       ('clicked','needsSubmission','waiting','verification','direct') if k in diagnostic})
        if diagnostic and diagnostic.get('state')!='rendered':
            state['issues'].append('incomplete')
    if report and not _depth and not found:
        scan = dict(players=page.players, links=page.links)
        if state['count']>1:
            scan['checked']=state['count']-1
        if diagnostic or state['issues']:
            scan['rendered']='incomplete' not in state['issues']
            scan['manualLink']='manual' in state['issues']
        if state['hosts']:
            scan['hostPages']=state['hosts']
        report(pageScan=scan, status=f'Checked {state["count"]} page(s). No direct video source found.')
    return found


def rendered_sources(dl, base, html, validate, diagnostic=None):
    """Browser has no direct network. Broker limited public GETs through the guarded downloader."""
    from yt_dlp.networking.exceptions import RequestError
    helper = Path(__file__).with_name('render.cjs')
    budget = 20 * 1024 * 1024
    try:
        with subprocess.Popen(['node',str(helper)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, encoding='utf8') as proc:
            timer = threading.Timer(51, proc.kill)
            timer.start()
            try:
                def reply(message):
                    proc.stdin.write(json.dumps(message)+'\n')
                    proc.stdin.flush()
                lock = threading.Lock()
                def fetch(event):
                    nonlocal budget
                    payload = {}
                    try:
                        target = validate(event['url'])
                        if urlsplit(target)[:2] == urlsplit(base)[:2]:
                            with lock:
                                limit = min(MAX_PAGE,budget)
                                budget -= limit
                            content = b''
                            try:
                                if limit:
                                    with dl.urlopen(target) as resp:
                                        mime=resp.headers.get('Content-Type','text/plain')
                                        if event.get('navigation') and mime.lower().startswith('video/'):
                                            payload=dict(media=True)
                                        elif urlsplit(resp.url)[:2]==urlsplit(base)[:2]:
                                            content = resp.read(limit)
                                            payload = dict(body=base64.b64encode(content).decode(),mime=mime)
                            finally:
                                with lock:
                                    budget += limit-len(content)
                    except (RequestError, OSError, ValueError):
                        pass
                    with lock:
                        if proc.poll() is None:
                            try:
                                reply(dict(id=event['id'], **payload))
                            except OSError:
                                pass

                reply(dict(base=base,html=html))
                with ThreadPoolExecutor(max_workers=5) as pool:
                    for line in proc.stdout:
                        event = json.loads(line)
                        if 'sources' in event:
                            if diagnostic is not None:
                                diagnostic.update(event.get('diagnostic',{}))
                            try: proc.wait(timeout=4)
                            except subprocess.TimeoutExpired: proc.kill()
                            return event['sources'][:MAX_SOURCES]
                        if diagnostic is not None:
                            diagnostic['count']=event['id']
                        pool.submit(fetch,event)
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()
            if diagnostic is not None:
                diagnostic['exit']=proc.returncode
    except (ValueError,OSError) as error:
        if diagnostic is not None:
            diagnostic['state']=type(error).__name__
    return []
