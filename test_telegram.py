import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import telegram_post as tg

class TelegramTests(unittest.TestCase):
    def test_single_photo(self):
        with patch.object(tg, 'api', return_value={'message_id': 1}) as api:
            tg.publish('@channel', 'A < B', 'https://example.com/', [b'jpg'])
        self.assertEqual(api.call_args.args[0], 'sendPhoto')
        self.assertIn('A &lt; B', api.call_args.args[1]['caption'])
        self.assertEqual(api.call_args.args[2], {'photo': b'jpg'})

    def test_banned_topic(self):
        for text in ('ЛГБТ-персонаж в новом сериале', 'Marvel introduces a gay hero', 'трансгендерная героиня',
                     'однополая пара в финале', 'Pride month special', 'актёр совершил каминг-аут', 'LGBTQ+ creators'):
            self.assertTrue(tg.banned(text), text)
        for text in ('Новый геймплей GTA 6', 'Гейб Ньюэлл о Half-Life 3', 'Геймеры ждут релиз', 'Gaynor joins cast',
                     'Pride and Prejudice remake', 'Транспорт в Cyberpunk 2', 'Трансформеры: новый фильм'):
            self.assertFalse(tg.banned(text), text)

    def test_banned_news_skipped_by_article_text(self):
        pool = [{'index': 0, 'link': 'a', 'title': 'Сериал'}, {'index': 1, 'link': 'b', 'title': 'Игра'}]
        picks = iter([(pool[0], 'Текст'), (pool[1], 'Текст')])
        with patch.object(tg.news, 'write_post', side_effect=lambda p: next(picks)),              patch.object(tg, 'article_text', side_effect=lambda link, *a: 'ЛГБТ-персонаж' if link == 'a' else 'обычная'),              patch.object(tg, 'pictures', return_value=[b'jpg']), quiet():
            pick, _, photos, skipped = tg.pick_with_photos(pool)
        self.assertEqual(pick['link'], 'b')
        self.assertEqual(skipped, ['a'])

    def test_host_signature_words_rationed(self):
        self.assertIn('НЕ используй', tg.host_rules(['Обычный пост', 'Трейлер — сладость', 'ещё']))
        self.assertNotIn('НЕ используй', tg.host_rules(['раз', 'два', 'три', 'Трейлер — сладость']))
        self.assertNotIn('НЕ используй', tg.host_rules([]))

    def test_host_rules_list_recent_endings(self):
        rule = tg.host_rules(['Заголовок\n\nТекст\n\nЛично я жду премьеру.'])
        self.assertIn('Лично я жду премьеру.', rule)
        self.assertIn('Тип концовки этого поста', rule)

    def test_host_voice_only_in_vk(self):
        prompts = []
        def fake(parts, schema, *a):
            prompts.append(parts[0]['text'])
            return {'post': '<b>Заголовок</b>\n\nТекст.'}
        with patch.object(tg, 'gemini_json', side_effect=fake), patch.object(tg, 'article_text', return_value='src'):
            tg.tg_format({'link': 'x'}, 'draft', channel='ВКонтакте')
            tg.tg_format({'link': 'x'}, 'draft', channel='Telegram')
        self.assertIn('сладость', prompts[0])
        self.assertIn('мнение ведущего', prompts[0])
        self.assertNotIn('host-voice.md', prompts[1])
        self.assertIn('практичный призыв', prompts[1])

    def test_album(self):
        with patch.object(tg, 'api') as api:
            tg.publish('@channel', 'Text', 'https://example.com', [b'1', b'2'])
        method, fields, files = api.call_args.args
        self.assertEqual(method, 'sendMediaGroup')
        media = json.loads(fields['media'])
        self.assertEqual(media[1]['media'], 'attach://photo1')
        self.assertNotIn('caption', media[1])
        self.assertEqual(files['photo1'], b'2')

    def test_caption_limit(self):
        result = tg.caption('😀' * 1500, 'https://example.com')
        self.assertLessEqual(len(result.split('\n\n')[0].encode('utf-16-le')) // 2 + len('Источник'), 1024)

    def test_missing_photos(self):
        with patch.object(tg, 'api') as api:
            with self.assertRaises(RuntimeError):
                tg.publish('@channel', 'Text', 'link', [])
            api.assert_not_called()

    @patch.dict(os.environ, {'TELEGRAM_CHAT_ID': '@channel'})
    def test_missing_rights(self):
        with patch.object(tg, 'api', side_effect=[{'id':1}, {'type':'channel'}, {'status':'member'}]):
            with self.assertRaisesRegex(RuntimeError, 'администратором'):
                tg.check_channel()

    @patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': 'secret-token'})
    def test_no_token_in_error(self):
        with patch.object(tg.news, 'http', side_effect=urllib.error.URLError('secret-token')):
            with self.assertRaises(RuntimeError) as err:
                tg.api('getMe')
            self.assertNotIn('secret-token', str(err.exception))

    def test_history_only_after_success(self):
        for success in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                state = Path(tmp) / 'seen.json'
                state.write_text('[]')
                pick = {'link':'https://example.com/news'}
                with patch('sys.argv', ['telegram_post.py']), patch.object(tg, 'SEEN_FILE', state), patch.object(tg, 'check_channel', return_value='@channel'), patch.object(tg, 'drop_duplicates', side_effect=lambda c, r: (c, [])), patch.object(tg.news, 'fresh_news', return_value=[pick]), patch.object(tg.news, 'write_post', return_value=(pick, 'Text')), patch.object(tg, 'pictures', return_value=[b'jpg']), patch.object(tg, 'trailer_url', return_value=None), patch.object(tg, 'tg_format', return_value=None), patch.object(tg, 'card_data', return_value=None), patch.object(tg, 'publish', side_effect=None if success else RuntimeError('failed'), return_value={'message_id':1}):
                    if success:
                        tg.main()
                    else:
                        with self.assertRaises(RuntimeError):
                            tg.main()
                self.assertEqual(json.loads(state.read_text()), [pick['link']] if success else [])

    def test_topics_alternate(self):
        self.assertEqual(tg.topic_order(14), ['games', 'cinema'])
        self.assertEqual(tg.topic_order(15), ['cinema', 'games'])
        self.assertIn('видеоигры', tg.TOPICS['games'][1])
        self.assertNotIn('не игры', tg.TOPICS['games'][1])
        self.assertIn('AAA', tg.TOPICS['games'][1])
        self.assertNotIn('Предпочитай громкие премьеры', tg.TOPICS['games'][1])

    def test_per_feed_cap_and_order(self):
        def fake(seen):
            feed = tg.news.FEEDS[0]
            hour = 10 if 'a' in feed else 11
            return [{'link': f'{feed}/{i}', 'date': f'2026-10-09T{hour}:{i:02d}:00+00:00'} for i in range(9)]
        with patch.dict(tg.TOPICS, {'games': (['https://a', 'https://b'], 'P')}), patch.object(tg.news, 'fresh_news', side_effect=fake):
            items = tg.fresh_for('games', set(), per_feed=3)
        self.assertEqual(len(items), 6)
        self.assertTrue(items[0]['link'].startswith('https://b'))
        self.assertEqual([n['index'] for n in items], list(range(6)))

    def test_same_picture_in_two_sizes_skipped(self):
        import io as _io
        from PIL import Image as _Image, ImageDraw
        def jpeg(size, color):
            im = _Image.new('RGB', size, 'white')
            ImageDraw.Draw(im).rectangle([0, 0, size[0] // 2, size[1]], fill=color)
            buf = _io.BytesIO(); im.save(buf, 'JPEG'); return buf.getvalue()
        big, small, other = jpeg((800, 450), 'black'), jpeg((400, 225), 'black'), jpeg((800, 450), 'white')
        with patch.object(tg.news, 'page_images', return_value=[]), patch.object(tg, 'nearby_images', return_value=[]), patch.object(tg.news, 'image_urls', return_value=['1', '2', '3']), patch.object(tg.news, 'download_jpeg', side_effect=[big, small, other]), patch.object(tg, 'bigger_versions', return_value=[]), patch.object(tg, 'vet_images', side_effect=lambda t, imgs: imgs), patch.object(tg, 'PHOTOS_PER_POST', 3):
            self.assertEqual(tg.pictures({'link': 'x'}), [big, other])

    def test_no_photo_picks_another(self):
        a, b = {'link': 'A', 'index': 0}, {'link': 'B', 'index': 1}
        calls = []
        def write(pool):
            calls.append([c['link'] for c in pool])
            return pool[0], 'Text ' + pool[0]['link']
        with patch.object(tg.news, 'write_post', side_effect=write),              patch.object(tg, 'pictures', side_effect=lambda p: [] if p['link'] == 'A' else [b'jpg']),              contextlib.redirect_stdout(io.StringIO()):
            pick, text, photos, skipped = tg.pick_with_photos([a, b])
        self.assertEqual((pick['link'], photos, skipped), ('B', [b'jpg'], ['A']))
        self.assertEqual(calls, [['A', 'B'], ['B']])

    def test_skipped_saved_and_not_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'seen.json'
            tg.save_history(state, ['X'], 'B', ['A'])
            seen = json.loads(state.read_text(encoding='utf-8'))
        self.assertEqual(seen, ['X', 'skip:A', 'B'])
        self.assertEqual(tg.history_links(seen), {'X', 'A', 'B'})
        self.assertEqual(tg.published_count(seen), 2)

    def test_all_without_photos_saves_skips_and_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'seen.json'
            state.write_text('[]')
            cands = [{'link': 'A', 'index': 0}]
            with patch('sys.argv', ['telegram_post.py']), patch.object(tg, 'SEEN_FILE', state),                  patch.object(tg, 'check_channel', return_value='@c'), patch.object(tg, 'drop_duplicates', side_effect=lambda c, r: (c, [])), patch.object(tg, 'fresh_for', return_value=cands),                  patch.object(tg.news, 'write_post', return_value=(cands[0], 'T')), patch.object(tg, 'pictures', return_value=[]),                  patch.object(tg, 'publish') as pub, contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, 'фото'):
                    tg.main()
            pub.assert_not_called()
            self.assertEqual(json.loads(state.read_text()), ['skip:A'])

    def test_trailer_prefers_embedded_player(self):
        page = b'<a href="https://youtu.be/AAAAAAAAAAA">x</a><iframe src="https://www.youtube.com/embed/BBBBBBBBBBB?rel=0"></iframe>'
        with patch.object(tg.news, 'http', return_value=page):
            self.assertEqual(tg.trailer_url('l'), 'https://www.youtube.com/watch?v=BBBBBBBBBBB')
        with patch.object(tg.news, 'http', return_value=b'<p>no video</p>'):
            self.assertIsNone(tg.trailer_url('l'))

    def test_publish_video_message(self):
        with patch.object(tg, 'api', return_value={'message_id': 5}) as api:
            tg.publish_video('@c', 'A < B', 'https://e.com', 'https://www.youtube.com/watch?v=BBBBBBBBBBB')
        method, fields = api.call_args.args
        self.assertEqual(method, 'sendMessage')
        self.assertIn('Смотреть трейлер', fields['text'])
        self.assertIn('A &lt; B', fields['text'])
        preview = json.loads(fields['link_preview_options'])
        self.assertTrue(preview['prefer_large_media'] and preview['show_above_text'])

    def run_main(self, seen, trailer):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'seen.json'
            state.write_text(json.dumps(seen))
            pick = {'link': 'https://e.com/n', 'index': 0}
            with patch('sys.argv', ['telegram_post.py']), patch.object(tg, 'SEEN_FILE', state),                  patch.object(tg, 'check_channel', return_value='@c'), patch.object(tg, 'drop_duplicates', side_effect=lambda c, r: (c, [])), patch.object(tg, 'fresh_for', return_value=[pick]),                  patch.object(tg.news, 'write_post', return_value=(pick, 'T')), patch.object(tg, 'pictures', return_value=[b'jpg']),                  patch.object(tg, 'trailer_url', return_value=trailer), patch.object(tg, 'tg_format', return_value=None), patch.object(tg, 'card_data', return_value=None),                  patch.object(tg, 'publish', return_value={'message_id': 1}) as photo,                  patch.object(tg, 'publish_video', return_value={'message_id': 2}) as video,                  contextlib.redirect_stdout(io.StringIO()):
                tg.main()
            return photo.called, video.called, json.loads(state.read_text())

    def test_main_posts_trailer_and_marks_it(self):
        photo, video, seen = self.run_main([], 'https://www.youtube.com/watch?v=BBBBBBBBBBB')
        self.assertEqual((photo, video), (False, True))
        self.assertIn(f'video:{tg.moscow_today()}:https://e.com/n', seen)
        self.assertEqual(tg.published_count(seen), 1)

    def test_main_respects_daily_video_limit(self):
        today = tg.moscow_today()
        full = [f'video:{today}:{i}' for i in range(tg.VIDEO_PER_DAY)]
        photo, video, _ = self.run_main(full, 'https://www.youtube.com/watch?v=BBBBBBBBBBB')
        self.assertEqual((photo, video), (True, False))

    def test_main_without_trailer_posts_photos(self):
        photo, video, _ = self.run_main([], None)
        self.assertEqual((photo, video), (True, False))

    def test_sanitize_keeps_only_safe_tags(self):
        self.assertEqual(tg.sanitize_tg_html('<b>Заг</b>\n<script>x</script> A &amp; B <blockquote>«Ц»</blockquote>'),
                         '<b>Заг</b>\n&lt;script&gt;x&lt;/script&gt; A &amp; B <blockquote>«Ц»</blockquote>')
        self.assertIsNone(tg.sanitize_tg_html('<b>не закрыт'))
        self.assertIsNone(tg.sanitize_tg_html('<b><i>криво</b></i>'))

    def test_tg_format_uses_gemini_html_or_falls_back(self):
        pick = {'link': 'https://e.com', 'summary': 's'}
        with patch.object(tg, 'article_text', return_value='текст'), \
             patch.object(tg, 'gemini_json', return_value={'post': '<b>Заголовок</b>\n\n• пункт\n\n#Игры'}):
            self.assertEqual(tg.tg_format(pick, 'draft'), '<b>Заголовок</b>\n\n• пункт\n\n#Игры')
        with patch.object(tg, 'article_text', return_value=''), \
             patch.object(tg, 'gemini_json', return_value={'post': '<b>' + 'я' * 2000 + '</b>'}), quiet():
            self.assertIsNone(tg.tg_format(pick, 'draft'))
        with patch.object(tg, 'article_text', return_value=''), \
             patch.object(tg, 'gemini_json', side_effect=RuntimeError('down')), quiet():
            self.assertIsNone(tg.tg_format(pick, 'draft'))

    def test_caption_with_formatted_html(self):
        self.assertEqual(tg.caption('raw', 'https://e.com', '<b>X</b>'), '<b>X</b>')
        with patch.object(tg, 'SHOW_SOURCE', True):
            self.assertEqual(tg.caption('raw', 'https://e.com', '<b>X</b>'), '<b>X</b>\n\n<a href="https://e.com">Источник</a>')

    def test_vet_images_keeps_relevant_in_gemini_order(self):
        imgs = [self.jpeg('red'), self.jpeg('green'), self.jpeg('blue')]
        with patch.object(tg, 'gemini_json', return_value={'keep': [2, 0, 2, 9]}), quiet():
            self.assertEqual(tg.vet_images('t', imgs), [imgs[2], imgs[0]])
        with patch.object(tg, 'gemini_json', return_value={'subject': 'x', 'keep': []}), quiet():
            self.assertEqual(tg.vet_images('t', imgs), [])  # ничего не подошло — лучше другая новость, чем чужой кадр
        with patch.object(tg, 'gemini_json', return_value={'subject': 'x', 'keep': []}) as g, quiet():
            self.assertEqual(tg.vet_images('t', imgs[:1]), [])  # одиночную картинку тоже проверяем
        g.assert_called_once()
        with patch.object(tg, 'gemini_json', side_effect=RuntimeError('down')), quiet():
            self.assertEqual(tg.vet_images('t', imgs), imgs)

    def jpeg(self, color):
        from PIL import Image as _Image
        buf = io.BytesIO(); _Image.new('RGB', (300, 200), color).save(buf, 'JPEG'); return buf.getvalue()

    def test_recent_topics_go_into_prompt(self):
        seen = ['https://gamemag.ru/news/1/silent-hill-new-waves', 'title:Konami готовит новые волны Silent Hill']
        prompt = tg.selection_prompt('games', seen)
        self.assertIn('УЖЕ опубликованы', prompt)
        self.assertIn('Konami готовит новые волны Silent Hill', prompt)
        self.assertIn('silent hill new waves', prompt)
        self.assertLess(prompt.index('УЖЕ опубликованы'), prompt.rindex('Новости:'))
        self.assertNotIn('УЖЕ опубликованы', tg.selection_prompt('games', []))

    def test_title_saved_and_ignored_by_counters(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'seen.json'
            tg.save_history(state, [], 'https://e.com/a', title='Заголовок  новости')
            seen = json.loads(state.read_text(encoding='utf-8'))
        self.assertEqual(seen, ['https://e.com/a', 'title:Заголовок новости'])
        self.assertEqual(tg.history_links(seen), {'https://e.com/a'})
        self.assertEqual(tg.published_count(seen), 1)

    def test_cinema_prioritizes_franchises(self):
        self.assertIn('крупные франшизы', tg.TOPICS['cinema'][1])

    def test_nearby_images_after_h1(self):
        page = (b'<img src="/logo.png"><h1>T</h1><img src="/files/main_1024.jpg">'
                b'<img data-src="/files/poster.jpg" src="data:image/gif;base64,AAA">')
        with patch.object(tg.news, 'http', return_value=page):
            self.assertEqual(tg.nearby_images('https://e.com/n'),
                             ['https://e.com/files/main_1024.jpg', 'https://e.com/files/poster.jpg'])

    def test_drop_duplicates_removes_same_event(self):
        cands = [{'index': 0, 'link': 'A', 'title': 'Мстители без Соколиного глаза'},
                 {'index': 1, 'link': 'B', 'title': 'Новый трейлер Battlefield'}]
        with patch.object(tg, 'gemini_json', return_value={'duplicates': [0]}), quiet():
            rest, dups = tg.drop_duplicates(cands, ['Jeremy Renner says Avengers will lose without Hawkeye'])
        self.assertEqual(([c['link'] for c in rest], dups), (['B'], ['A']))
        self.assertEqual(rest[0]['index'], 0)

    def test_drop_duplicates_keyword_fallback(self):
        cands = [{'index': 0, 'link': 'A', 'title': 'Konami планирует вторую и третью волны Silent Hill'},
                 {'index': 1, 'link': 'B', 'title': 'Анонсирован ремейк Max Payne'}]
        with patch.object(tg, 'gemini_json', side_effect=RuntimeError('down')), quiet():
            rest, dups = tg.drop_duplicates(cands, ['Konami готовит вторую и третью волны Silent Hill'])
        self.assertEqual(dups, ['A'])

    def test_main_skips_repeats_and_remembers_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'seen.json'
            state.write_text(json.dumps(['title:Старая новость']), encoding='utf-8')
            dup = {'link': 'https://e.com/dup', 'index': 0, 'title': 'повтор'}
            with patch('sys.argv', ['telegram_post.py']), patch.object(tg, 'SEEN_FILE', state), \
                 patch.object(tg, 'check_channel', return_value='@c'), patch.object(tg, 'fresh_for', return_value=[dup]), \
                 patch.object(tg, 'drop_duplicates', return_value=([], ['https://e.com/dup'])), \
                 patch.object(tg, 'publish') as pub, quiet():
                tg.main()
            pub.assert_not_called()
            self.assertIn('skip:https://e.com/dup', json.loads(state.read_text(encoding='utf-8')))

    def test_bigger_versions(self):
        self.assertEqual(tg.bigger_versions('https://deadline.com/wp-content/uploads/a.jpg?w=1024'),
                         ['https://deadline.com/wp-content/uploads/a.jpg'])
        self.assertEqual(tg.bigger_versions('https://variety.com/x.jpg?w=1000&h=563&crop=1&resize=681%2C454'),
                         ['https://variety.com/x.jpg'])
        self.assertIn('https://i.playground.ru/e/ID.webp?1920xauto', tg.bigger_versions('https://i.playground.ru/p/ID.webp?420xauto'))
        self.assertIn('https://www.kinonews.ru/insimgs/big/1.webp', tg.bigger_versions('https://www.kinonews.ru/insimgs/middle/1.webp'))
        self.assertIn('https://kg-portal.ru/img/1/main_2x.jpg', tg.bigger_versions('https://kg-portal.ru/img/1/main.jpg'))
        self.assertEqual(tg.bigger_versions('https://e.com/a.jpg?id=5'), [])
        self.assertIn('https://cdn.mos.cms.futurecdn.net/ID-1920-80.jpg', tg.bigger_versions('https://cdn.mos.cms.futurecdn.net/ID-1200-80.jpg'))

    def test_keeps_largest_of_same_picture(self):
        from PIL import Image as _Image, ImageDraw
        def jpeg(size):
            im = _Image.new('RGB', size, 'white'); ImageDraw.Draw(im).rectangle([0, 0, size[0] // 2, size[1]], fill='black')
            buf = io.BytesIO(); im.save(buf, 'JPEG'); return buf.getvalue()
        small, large = jpeg((420, 237)), jpeg((1920, 1080))
        with patch.object(tg.news, 'page_images', return_value=[]), patch.object(tg, 'nearby_images', return_value=[]), \
             patch.object(tg.news, 'image_urls', return_value=['s', 'l']), patch.object(tg, 'bigger_versions', return_value=[]), \
             patch.object(tg.news, 'download_jpeg', side_effect=[small, large]), \
             patch.object(tg, 'vet_images', side_effect=lambda t, imgs: imgs):
            self.assertEqual(tg.pictures({'link': 'x'}), [large])

    def test_voice_files_go_into_format_prompt(self):
        seen = {}
        def fake(parts, schema, timeout=90):
            seen['prompt'] = parts[0]['text']
            return {'post': '<b>Заголовок</b>\n\nТекст'}
        with patch.object(tg, 'article_text', return_value='источник'), patch.object(tg, 'gemini_json', side_effect=fake):
            tg.tg_format({'link': 'l'}, 'draft')
        self.assertTrue(tg.VOICE and tg.ABOUT_ME)
        self.assertIn('Voice Profile', seen['prompt'])
        self.assertIn('Без вопросов к читателю', seen['prompt'])

    def test_sanitize_turns_br_and_p_into_newlines(self):
        self.assertEqual(tg.sanitize_tg_html('<b>Заг</b><br><br>Что известно:<br/>1. <b>GTA 6</b><p>Текст</p>'),
                         '<b>Заг</b>\n\nЧто известно:\n1. <b>GTA 6</b>\nТекст')

    def test_card_data_needs_list_like_news(self):
        rows = [{'icon': '🎯', 'text': 'пункт'}] * 4
        with patch.object(tg, 'article_text', return_value='x' * 400), \
             patch.object(tg, 'gemini_json', return_value={'use_card': True, 'title': 'Violet', 'tags': ['Deadlock'], 'rows': rows}):
            self.assertEqual(len(tg.card_data({'link': 'l'})['rows']), 4)
        with patch.object(tg, 'article_text', return_value='x' * 400), \
             patch.object(tg, 'gemini_json', return_value={'use_card': False}):
            self.assertIsNone(tg.card_data({'link': 'l'}))
        with patch.object(tg, 'article_text', return_value='коротко'):
            self.assertIsNone(tg.card_data({'link': 'l'}))

    def test_main_table_post_via_rich_message(self):
        table = {'title': 'Violet', 'tags': ['Deadlock'], 'rows': [{'icon': '🎯', 'text': 'пункт <b>1</b>'}] * 3}
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'seen.json'
            state.write_text('[]', encoding='utf-8')
            pick = {'link': 'https://e.com/n', 'index': 0, 'title': 'T'}
            with patch('sys.argv', ['telegram_post.py']), patch.object(tg, 'SEEN_FILE', state), \
                 patch.object(tg, 'check_channel', return_value='@c'), patch.object(tg, 'drop_duplicates', side_effect=lambda c, r: (c, [])), \
                 patch.object(tg, 'fresh_for', return_value=[pick]), patch.object(tg.news, 'write_post', return_value=(pick, 'T')), \
                 patch.object(tg, 'pictures', return_value=[b'p1', b'p2']), patch.object(tg, 'trailer_url', return_value=None), \
                 patch.object(tg, 'card_data', return_value=table), \
                 patch.object(tg, 'tg_format', return_value='<b>Заголовок</b>\n\nСуть.') as fmt, \
                 patch.object(tg, 'api', return_value={'message_id': 5}) as api, quiet():
                tg.main()
            method, fields, files = api.call_args.args
            self.assertEqual(method, 'sendRichMessage')
            rich = json.loads(fields['rich_message'])
            self.assertIn('<tg-slideshow><img src="tg://photo?id=p0"/><img src="tg://photo?id=p1"/></tg-slideshow>', rich['html'])
            self.assertIn('<table bordered><tr><td align="center" valign="middle">🎯</td><td>пункт <b>1</b></td></tr>', rich['html'])
            self.assertLess(rich['html'].index('Заголовок'), rich['html'].index('<table'))
            self.assertLess(rich['html'].index('<table'), rich['html'].index('Суть.'))
            self.assertEqual(rich['media'][1], {'id': 'p1', 'media': {'type': 'photo', 'media': 'attach://p1'}})
            self.assertEqual(files, {'p0': b'p1', 'p1': b'p2'})
            self.assertEqual(fmt.call_args.kwargs['style'], tg.CARD_STYLE)
            self.assertIn(f'card:{tg.moscow_today()}:https://e.com/n', json.loads(state.read_text(encoding='utf-8')))

    def test_rich_rejected_falls_back_to_album(self):
        table = {'title': 'V', 'tags': [], 'rows': [{'icon': '1', 'text': 'x'}] * 3}
        calls = []
        def fake_api(method, fields=None, files=None):
            calls.append(method)
            if method == 'sendRichMessage':
                raise RuntimeError('Telegram sendRichMessage: HTTP 400. Проверьте токен')
            return [{'message_id': 1}]
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'seen.json'
            state.write_text('[]', encoding='utf-8')
            pick = {'link': 'https://e.com/n', 'index': 0, 'title': 'T'}
            with patch('sys.argv', ['telegram_post.py']), patch.object(tg, 'SEEN_FILE', state), \
                 patch.object(tg, 'check_channel', return_value='@c'), patch.object(tg, 'drop_duplicates', side_effect=lambda c, r: (c, [])), \
                 patch.object(tg, 'fresh_for', return_value=[pick]), patch.object(tg.news, 'write_post', return_value=(pick, 'T')), \
                 patch.object(tg, 'pictures', return_value=[b'p1', b'p2']), patch.object(tg, 'trailer_url', return_value=None), \
                 patch.object(tg, 'card_data', return_value=table), patch.object(tg, 'tg_format', return_value=None), \
                 patch.object(tg, 'api', side_effect=fake_api), quiet():
                tg.main()
        self.assertEqual(calls, ['sendRichMessage', 'sendMediaGroup'])

    def test_rich_cell_escapes_text(self):
        self.assertEqual(tg.rich_cell('<b>ок</b> <img src=x>'), '<b>ок</b> &lt;img src=x&gt;')

    def test_article_text_reads_list_items(self):
        page = '<h1>T</h1><div class="article-body"><p>Вступление про героя и обновление игры, достаточно длинное.</p>' \
               '<ul><li>Первая способность: оживляет 3 пули и позволяет управлять ими в полёте.</li>' \
               '<li>Вторая способность: кисть оставляет след, союзники скользят дальше.</li></ul></div>'
        with patch.object(tg.news, 'http', return_value=page.encode()):
            text = tg.article_text('l')
        self.assertIn('Первая способность', text)
        self.assertIn('Вторая способность', text)

    def test_publish_link_forces_table(self):
        table = {'title': 'Violet', 'tags': [], 'rows': [{'icon': '🎯', 'text': 'x'}] * 3}
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'seen.json'
            with patch.object(tg, 'SEEN_FILE', state), patch.object(tg, 'page_title', return_value='Violet в Deadlock'), \
                 patch.object(tg, 'article_text', return_value='текст'), \
                 patch.object(tg.news, 'write_post', side_effect=lambda c: (c[0], 'T')), \
                 patch.object(tg, 'pictures', return_value=[b'p']), patch.object(tg, 'card_data', return_value=table) as cd, \
                 patch.object(tg, 'tg_format', return_value=None), patch.object(tg, 'publish_rich', return_value={'message_id': 9}) as rich, quiet():
                tg.publish_link('@c', 'https://e.com/violet')
            self.assertTrue(cd.call_args.kwargs['force'])
            rich.assert_called_once()
            seen = json.loads(state.read_text(encoding='utf-8'))
            self.assertIn('https://e.com/violet', seen)
            self.assertIn('title:Violet в Deadlock', seen)

    def test_delete_mode(self):
        with patch('sys.argv', ['telegram_post.py', '--delete', '196, 197']), patch.object(tg, 'check_channel', return_value='@c'), \
             patch.object(tg, 'api', return_value=True) as api, quiet():
            tg.main()
        self.assertEqual([c.args for c in api.call_args_list],
                         [('deleteMessage', {'chat_id': '@c', 'message_id': '196'}), ('deleteMessage', {'chat_id': '@c', 'message_id': '197'})])

    def test_publish_link_dry_run_publishes_nothing(self):
        table = {'title': 'Violet', 'tags': [], 'rows': [{'icon': '🎯', 'text': 'x'}] * 3}
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'seen.json'
            with patch.object(tg, 'SEEN_FILE', state), patch.object(tg, 'page_title', return_value='Violet'), \
                 patch.object(tg, 'article_text', return_value='текст'), patch.object(tg.news, 'write_post', side_effect=lambda c: (c[0], 'T')), \
                 patch.object(tg, 'pictures', return_value=[b'p']), patch.object(tg, 'card_data', return_value=table), \
                 patch.object(tg, 'tg_format', return_value=None), patch.object(tg, 'api') as api, quiet():
                self.assertEqual(tg.publish_link('@c', 'https://e.com/v', dry=True), [])
            api.assert_not_called()
            self.assertFalse(state.exists())

    def test_card_data_falls_back_to_article_title(self):
        rows = [{'icon': '🎯', 'text': 'пункт'}] * 3
        with patch.object(tg, 'article_text', return_value='x' * 400), \
             patch.object(tg, 'gemini_json', return_value={'use_card': False, 'title': '', 'tags': [], 'rows': rows}):
            data = tg.card_data({'link': 'l', 'title': 'Виолетта в Deadlock'}, force=True)
        self.assertEqual(data['title'], 'Виолетта в Deadlock')

    @patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': 'secret-token'})
    def test_429_waits_and_retries(self):
        busy = urllib.error.HTTPError('u', 429, 'Too Many', {}, io.BytesIO(b'{"ok":false,"parameters":{"retry_after":7}}'))
        self.addCleanup(busy.close)
        with patch.object(tg.news, 'http', side_effect=[busy, b'{"ok":true,"result":{"message_id":3}}']), \
             patch.object(tg.time, 'sleep') as sleep, quiet():
            self.assertEqual(tg.api('sendMessage', {'chat_id': '@c'}), {'message_id': 3})
        sleep.assert_called_once_with(8)


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


if __name__ == '__main__':
    unittest.main()


class GeminiRetryPayloadTest(unittest.TestCase):
    def test_retry_after_error_resends_original_payload(self):
        import io
        import urllib.error
        from unittest.mock import patch
        import post as news
        sent = []

        def fake_http(url, data=None, headers=None, timeout=20):
            sent.append(data)
            if len(sent) == 1:
                raise urllib.error.HTTPError(url, 503, 'x', {}, io.BytesIO(b'{"error": {"code": 503}}'))
            return b'{"candidates": [{"content": {"parts": [{"text": "{\\"ok\\": 1}"}]}}]}'

        with patch.object(news, 'http', side_effect=fake_http), patch('time.sleep'), \
             patch.dict('os.environ', {'GEMINI_API_KEY': 'k'}):
            self.assertEqual(tg.gemini_json([{'text': 'hi'}], {'type': 'OBJECT'}), {'ok': 1})
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0], sent[1])
        self.assertNotIn(b'"error"', sent[1])
