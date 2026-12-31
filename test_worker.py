import os,sys,tempfile,io,json,threading,app
from http.server import SimpleHTTPRequestHandler
from functools import partial
from unittest.mock import patch
s=app.ThreadingHTTPServer(('127.0.0.1',0),partial(SimpleHTTPRequestHandler,directory=str(app.ROOT)))
threading.Thread(target=s.serve_forever,daemon=True).start()
with tempfile.TemporaryDirectory() as temp:
 os.chdir(temp)
 try:
  for q in ['best','720','480','1080']:
   data=json.dumps(dict(url=f'http://127.0.0.1:{s.server_port}/sample.mp4',quality=q))
   if q=='best':
    preview=json.loads(data)
    preview['preview']=True
    output=io.StringIO()
    with patch.object(app,'guard_network'),patch.object(sys,'stdin',io.StringIO(json.dumps(preview))),patch.object(sys,'stdout',output):
     app.worker()
    assert json.loads(output.getvalue())['info']['title']
    assert not app.Path('clip.mp4').exists()
    print('PASS details without media download')
   output=io.StringIO()
   with patch.object(app,'guard_network'),patch.object(sys,'stdin',io.StringIO(data)),patch.object(sys,'stdout',output):
    app.worker()
   metadata=next(row['metadata'] for row in map(json.loads,output.getvalue().splitlines()) if 'metadata' in row)
   assert metadata['title']
   p=app.Path('clip.mp4')
   assert p.read_bytes()==(app.ROOT/'sample.mp4').read_bytes()
   p.unlink()
   print('PASS',q)
 finally: os.chdir(app.ROOT)
s.shutdown()

for payload, expected in [
    ({'quality':'best'}, 'Video URL is required'),
    ({'url':'sample'}, 'Choose a valid quality'),
    ({'url':'https://example.com/file test.mp4','quality':'720'}, 'spaces'),
    ({'url':'https://a.com https://b.com','quality':'best'}, 'one public'),
]:
    try:
        app.download(payload,print)
    except ValueError as exc:
        assert expected in str(exc), exc
    else:
        raise AssertionError(payload)
print('PASS validation')
with patch.object(app.shutil,'disk_usage') as disk:
    disk.return_value.free=1024
    try:
        app.check_space()
    except ValueError as exc:
        assert 'disk space' in str(exc)
    else:
        raise AssertionError('Low disk space accepted')
print('PASS low space')
import http.client
server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
threading.Thread(target=server.serve_forever,daemon=True).start()
def request(path, data=None, status=200):
    conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
    try:
        headers={'Host':app.HOST,'Origin':app.URL,'Content-Type':'application/json'}
        conn.request('POST' if data else 'GET',path,json.dumps(data) if data else None,headers)
        response=conn.getresponse()
        assert response.status==status, response.status
        return response.read()
    finally:
        conn.close()
try:
    assert b'Video details' in request('/')
    for asset in ('style.css', 'reeldrop.js'):
        assert request('/'+asset) == (app.ROOT/asset).read_bytes()
    request('/app.py', status=404)
    request('/../app.py', status=404)
    clip=(app.ROOT/'sunset.mp4').read_bytes()
    assert request('/sunset.mp4')==clip
    assert request('/sunset.webp')[:4]==b'RIFF'
    for offset,status,expected in [('bytes=0-99',206,clip[:100]),('bytes=-20',206,clip[-20:]),('bytes=999999999-',416,b'')]:
        conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
        conn.request('GET','/sunset.mp4',headers={'Host':app.HOST,'Range':offset})
        response=conn.getresponse()
        assert response.status==status and response.read()==expected
        conn.close()
    demo={'url':'afterglow','quality':'best'}
    assert json.loads(request('/prepare',dict(demo,preview=True)))['info']['height']==540
    result=json.loads(request('/prepare',demo).splitlines()[-1])
    assert result['name']=='Afterglow.mp4'
    assert request(result['file'])==clip
    request(result['file'],status=410)
    print('PASS poster, demo playback, ranges, metadata and exact demo download')
    sample={'url':'sample','quality':'best'}
    assert json.loads(request('/prepare',dict(sample,preview=True)))['info']['height']==360
    link=json.loads(request('/prepare',sample).splitlines()[-1])['file']
    assert request(link)==(app.ROOT/'sample.mp4').read_bytes()
    request(link,status=410)
    print('PASS page, preview, transfer and single-use link')
finally:
    server.shutdown()
    server.server_close()
    for token in list(app.files):
        app.cleanup(token)

# Simulate a site that accepts the download but refuses a second lookup.
from unittest.mock import MagicMock
payload = dict(url='https://example.com/clip',quality='720')
def completed_worker(*args, cwd, **kwargs):
    (cwd/'clip.mp4').write_bytes((app.ROOT/'sample.mp4').read_bytes())
    (cwd/'title.txt').write_text('Demo')
    process = MagicMock()
    process.__enter__.return_value = process
    process.stdout = [json.dumps(dict(metadata=dict(title='Demo',heights=[720])))]
    process.returncode = 0
    return process

events = []
with patch.object(app.subprocess, 'Popen', side_effect=completed_worker), patch.object(app,'video_extension',return_value='.mp4'):
    app.download(payload,events.append)
token = events[-1]['file'].split('/')[-1]
app.files[token][2].cancel()
app.cleanup(token)
with patch.object(app.subprocess,'Popen',side_effect=AssertionError('Second site request')):
    app.download(dict(payload,preview=True),events.append)
assert events[-1]['info']['title']=='Demo'
assert events[-1]['info']['size']==(app.ROOT/'sample.mp4').stat().st_size
assert app.cached_details(app.details_key(dict(payload,quality='480'))) is None
with patch.object(app.time,'monotonic',return_value=app.time.monotonic()+601):
    assert app.cached_details(app.details_key(payload)) is None
print('PASS download then details, quality separation and expiry')

def failed_worker(*args, stderr, **kwargs):
    stderr.write(b'WARNING: login may help\nERROR: HTTP Error 429\n')
    process = MagicMock()
    process.__enter__.return_value = process
    process.stdout = []
    process.returncode = 1
    return process
with patch.object(app.subprocess,'Popen',side_effect=failed_worker):
    try:
        app.download(dict(payload,preview=True),events.append)
    except ValueError as error:
        assert '429' in str(error), error
    else:
        raise AssertionError('Missing source error')
print('PASS login warning does not hide the actual error')

short='https://youtu.be/-1234567890?si=test'
assert app.validate(short)=='https://www.youtube.com/watch?v=-1234567890'
client=MagicMock()
client.urlopen.return_value.__enter__.return_value.read.return_value=b'{"title":"Example","author_name":"Channel"}'
info=app.public_youtube_details(client,short)
assert info['partial'] and info['author']=='Channel' and info['heights']==[]
assert app.public_youtube_details(client,'https://example.com/watch?v=-1234567890') is None
client.urlopen.assert_called_once()
client.urlopen.side_effect=OSError()
assert app.public_youtube_details(client,short) is None
print('PASS short links, public details fallback and source failure')

link='https://example.com/article/'
for pasted in [link, '"'+link+'"', f'[{link}]({link})', f'"[{link}]({link})"']:
    assert app.validate(pasted)==link
try:
    app.validate('[https://example.org/](https://example.com/)')
except ValueError:
    pass
else:
    raise AssertionError('Mismatched link accepted')
print('PASS quoted links and Markdown')

# Exercise the real yt-dlp selector with synthetic metadata only.
from yt_dlp import YoutubeDL
with patch.object(app, 'CLOUD', True), YoutubeDL({'quiet':True}) as ydl:
    formats = [
        dict(format_id='small', height=360, filesize=5000000, protocol='https', vcodec='h264', acodec='aac', ext='mp4'),
        dict(format_id='large', height=720, filesize=60000000, protocol='https', vcodec='h264', acodec='aac', ext='mp4'),
        dict(format_id='blocked', height=720, filesize=10000000, protocol='rtmp', vcodec='h264', acodec='aac', ext='mp4'),
    ]
    for constraint in ['', '[height<=480]', '[height<=720]']:
        select = ydl.build_format_selector(app.video_format(constraint, youtube=True))
        assert [f['format_id'] for f in select({'formats':formats,'has_merged_format':True,'incomplete_formats':False})] == ['small']
print('PASS YouTube format size, protocol and quality limits')

def verification_worker(*args, stderr, **kwargs):
    proc = failed_worker(*args, stderr=stderr, **kwargs)
    stderr.write(b"ERROR: [youtube] Sign in to confirm you are not a bot.\n")
    return proc
events = []
with patch.object(app.subprocess,'Popen',side_effect=verification_worker):
    app.download(dict(url=short,quality='best'), events.append)
assert events[-1]['code']=='youtube_verification'
print('PASS YouTube verification handled without retrying')
for detail, code in [
    ('Sign in to confirm your age', 'youtube_age'),
    ('Private video. Sign in', 'youtube_private'),
    ('Sign in to confirm you are not a bot', 'youtube_verification'),
    ('Sign in required', 'youtube_login'),
    ('HTTP Error 429', 'youtube_rate_limit'),
    ('HTTP Error 403', 'youtube_forbidden'),
    ('Challenge solving failed', 'youtube_runtime'),
]:
    assert app.youtube_issue(detail)[0] == code
assert app.youtube_issue('Unknown error') is None
print('PASS distinct YouTube error categories')

# Prefer a regular audio track even if the source ranks immersive audio higher.
with patch.object(app, 'CLOUD', True), YoutubeDL({'quiet':True}) as ydl:
    select = ydl.build_format_selector(app.video_format('[height<=720]', youtube=True))
    video = dict(format_id='137', height=720, protocol='https', vcodec='avc1', acodec='none', ext='mp4', url='https://media.example/video')
    audio = dict(format_id='140', protocol='https', vcodec='none', acodec='mp4a.40.2', ext='m4a', url='https://media.example/audio')
    immersive = dict(audio, format_id='other', acodec='iamf')
    muxed = dict(video, format_id='18', acodec='aac', height=360)
    for tracks, expected in [([video,audio,immersive],'137+140'), ([muxed,video,immersive],'18'), ([video,immersive],'137+other'), ([video],'137')]:
        chosen = list(select(dict(formats=tracks, has_merged_format=muxed in tracks, incomplete_formats=False)))
        assert chosen[0]['format_id'] == expected, chosen
print('PASS YouTube audio compatibility and combined file fallback')

# A mapped upload must send only its approved original URL to the worker.
with tempfile.TemporaryDirectory() as tmp:
    mapping = app.Path(tmp)/'originals.json'
    direct = 'https://video.example.com/original.mp4'
    mapping.write_text(json.dumps({'-1234567890':direct}))
    worker = MagicMock()
    def capture(*args, **kwargs):
        proc = completed_worker(*args, **kwargs)
        proc.stdin.write = worker
        return proc
    events = []
    with patch.multiple(app, ORIGINALS=mapping, CLOUD_HOSTS=('video.example.com',)), patch.object(app.subprocess,'Popen',side_effect=capture), patch.object(app,'video_extension',return_value='.mp4'):
        app.download(dict(url=short,quality='best'),events.append)
    token=events[-1]['file'].split('/')[-1]
    try:
        assert json.loads(worker.call_args.args[0])['url']==direct
        path=app.files[token][0]
        assert path.read_bytes()==(app.ROOT/'sample.mp4').read_bytes()
    finally:
        app.files[token][2].cancel()
        app.cleanup(token)
    assert not path.exists()
print('PASS mapped creator file dispatch, sample content and cleanup')
