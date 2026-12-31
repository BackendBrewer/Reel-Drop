"""LinkedIn metadata and extraction fallback, using only synthetic fixtures."""
import io
import json
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import MagicMock, patch

from yt_dlp.utils import DownloadError
import app
import discovery

POST = 'https://www.linkedin.com/feed/update/urn:li:activity:1234567890123456789/'
MEDIA = 'https://dms.licdn.com/playlist/vid/v2/fixture?token=example&expires=123'
HTML = '''<meta property="og:title" content="Test post">
<script type="application/ld+json">{"@type":"SocialMediaPosting","video":{
"@type":"VideoObject","contentUrl":"''' + MEDIA + '''","encodingFormat":"video/mp4"
}}</script>'''


class LinkedInTests(unittest.TestCase):
    def response(self, html, url=POST):
        client = MagicMock()
        response = client.urlopen.return_value.__enter__.return_value
        response.url = url
        response.headers = {'Content-Type': 'text/html'}
        response.read.return_value = html.encode()
        return client

    def test_public_structured_metadata(self):
        with patch.multiple(app, CLOUD=True, CLOUD_PLATFORMS=('linkedin',), CLOUD_HOSTS=()):
            client = self.response(HTML)
            rows = discovery.linkedin_video_sources(client, POST, app.validate)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['url'], MEDIA)
            self.assertEqual(rows[0]['title'], 'Test post')
            client.urlopen.assert_called_once_with(POST)
            client.urlopen.return_value.__enter__.return_value.read.assert_called_once_with(discovery.MAX_PAGE)

    def test_explicit_video_attributes_and_hls(self):
        html = '''<video data-sources='[{"src":"https://media.licdn.com/fixture.mp4","type":"video/mp4"},
        {"src":"https://dms.licdn.com/playlist/fixture","type":"application/vnd.apple.mpegurl"}]'>
        <source src="https://media.licdn.com/fixture.mp4" type="video/mp4"></video>'''
        rows = discovery.linkedin_video_sources(self.response(html), POST, app.validate)
        self.assertEqual([row['kind'] for row in rows], ['MP4', 'HLS'])

    def test_public_video_container_without_video_tag(self):
        html = '<div data-sources=\'[{"src":"https://media.licdn.com/fixture.mp4","type":"video/mp4"}]\'></div>'
        rows = discovery.linkedin_video_sources(self.response(html), POST, app.validate)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['kind'], 'MP4')

    def test_reject_external_and_non_video_metadata(self):
        html = '''<meta property="og:video" content="https://media.licdn.com.evil.example/clip.mp4">
        <meta property="og:video" content="http://media.licdn.com/clip.mp4">
        <video><source src="https://media.licdn.com/fixture.mp3" type="audio/mpeg"></video>
        <script>const url="https://media.licdn.com/advertisement.mp4"</script>
        <a href="https://media.licdn.com/other.mp4">Other video</a>'''
        self.assertEqual(discovery.linkedin_video_sources(self.response(html), POST, app.validate), [])
        self.assertEqual(discovery.linkedin_video_sources(self.response(HTML, 'https://www.linkedin.com/authwall'), POST, app.validate), [])

    def run_worker(self, client, player):
        data = dict(url=POST, quality='best', preview=True)
        output = io.StringIO()
        with patch.object(app, 'CLOUD', False), patch.object(app, 'guard_network'), \
                patch('yt_dlp.YoutubeDL', side_effect=[client, player]), \
                patch('sys.stdin', io.StringIO(json.dumps(data))), redirect_stdout(output), redirect_stderr(io.StringIO()):
            app.worker()
        return list(map(json.loads, output.getvalue().splitlines()))

    def test_worker_fallback(self):
        client = self.response(HTML)
        client.__enter__.return_value = client
        client.extract_info.side_effect = DownloadError('[LinkedIn] Unable to extract video')
        player = MagicMock()
        player.__enter__.return_value = player
        player.extract_info.return_value = dict(title='fixture', height=720, ext='mp4', duration=3)
        events = self.run_worker(client, player)
        self.assertEqual(events[-1]['info']['platform'], 'LinkedIn')
        self.assertEqual(events[-1]['info']['title'], 'Test post')
        player.extract_info.assert_called_once_with(MEDIA, download=True)

    def test_no_fallback_on_access_denial(self):
        for failure in ('HTTP Error 403', 'Unable to extract video: sign in required', 'HTTP Error 429'):
            with self.subTest(failure=failure):
                client = self.response(HTML)
                client.__enter__.return_value = client
                client.extract_info.side_effect = DownloadError(failure)
                with self.assertRaises(DownloadError):
                    self.run_worker(client, MagicMock())
                client.urlopen.assert_not_called()

    def test_no_public_source_message(self):
        client = self.response('<title>No video</title>')
        client.__enter__.return_value = client
        client.extract_info.side_effect = DownloadError('Unable to extract video')
        with self.assertRaisesRegex(ValueError, 'did not expose a public video source'):
            self.run_worker(client, MagicMock())


if __name__ == '__main__':
    unittest.main(verbosity=2)
