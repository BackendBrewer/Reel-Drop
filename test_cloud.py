"""Cloud-mode checks against loopback fixtures only; no internet downloads."""
import http.client
import json
import socket
import threading
import unittest
import tempfile
import time
from pathlib import Path
from unittest.mock import patch, MagicMock

import app
from cloud_media_tool import guarded_args

HOST = 'reeldrop-api.example.com'
ORIGIN = 'https://reeldrop.example.com'
KEY = 'fixture-only-' * 4
DEMO = {'url':'afterglow', 'quality':'best'}

class CloudTests(unittest.TestCase):
    def setUp(self):
        session_folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.multiple(app, CLOUD=True, HOST=HOST, CLOUD_ORIGIN=ORIGIN,
            CLOUD_KEY=KEY, CLOUD_HOSTS=('video.example.com','*.media.example.com'), CLOUD_PLATFORMS=(),
            slots=threading.BoundedSemaphore(1), request_times=[], auth_times=[],
            SESSION_DB=Path(session_folder)/'sessions.sqlite3'))
        self.server = app.ThreadingHTTPServer(('127.0.0.1',0), app.Handler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(lambda: [app.cleanup(t) for t in list(app.files)])

    def request(self, method, path, data=None, origin=ORIGIN, key=KEY, host=HOST, status=200, **extra):
        headers={'Host':host,'Content-Type':'application/json', **extra}
        if origin: headers['Origin']=origin
        if key: headers['Authorization']='Bearer '+key
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=10)
        try:
            conn.request(method,path,json.dumps(data) if data is not None else None,headers)
            response=conn.getresponse()
            body=response.read()
            self.assertEqual(response.status,status, body[:200])
            self.assertEqual(response.getheader('Access-Control-Allow-Origin'),ORIGIN if origin==ORIGIN else None)
            self.assertEqual(response.getheader('Access-Control-Allow-Credentials'),'true' if origin==ORIGIN else None)
            return body,dict(response.getheaders())
        finally: conn.close()

    def test_access_and_cors(self):
        self.request('GET','/health',host='localhost',origin=None)
        self.request('GET','/',status=404)
        self.request('POST','/prepare',DEMO,key=None,status=401)
        self.request('POST','/prepare',DEMO,key='wrong',status=401)
        self.request('POST','/prepare',DEMO,host='wrong.example.com',status=403)
        self.request('POST','/prepare',DEMO,origin='https://other.example.com',status=403)
        self.request('OPTIONS','/prepare',key=None,status=204,**{'Access-Control-Request-Method':'POST'})
        self.request('OPTIONS','/prepare',origin='https://other.example.com',status=403,**{'Access-Control-Request-Method':'POST'})

    def test_preview_download_and_expiry(self):
        body,_=self.request('POST','/prepare',dict(DEMO,preview=True))
        self.assertEqual(json.loads(body)['info']['height'],540)
        body,_=self.request('POST','/prepare',DEMO)
        file=json.loads(body.splitlines()[-1])
        self.assertRegex(file['file'],r'^/file/[a-f0-9]{40}$')
        body,headers=self.request('GET',file['file'],origin=None,key=None)
        self.assertEqual(body,(app.ROOT/'sunset.mp4').read_bytes())
        self.assertIn('attachment',headers['Content-Disposition'])
        self.request('GET',file['file'],origin=None,key=None,status=410)
        with patch.object(app,'CLOUD_MAX_BYTES',1):
            body,_=self.request('POST','/prepare',DEMO)
            self.assertIn('file limit',json.loads(body.splitlines()[-1])['error'])

    def test_secure_remembered_session(self):
        self.request('GET','/session',key=None,status=401)
        self.request('OPTIONS','/session',key=None,status=204,**{'Access-Control-Request-Method':'POST'})
        self.request('OPTIONS','/session/logout',key=None,status=204,**{'Access-Control-Request-Method':'POST'})
        self.request('POST','/session',{},key='wrong',status=401)
        self.request('POST','/session',{},origin='https://evil.example',status=403)
        body,headers=self.request('POST','/session',{'remember':True},status=204)
        self.assertEqual(body,b'')
        self.assertEqual(headers['Cache-Control'],'no-store')
        cookie=headers['Set-Cookie']
        for attr in ('Secure','HttpOnly','SameSite=None','Partitioned','Path=/','Max-Age=604800'):
            self.assertIn(attr,cookie)
        pair=cookie.split(';',1)[0]
        self.assertTrue(pair.startswith('__Host-reeldrop_session='))
        token=pair.split('=',1)[1]
        self.assertNotEqual(token,KEY)
        with app.session_db() as db:
            row=db.execute('SELECT token_hash,key_hash,expires FROM sessions').fetchone()
        self.assertEqual(row[0],app.session_digest(token))
        self.assertEqual(row[1],app.session_digest(KEY))
        self.assertGreater(row[2],time.time()+app.SESSION_TTL-10)
        self.request('GET','/session',key=None,**{'Cookie':pair},status=204)
        self.request('GET','/session',key=None,origin=None,**{'Cookie':pair},status=403)
        self.request('POST','/prepare',dict(DEMO,preview=True),key=None,**{'Cookie':pair})
        self.request('POST','/prepare',DEMO,key=None,origin='https://evil.example',**{'Cookie':pair},status=403)
        with patch.object(app,'CLOUD_KEY','rotated-key-'*4):
            self.request('GET','/session',key=None,**{'Cookie':pair},status=401)
        _,headers=self.request('POST','/session/logout',{},key=None,**{'Cookie':pair},status=204)
        self.assertIn('Max-Age=0',headers['Set-Cookie'])
        self.request('GET','/session',key=None,**{'Cookie':pair},status=401)
        self.request('POST','/prepare',DEMO,key=None,**{'Cookie':pair},status=401)

    def test_expired_session_and_sign_in_limit(self):
        _,headers=self.request('POST','/session',{'remember':False},status=204)
        self.assertNotIn('Max-Age',headers['Set-Cookie'])
        pair=headers['Set-Cookie'].split(';',1)[0]
        with app.session_db() as db:
            db.execute('UPDATE sessions SET expires=0')
        self.request('GET','/session',key=None,**{'Cookie':pair},status=401)
        for _ in range(11): self.request('POST','/session',{},key='wrong',status=401)
        self.request('POST','/session',{},status=429)

    def test_limits_and_approved_sources(self):
        body,_=self.request('POST','/prepare',dict(DEMO,url='https://unapproved.example.org/a.mp4'))
        self.assertIn('approved cloud host',json.loads(body)['error'])
        for _ in range(7): self.request('POST','/prepare',dict(DEMO,preview=True))
        self.request('POST','/prepare',DEMO,status=429)
        self.assertEqual(app.validate('https://video.example.com/a.mp4'),'https://video.example.com/a.mp4')
        self.assertTrue(app.allowed_host('cdn.media.example.com'))
        self.assertFalse(app.allowed_host('media.example.com'))
        self.assertFalse(app.allowed_host('evilmedia.example.com'))

    def test_creator_link(self):
        originals = app.SESSION_DB.parent / 'originals.json'
        target = 'https://video.example.com/authorized.mp4'
        short = 'https://youtu.be/abcdefghijk'
        with patch.multiple(app, ORIGINALS=originals, CLOUD_PLATFORMS=('youtube',)):
            self.assertIsNone(app.creator_original(app.validate(short)))
            originals.write_text(json.dumps({'abcdefghijk':target}))
            for link in [short, 'https://www.youtube.com/shorts/abcdefghijk', 'https://youtube.com/watch?v=abcdefghijk']:
                self.assertEqual(app.creator_original(app.validate(link)), target)
            self.assertIsNone(app.creator_original('https://example.org/watch?v=abcdefghijk'))
            self.assertIsNone(app.creator_original(app.validate('https://youtu.be/abcdefghijz')))
            for bad in ['file:///secret.mp4','https://localhost/video.mp4','https://video.example.com.evil.test/file.mp4','https://video.example.com/page']:
                originals.write_text(json.dumps({'abcdefghijk':bad}))
                with self.assertRaises(ValueError):
                    app.creator_original(app.validate(short))
            originals.write_text(json.dumps({'abcdefghijk':target}))
            with patch.object(app,'cached_details',return_value={'title':'Fixture'}) as cache:
                events = []
                app.download(dict(url=short,preview=True,quality='best'),events.append)
                cache.assert_called_once_with(app.details_key(dict(url=target,quality='best')))
                self.assertEqual(events[-1]['info']['title'],'Fixture')

    def test_dns_guard(self):
        with patch.object(socket,'getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]):
            app.guard_network()
            with self.assertRaisesRegex(OSError,'Private network'):
                socket.getaddrinfo('video.example.com',443)
            with self.assertRaisesRegex(OSError,'approved source'):
                socket.getaddrinfo('unapproved.example.org',443)

    def test_worker_error_diagnostics(self):
        raw='WARNING: login may help\nERROR: HTTP Error 429\nERROR:\nREELDROP_WORKER_EXCEPTION: DownloadError: ERROR:'
        self.assertEqual(app.worker_error_detail(raw,1),'HTTP Error 429')
        raw='REELDROP_BLOCKED_HOST: media.example.net\nERROR:\nREELDROP_WORKER_EXCEPTION: DownloadError: ERROR:'
        self.assertIn('unapproved media host: media.example.net',app.worker_error_detail(raw,1))
        raw='ERROR: Unable to read https://media.example.net/video?secret=abc\nERROR:'
        self.assertNotIn('secret=abc',app.worker_error_detail(raw,1))
        self.assertIn('exit code 1',app.worker_error_detail('ERROR:',1))

    def test_platform_profiles_are_opt_in(self):
        with self.assertRaisesRegex(ValueError,'approved cloud host'):
            app.validate('https://youtu.be/abcdefghijk', entry=True)
        with self.assertRaisesRegex(ValueError,'approved cloud host'):
            app.validate('https://www.tiktok.com/@example/video/1234567890123456789', entry=True)
        with patch.object(app,'CLOUD_PLATFORMS',('youtube',)):
            self.assertEqual(app.validate('https://youtu.be/abcdefghijk', entry=True),
                             'https://www.youtube.com/watch?v=abcdefghijk')
            self.assertTrue(app.allowed_host('r1.example.googlevideo.com'))
            self.assertFalse(app.allowed_host('r1.example.googlevideo.com', entry=True))
            self.assertFalse(app.allowed_host('music.youtube.com', entry=True))
            self.assertFalse(app.allowed_host('youtube.com.evil.example'))
            self.assertFalse(app.allowed_host('www.instagram.com'))
        with patch.object(app,'CLOUD_PLATFORMS',('instagram','facebook')):
            self.assertEqual(app.validate('https://www.instagram.com/reel/example/', entry=True),
                             'https://www.instagram.com/reel/example/')
            self.assertEqual(app.validate('https://fb.watch/example/', entry=True),
                             'https://fb.watch/example/')
            self.assertTrue(app.allowed_host('video.xx.fbcdn.net'))
            self.assertTrue(app.allowed_host('scontent.cdninstagram.com'))
            self.assertFalse(app.allowed_host('video.xx.fbcdn.net', entry=True))
            self.assertFalse(app.allowed_host('facebook.com.evil.example'))
            self.assertFalse(app.allowed_host('accounts.google.com'))
            self.assertTrue(app.allowed_host('video.example.com', entry=True))
        with patch.object(app,'CLOUD_PLATFORMS',('tiktok',)):
            url='https://www.tiktok.com/@example/video/1234567890123456789'
            self.assertEqual(app.validate(url, entry=True),url)
            self.assertTrue(app.allowed_host('vm.tiktok.com', entry=True))
            self.assertTrue(app.allowed_host('v16.example.tiktokcdn.com'))
            self.assertTrue(app.allowed_host('api16-normal-c-useast1a.tiktokv.com'))
            self.assertTrue(app.allowed_host('v19-webapp-prime.tiktok.com'))
            self.assertTrue(app.allowed_host('v45.tiktokcdn-eu.com'))
            self.assertFalse(app.allowed_host('v45.tiktokcdn-eu.com', entry=True))
            self.assertFalse(app.allowed_host('v45.tiktokcdn-eu.com.evil.example'))
            self.assertFalse(app.allowed_host('v19-webapp-prime.tiktok.com', entry=True))
            self.assertFalse(app.allowed_host('v19-webapp-prime.tiktok.com.evil.example'))
            self.assertFalse(app.allowed_host('v16.example.tiktokcdn.com', entry=True))
            self.assertFalse(app.allowed_host('tiktok.com.evil.example'))
            self.assertFalse(app.allowed_host('www.youtube.com'))
            app.verify_cloud_config()

    def test_cloud_config(self):
        app.verify_cloud_config()
        with patch.object(app,'CLOUD_KEY','short'):
            with self.assertRaises(SystemExit): app.verify_cloud_config()
        with patch.object(app,'CLOUD_PLATFORMS',('youtube','unknown')):
            with self.assertRaises(SystemExit): app.verify_cloud_config()

    def test_all_curated_profiles(self):
        self.assertEqual(app.platform_selection('all'),tuple(app.PLATFORM_HOSTS))
        self.assertEqual(app.platform_selection(' YouTube,reddit,YouTube '),('youtube','reddit'))
        self.assertEqual(app.platform_selection(''),())
        examples={
            'twitter':('x.com','video.twimg.com'),
            'vimeo':('vimeo.com','vod-progressive.akamaized.net'),
            'dailymotion':('www.dailymotion.com','graphql.api.dailymotion.com'),
            'reddit':('www.reddit.com','i.redd.it'),
            'pinterest':('www.pinterest.com','v.pinimg.com'),
            'twitch':('clips.twitch.tv','usher.ttvnw.net'),
            'snapchat':('www.snapchat.com','cf-st.sc-cdn.net'),
            'rumble':('rumble.com','sp.rmbl.ws'),
            'bilibili':('www.bilibili.com','example.bilivideo.com'),
            'bluesky':('bsky.app','video.bsky.app'),
            'linkedin':('www.linkedin.com','media.licdn.com'),
            'telegram':('t.me','cdn1.telegram-cdn.org'),
            'vk':('vkvideo.ru','example.vkuser.net'),
        }
        for platform,(page,media) in examples.items():
            with self.subTest(platform=platform),patch.object(app,'CLOUD_PLATFORMS',(platform,)):
                self.assertTrue(app.allowed_host(page, entry=True))
                self.assertTrue(app.allowed_host(media))
                self.assertFalse(app.allowed_host(media, entry=True))
                self.assertFalse(app.allowed_host(page+'.evil.example'))
                self.assertFalse(app.allowed_host(media+'.evil.example'))
                self.assertFalse(app.allowed_host('www.youtube.com',entry=True))
        with patch.object(app,'CLOUD_PLATFORMS',app.platform_selection('all')):
            app.verify_cloud_config()
            for page,media in examples.values():
                self.assertTrue(app.allowed_host(page,entry=True))
                self.assertTrue(app.allowed_host(media))
            for blocked in ('example.org','music.youtube.com','soundcloud.com','netflix.com','example.cloudfront.net','accounts.google.com','127.0.0.1'):
                self.assertFalse(app.allowed_host(blocked))

    def test_media_tool(self):
        args=guarded_args('ffmpeg',['-i','file:clip.mp4','-c','copy','file:clip.mkv'])
        self.assertIn('-protocol_whitelist',args)
        with self.assertRaises(ValueError): guarded_args('ffmpeg',['-i','https://example.com/a.mp4','clip.mp4'])
        with self.assertRaises(ValueError): guarded_args('ffprobe',['/etc/passwd'])

    def test_linkedin_share_links(self):
        short = 'https://lnkd.in/p/dajNrE45'
        full = 'https://www.linkedin.com/feed/update/urn:li:activity:1234567890123456789/'
        client = MagicMock()
        response = client.urlopen.return_value.__enter__.return_value
        response.url = full
        with self.assertRaisesRegex(ValueError, 'approved cloud host list'):
            app.validate(short, entry=True)
        with patch.object(app, 'CLOUD_PLATFORMS', ('linkedin',)):
            self.assertEqual(app.validate(short, entry=True), short)
            self.assertEqual(app.resolve_linkedin_share(client, short), full)
            self.assertEqual(app.discovery.platform(full), 'LinkedIn')
            client.urlopen.assert_called_once_with(short)
            self.assertEqual(app.resolve_linkedin_share(client, full), full)
            client.urlopen.assert_called_once()
            self.assertTrue(app.allowed_host('media.licdn.com'))
            self.assertFalse(app.allowed_host('media.licdn.com', entry=True))
            self.assertFalse(app.allowed_host('lnkd.in.evil.example'))
            for target in ('https://www.linkedin.com/authwall', 'https://video.example.com/file.mp4',
                           'https://lnkd.in/p/another', 'https://127.0.0.1/private'):
                response.url = target
                with self.subTest(target=target), self.assertRaisesRegex(ValueError, 'LinkedIn'):
                    app.resolve_linkedin_share(client, short)
            client.urlopen.side_effect = OSError('fixture failure')
            with self.assertRaisesRegex(ValueError, 'LinkedIn'):
                app.resolve_linkedin_share(client, short)

if __name__=='__main__':
    unittest.main(verbosity=2)
