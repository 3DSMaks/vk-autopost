import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import vk_post as vp


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


class VKPostTests(unittest.TestCase):
    def run_main(self, photos, uploaded):
        calls = []
        self.format_kwargs = []

        def fake_format(*args, **kwargs):
            self.format_kwargs.append(kwargs)
            return '<b>Заголовок</b>\n\n<blockquote>— пункт</blockquote>\n\nФакт.'

        def fake_vk(method, token=None, **params):
            calls.append((method, params))
            if method == 'photos.saveWallPhoto':
                return [{'owner_id': -237783609, 'id': len(calls)}]
            return {'post_id': 77}
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'seen.json'
            state.write_text('[]', encoding='utf-8')
            pick = {'link': 'https://e.com/n', 'index': 0, 'title': 'Новость'}
            with patch.object(vp, 'SEEN_FILE', state), patch.object(vp.news, 'photo_server', return_value='https://up'), \
                 patch.object(vp.tg, 'fresh_for', return_value=[pick]), patch.object(vp.tg, 'drop_duplicates', side_effect=lambda c, r: (c, [])), \
                 patch.object(vp.tg, 'pick_with_photos', return_value=(pick, 'Текст\n\nИсточник: x', photos, [])), \
                 patch.object(vp.tg, 'tg_format', side_effect=fake_format), \
                 patch.object(vp.news, 'http', return_value=json.dumps(uploaded).encode()), \
                 patch.object(vp.news, 'vk', side_effect=fake_vk), patch.object(vp.news, 'photo_token', return_value='T'), quiet():
                try:
                    vp.main()
                except RuntimeError as exc:
                    return calls, json.loads(state.read_text(encoding='utf-8')), exc
            return calls, json.loads(state.read_text(encoding='utf-8')), None

    def test_posts_carousel_with_plain_text(self):
        calls, seen, err = self.run_main([b'a', b'b'], {'server': 1, 'photo': '[{"x":1}]', 'hash': 'h'})
        self.assertIsNone(err)
        method, params = calls[-1]
        self.assertEqual(method, 'wall.post')
        self.assertEqual(params['primary_attachments_mode'], 'carousel')
        self.assertEqual(params['attachments'].count('photo-237783609_'), 2)
        self.assertNotIn('<', params['message'])
        self.assertIn('Заголовок', params['message'])
        self.assertNotIn('Источник', params['message'])
        self.assertIn('https://e.com/n', seen)
        self.assertIn('title:Новость', seen)

    def test_flaky_upload_server_retried(self):
        replies = [json.dumps({'server': 1, 'photo': ''}).encode(), json.dumps({'server': 2, 'photo': '[1]', 'hash': 'h'}).encode()]
        with patch.object(vp.news, 'photo_server', return_value='https://up'), patch.object(vp.news, 'http', side_effect=replies), \
             patch.object(vp.news, 'vk', return_value=[{'owner_id': -1, 'id': 5}]), patch.object(vp.news, 'photo_token', return_value='T'), \
             patch.object(vp.tg, 'image_size', return_value=(800, 600)), patch.object(vp.time, 'sleep'), quiet():
            self.assertEqual(vp.upload([b'jpg']), ['photo-1_5'])

    def test_rejected_photos_skip_news_instead_of_retrying_forever(self):
        with patch.object(vp.tg, 'image_size', return_value=(800, 600)), patch.object(vp.time, 'sleep'):
            calls, seen, err = self.run_main([b'a'], {'error': 'bad'})
        self.assertIsNotNone(err)
        self.assertNotIn('wall.post', [c[0] for c in calls])
        self.assertEqual(seen, ['skip:https://e.com/n'])

    def test_pause_between_posts(self):
        now = vp.datetime(2026, 11, 10, 12, 0, tzinfo=vp.timezone.utc)
        gap = vp.MIN_GAP_MINUTES
        self.assertFalse(vp.too_soon([], now))
        recent = (now - vp.timedelta(minutes=gap - 5)).isoformat(timespec='seconds')
        old = (now - vp.timedelta(minutes=gap + 5)).isoformat(timespec='seconds')
        self.assertTrue(vp.too_soon(['posted:' + recent], now))
        self.assertFalse(vp.too_soon(['posted:' + old], now))

    def test_clickbait_flag_follows_share(self):
        for share, expected in ((1.0, True), (0.0, False)):
            with patch.object(vp, 'CLICKBAIT_SHARE', share):
                self.run_main([b'a'], {'server': 1, 'photo': '[1]', 'hash': 'h'})
            self.assertIs(self.format_kwargs[-1]['clickbait'], expected)

    def test_posted_time_remembered(self):
        _, seen, _ = self.run_main([b'a'], {'server': 1, 'photo': '[1]', 'hash': 'h'})
        self.assertTrue(any(s.startswith('posted:') for s in seen))

    def test_plain(self):
        self.assertEqual(vp.plain('<b>A &amp; B</b>\n\n<blockquote>— раз</blockquote>'), 'A & B\n\n— раз')


if __name__ == '__main__':
    unittest.main()

