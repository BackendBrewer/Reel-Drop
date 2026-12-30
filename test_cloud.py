"""Cloud-mode checks against loopback fixtures only; no internet downloads."""
import http.client
import json
import socket
import threading
import unittest
from unittest.mock import patch

import app
from cloud_media_tool import guarded_args

HOST = 'reeldrop-api.example.com'
ORIGIN = 'https://reeldrop.example.com'
KEY = 'fixture-only-' * 4
DEMO = {'url':'afterglow', 'quality':'best'}

class CloudTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.multiple(app, CLOUD=True, HOST=HOST, CLOUD_ORIGIN=ORIGIN,
            CLOUD_KEY=KEY, CLOUD_HOSTS=('video.example.com','*.media.example.com'), CLOUD_PLATFORMS=(),
            slots=threading.BoundedSemaphore(1), request_times=[]))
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

    def test_limits_and_approved_sources(self):
        body,_=self.request('POST','/prepare',dict(DEMO,url='https://unapproved.example.org/a.mp4'))
        self.assertIn('approved cloud host',json.loads(body)['error'])
        for _ in range(7): self.request('POST','/prepare',dict(DEMO,preview=True))
        self.request('POST','/prepare',DEMO,status=429)
        self.assertEqual(app.validate('https://video.example.com/a.mp4'),'https://video.example.com/a.mp4')
        self.assertTrue(app.allowed_host('cdn.media.example.com'))
        self.assertFalse(app.allowed_host('media.example.com'))
        self.assertFalse(app.allowed_host('evilmedia.example.com'))

    def test_dns_guard(self):
        with patch.object(socket,'getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]):
            app.guard_network()
            with self.assertRaisesRegex(OSError,'Private network'):
                socket.getaddrinfo('video.example.com',443)
            with self.assertRaisesRegex(OSError,'approved source'):
                socket.getaddrinfo('unapproved.example.org',443)

    def test_platform_profiles_are_opt_in(self):
        with self.assertRaisesRegex(ValueError,'approved cloud host'):
            app.validate('https://youtu.be/abcdefghijk', entry=True)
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

    def test_cloud_config(self):
        app.verify_cloud_config()
        with patch.object(app,'CLOUD_KEY','short'):
            with self.assertRaises(SystemExit): app.verify_cloud_config()
        with patch.object(app,'CLOUD_PLATFORMS',('youtube','unknown')):
            with self.assertRaises(SystemExit): app.verify_cloud_config()

    def test_media_tool(self):
        args=guarded_args('ffmpeg',['-i','file:clip.mp4','-c','copy','file:clip.mkv'])
        self.assertIn('-protocol_whitelist',args)
        with self.assertRaises(ValueError): guarded_args('ffmpeg',['-i','https://example.com/a.mp4','clip.mp4'])
        with self.assertRaises(ValueError): guarded_args('ffprobe',['/etc/passwd'])

if __name__=='__main__':
    unittest.main(verbosity=2)
