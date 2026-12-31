"""Local fixtures only. Run with python -B test_sources.py."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout, chdir
from functools import partial
from http.server import SimpleHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch
import app
import discovery


class Fixture(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class Sources(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root=Path(temp.name)
        shutil.copy(app.ROOT/'sample.mp4',root/'clip.mp4')
        for args in (['-f','hls','-hls_time','1','-hls_playlist_type','vod','video.m3u8'],
                     ['-f','dash','-seg_duration','1','video.mpd']):
            subprocess.run(['ffmpeg','-loglevel','error','-i','clip.mp4','-c','copy',*args],cwd=root,check=True)
        (root/'many.html').write_text("""<video title="First" src="clip.mp4"></video>
        <video title="Second"><source data-src="/video.m3u8"></video>
        <script type="application/ld+json">{"contentUrl":"video.mpd"}</script>
        <meta property="og:video" content="clip.mp4"><a href="javascript:void(0)">x</a>""")
        (root/'lazy.html').write_text('<title>Lazy</title><div data-video="/clip.mp4"></div>')
        (root/'script.html').write_text("""<script>player.src='/clip' + '.mp4'</script>""")
        (root/'dynamic.html').write_text("""<body><script>
            setTimeout(()=>{let v=document.createElement('video'); v.src=['/clip','mp4'].join('.');document.body.append(v)},200)
            </script></body>""")
        (root/'banner.html').write_text('<a href="/category/videos/">Movies 720p</a><a href="middle.html"><img alt="Download 720p"></a>')
        (root/'middle.html').write_text('<a href="banner.html">Download</a><a href="lazy.html">Direct link</a>')
        (root/'generate.html').write_text("""<button onclick="this.outerHTML=decodeURIComponent('%3Ca%20download%20href%3D%22%2Fclip.mp4%22%3EDownload%3C%2Fa%3E')">Generate Secure Download Link</button>""")
        server=app.ThreadingHTTPServer(('127.0.0.1',0),partial(Fixture,directory=str(root)))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        cls.base=f'http://127.0.0.1:{server.server_port}/'

    def setUp(self):
        # Only our ephemeral fixture may use a nonstandard port.
        validate=app.validate
        self.enterContext(patch.object(app,'validate',lambda url, *, entry=False: url if url.startswith(self.base) else validate(url, entry=entry)))

    def worker(self,path,**options):
        payload=dict(url=self.base+path,quality='best',**options)
        output=io.StringIO()
        with tempfile.TemporaryDirectory() as tmp,chdir(tmp),patch.object(app,'guard_network'), \
                patch.object(sys,'stdin',io.StringIO(json.dumps(payload))),redirect_stdout(output):
            app.worker()
            events=list(map(json.loads,output.getvalue().splitlines()))
            final=events[-1]
            if options.get('preview') or 'sources' in final:
                self.assertFalse(list(Path('.').glob('clip.*')))
            else:
                file=next(Path('.').glob('clip.*'))
                app.video_extension(file)
                tracks=subprocess.check_output(['ffprobe','-v','error','-show_entries','stream=codec_type',
                                                '-of','csv=p=0',str(file)]).decode()
                self.assertIn('video',tracks)
                self.assertIn('audio',tracks)
                self.assertTrue(any('metadata' in event for event in events))
            return final

    def test_hls(self):
        self.worker('video.m3u8')

    def test_dash(self):
        self.worker('video.mpd')

    def test_multi(self):
        found=self.worker('many.html')['sources']
        self.assertEqual([i['kind'] for i in found],['MP4','HLS','DASH'])
        options=app.list_sources(self.base+'many.html',found)
        self.assertNotIn('url',options[0])
        with self.assertRaisesRegex(ValueError,'expired'):
            app.download(dict(url=self.base+'unrelated',quality='best',source=options[0]['id']),print)
        selected=app.choices[options[2]['id']][2]
        self.worker('video.mpd',_selected=selected)

    def test_lazy(self):
        self.worker('lazy.html')
        self.assertIn('info',self.worker('lazy.html',preview=True))

    def test_literals(self):
        page=discovery.Page()
        page.feed("""<base href="/media/"><script>player({file:'film.m3u8'})</script>
        <iframe src="/embed/player"></iframe><video src="file:///x"></video>""")
        self.assertEqual([x['url'] for x in discovery.candidates(page,self.base,app.validate)],
                         [self.base+'media/film.m3u8',self.base+'embed/player'])

    def test_script(self):
        self.worker('script.html')

    def test_single_scan(self):
        # Discovery handles are opaque, scoped to the submitted page and expire.
        page=self.base+'lazy.html'
        found=[dict(url=self.base+'clip.mp4',page=page,title='Fixture',kind='MP4')]
        with patch.object(discovery,'rendered_sources',return_value=[]):
            self.assertEqual(self.worker('lazy.html',scan=True,preview=True)['sources'][0]['url'],found[0]['url'])
        handle=app.list_sources(page,found)[0]['id']
        with patch.object(app.time,'monotonic',return_value=app.time.monotonic()+601):
            with self.assertRaisesRegex(ValueError,'expired'):
                app.download(dict(url=page,quality='best',source=handle),print)

    def test_file_share(self):
        from unittest.mock import MagicMock
        dl = MagicMock()
        page = dl.urlopen.return_value.__enter__.return_value
        page.headers = {'Content-Type':'text/html'}
        page.url = self.base
        page.read.return_value = b'<a download></a><a href="/login">Login</a>'
        events = []
        def render(dl, base, html, validate, diagnostic):
            diagnostic.update(state='rendered', manualLink=True)
            return []
        with patch.object(discovery,'rendered_sources',render):
            self.assertEqual(discovery.inspect_page(dl,self.base,app.validate,True,
                             lambda **row: events.append(row)),[])
        self.assertEqual(events[-1]['pageScan'],dict(players=0,links=1,rendered=True,manualLink=True))

    def test_banner(self):
        self.worker('banner.html')
        self.assertIn('info',self.worker('banner.html',preview=True))

    def test_banner_filter(self):
        page=discovery.Page()
        page.feed("""<a href="/category/fake">Movies 720p</a>
            <a rel="sponsored" href="/ads">Download</a>
            <a href="setup.exe">Download</a><a href="/logout">Watch</a>
            <a href="one"><span>Download 1080p</span></a>
            <a href="one#dup">Download</a>
            <a href="/third">DIRECT [ G-DRIVE ]</a>
            <a href="/bad">Download [T]</a>
            <a href="two"><img alt="Download 720p"></a>""")
        self.assertEqual([u for u,t in discovery.linked_pages(page,self.base,app.validate)],
                         [self.base+'third',self.base+'one',self.base+'two'])

    @unittest.skipUnless(os.environ.get('REELDROP_BROWSER_TEST'),'requires local browser')
    def test_generate_button(self):
        result=self.worker('generate.html',scan=True,preview=True)
        self.assertEqual(result['sources'][0]['url'],self.base+'clip.mp4')

    def test_host_page(self):
        base='https://files.example.org/shared/one'
        page='https://files.example.org/options/one?ref=123'
        self.assertEqual(discovery.host_result(base,{'optionsPage':page},app.validate),page)
        for invalid in ['https://other.example.org/','javascript:void(0)',base,'http://files.example.org/options']:
            self.assertIsNone(discovery.host_result(base,{'optionsPage':invalid},app.validate))

    def test_site(self):
        self.assertEqual(discovery.platform('https://www.youtube.com/watch?v=-1234567890'),'Youtube')
        self.assertEqual(discovery.platform(self.base),'Generic')

    @unittest.skipUnless(os.environ.get('REELDROP_BROWSER_TEST'),'set REELDROP_BROWSER_TEST=1 to test installed Chromium')
    def test_dynamic(self):
        self.worker('dynamic.html',scan=True)


if __name__=='__main__':
    unittest.main(verbosity=2)

