"""Output-format regression tests with bundled media, without Internet access."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app


def probe(path):
    result = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries',
         'stream=codec_type:format=duration', '-of', 'json', str(path)],
        check=True, capture_output=True, timeout=30,
    )
    return json.loads(result.stdout)


class FormatTests(unittest.TestCase):
    def download_sample(self, fmt=None, url='sample'):
        data = dict(url=url, quality='best')
        if fmt is not None:
            data['format'] = fmt
        events = []
        app.download(data, events.append)
        token = events[-1]['file'].split('/')[-1]
        path, name, expiry = app.files[token]
        self.addCleanup(app.cleanup, token)
        expiry.cancel()
        return path, name, token

    def test_all_containers_decode_with_audio(self):
        original = app.ROOT / 'sample.mp4'
        duration = float(probe(original)['format']['duration'])
        for fmt in app.VIDEO_FORMATS:
            with self.subTest(format=fmt):
                path, name, token = self.download_sample(fmt)
                try:
                    self.assertTrue(name.endswith('.' + fmt))
                    self.assertEqual(app.video_extension(path), '.' + fmt)
                    info = probe(path)
                    self.assertEqual({s['codec_type'] for s in info['streams']}, {'video', 'audio'})
                    self.assertAlmostEqual(float(info['format']['duration']), duration, delta=.5)
                    subprocess.run(['ffmpeg','-v','error','-xerror','-i',str(path),
                                    '-map','0:v:0','-map','0:a:0','-f','null','-'],
                                   check=True, capture_output=True, timeout=30)
                finally:
                    app.cleanup(token)
                self.assertFalse(path.exists())

    def test_default_mp4_is_lossless_copy(self):
        path, name, _ = self.download_sample()
        self.assertTrue(name.endswith('.mp4'))
        self.assertEqual(path.read_bytes(), (app.ROOT / 'sample.mp4').read_bytes())

    def test_silent_video_stays_silent(self):
        path, _, _ = self.download_sample('webm', 'afterglow')
        self.assertEqual({s['codec_type'] for s in probe(path)['streams']}, {'video'})

    def test_preview_and_cache_separation(self):
        for fmt in ('mp4', 'mkv'):
            data = dict(url='sample', quality='best', preview=True, format=fmt)
            events = []
            app.download(data, events.append)
            self.assertEqual(events[-1]['info']['output_format'], fmt)
            self.assertEqual(events[-1]['info']['ext'], 'mp4')
        self.assertNotEqual(app.details_key(dict(data, format='mp4')), app.details_key(data))

    def test_invalid_formats(self):
        for fmt in ('exe', '../mp4', ['mp4'], '', None):
            with self.subTest(format=fmt), self.assertRaisesRegex(ValueError, 'valid video format'):
                app.download(dict(url='sample', quality='best', format=fmt), lambda _: None)

    def test_cloud_conversion(self):
        with patch.object(app, 'CLOUD', True):
            path, _, token = self.download_sample('mkv')
            self.assertEqual(app.video_extension(path), '.mkv')
            self.assertLess(path.stat().st_size, app.CLOUD_MAX_BYTES)
            app.cleanup(token)

    def test_actual_container_not_filename(self):
        path, _, _ = self.download_sample('webm')
        with tempfile.TemporaryDirectory() as directory:
            renamed = Path(directory) / 'clip.mkv'
            renamed.write_bytes(path.read_bytes())
            self.assertEqual(app.video_extension(renamed), '.webm')


if __name__ == '__main__':
    unittest.main(verbosity=2)
