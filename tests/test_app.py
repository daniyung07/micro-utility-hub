"""Comprehensive integration and adversarial QA tests for Micro-Utility Hub."""

import base64
import io
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

from app import create_app, db
from app.blueprints.downloader import service as dl_service
from app.models import Post, ShortLink, Task, User
from app.utils import is_path_within, is_safe_http_url, sanitize_filename


def make_test_png_data_uri() -> str:
    buf = io.BytesIO()
    img = Image.new('RGBA', (64, 64), (37, 99, 235, 255))
    img.save(buf, format='PNG')
    encoded = base64.b64encode(buf.getvalue()).decode('ascii')
    return f'data:image/jpeg;base64,{encoded}'


class BaseAppTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, 'test.db')
        dl_service.reset_state()
        self.app = create_app({
            'TESTING': True,
            'WTF_CSRF_ENABLED': False,
            'SQLALCHEMY_DATABASE_URI': f'sqlite:///{self.db_path}',
            'SECRET_KEY': 'test-secret-key',
        })
        self.app.instance_path = os.path.join(self.tmp_dir.name, 'instance')
        os.makedirs(self.app.instance_path, exist_ok=True)
        self.client = self.app.test_client()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
        dl_service.reset_state()
        self.tmp_dir.cleanup()

    def register(self, username='alice', email='alice@example.com', password='password123'):
        return self.client.post('/auth/register', data={
            'username': username,
            'email': email,
            'password': password,
            'confirm_password': password,
        }, follow_redirects=True)

    def login(self, email='alice@example.com', password='password123', query=''):
        return self.client.post(f'/auth/login{query}', data={
            'email': email,
            'password': password,
        }, follow_redirects=False)

    def logout(self):
        return self.client.get('/auth/logout', follow_redirects=True)


class CoreAndSecurityTests(BaseAppTestCase):
    def test_public_pages_and_404(self):
        for path in ('/', '/home', '/about', '/auth/login', '/auth/register'):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, f'Expected 200 on {path}')
            self.assertIn(b'parallax-viewport', resp.data)

        resp_404 = self.client.get('/definitely-does-not-exist')
        self.assertEqual(resp_404.status_code, 404)
        self.assertIn(b'404', resp_404.data)

        fav = self.client.get('/favicon.ico')
        self.assertEqual(fav.status_code, 200)
        self.assertIn(b'svg', fav.data)

    def test_csrf_enforced_when_enabled(self):
        csrf_app = create_app({
            'TESTING': True,
            'WTF_CSRF_ENABLED': True,
            'SQLALCHEMY_DATABASE_URI': f'sqlite:///{self.db_path}',
            'SECRET_KEY': 'csrf-test-key',
        })
        csrf_client = csrf_app.test_client()
        with csrf_app.app_context():
            user = User(username='csrfuser', email='csrf@example.com')
            user.set_password('password123')
            db.session.add(user)
            db.session.commit()
            user_id = user.id

        with csrf_client.session_transaction() as sess:
            sess['_user_id'] = str(user_id)

        for endpoint in (
            '/blog/post/1/delete',
            '/tasks/1/complete',
            '/tasks/1/delete',
            '/links/1/delete',
            '/downloader/initiate/fakekey',
            '/downloader/cancel/fakekey',
            '/downloader/delete-file/video.mp4',
        ):
            resp = csrf_client.post(endpoint)
            self.assertEqual(resp.status_code, 400, f'Expected CSRF 400 on {endpoint}')

    def test_auth_open_redirect_blocked(self):
        self.register()
        evil = self.login(query='?next=https://evil.example/steal')
        self.assertEqual(evil.status_code, 302)
        self.assertTrue(evil.headers['Location'].endswith('/home') or evil.headers['Location'] == '/')
        self.logout()

        evil_scheme_rel = self.login(query='?next=//evil.example/steal')
        self.assertEqual(evil_scheme_rel.status_code, 302)
        self.assertNotIn('evil.example', evil_scheme_rel.headers['Location'])

    def test_auth_case_normalization_and_password_reset(self):
        self.register(username='Alice', email='ALICE@Example.com')
        dup = self.register(username='alice', email='alice2@example.com')
        self.assertIn(b'already exists', dup.data)

        self.login(email='alice@example.com', password='password123')
        self.logout()

        with self.app.app_context():
            user = User.query.filter_by(username='alice').first()
            token = user.get_reset_token()

        bad_reset = self.client.get('/auth/reset_password/bad-token', follow_redirects=True)
        self.assertIn(b'invalid or expired', bad_reset.data)

        good_reset = self.client.post(f'/auth/reset_password/{token}', data={
            'password': 'newpassword123',
            'confirm_password': 'newpassword123',
        }, follow_redirects=True)
        self.assertIn(b'password has been reset', good_reset.data)

        old_login = self.login(email='alice@example.com', password='password123')
        self.assertEqual(old_login.status_code, 200)
        new_login = self.login(email='alice@example.com', password='newpassword123')
        self.assertEqual(new_login.status_code, 302)

    def test_profile_uniqueness_and_rgba_avatar(self):
        self.register(username='alice', email='alice@example.com')
        self.register(username='bob', email='bob@example.com')
        self.login(email='alice@example.com')

        # Attempting to take Bob's email/username in different case should fail cleanly
        conflict = self.client.post('/auth/profile', data={
            'username': 'BOB',
            'email': 'alice@example.com',
            'country': 'Nigeria',
            'state': 'Lagos',
            'image_data_uri': '',
        }, follow_redirects=True)
        self.assertIn(b'already taken', conflict.data)

        # Updating with RGBA data URI saved as .jpg should not crash Pillow
        ok = self.client.post('/auth/profile', data={
            'username': 'alice',
            'email': 'alice@example.com',
            'country': 'Nigeria',
            'state': 'Lagos',
            'image_data_uri': make_test_png_data_uri(),
        }, follow_redirects=True)
        self.assertEqual(ok.status_code, 200)
        self.assertIn(b'updated successfully', ok.data)

        # Clean up generated avatar file
        with self.app.app_context():
            alice = User.query.filter_by(username='alice').first()
            pic = alice.image_file
            self.assertNotEqual(pic, 'default.jpg')
            pic_path = os.path.join(self.app.root_path, 'static', 'profile_pics', pic)
            if os.path.exists(pic_path):
                os.remove(pic_path)

    def test_blog_tasks_shortener_and_ownership(self):
        self.register(username='alice', email='alice@example.com')
        self.register(username='bob', email='bob@example.com')

        # Alice creates post, task, short link
        self.login(email='alice@example.com')
        resp_post = self.client.post('/blog/post/new', data={
            'title': 'Hello World',
            'content': 'Testing micro utility hub',
        }, follow_redirects=False)
        self.assertEqual(resp_post.status_code, 302)
        self.assertIn('/blog/post/', resp_post.headers['Location'])
        self.assertIn('/view', resp_post.headers['Location'])

        # Blog search works
        search_resp = self.client.get('/blog/?search=utility')
        self.assertIn(b'Hello World', search_resp.data)

        # Task create & toggle
        self.client.post('/tasks/new', data={'title': 'Ship refactor', 'content': 'Verify all routes'})
        with self.app.app_context():
            post = Post.query.first()
            task = Task.query.first()
            post_id, task_id = post.id, task.id

        self.client.post(f'/tasks/{task_id}/complete')
        with self.app.app_context():
            self.assertTrue(db.session.get(Task, task_id).completed)

        # Shortener rejects unsafe schemes and allows per-user duplicates
        bad_url = self.client.post('/links/create', data={'original_url': 'javascript:alert(1)'})
        self.assertEqual(bad_url.status_code, 200)
        self.assertIn(b'http:// or https://', bad_url.data)

        self.client.post('/links/create', data={'original_url': 'https://example.com/page'})
        dup_link = self.client.post('/links/create', data={'original_url': 'https://example.com/page'}, follow_redirects=True)
        self.assertIn(b'already been shortened', dup_link.data)

        with self.app.app_context():
            link = ShortLink.query.first()
            code, link_id = link.short_url, link.id

        # Redirect increments clicks
        redir = self.client.get(f'/links/{code}')
        self.assertEqual(redir.status_code, 302)
        self.assertEqual(redir.headers['Location'], 'https://example.com/page')
        with self.app.app_context():
            self.assertEqual(db.session.get(ShortLink, link_id).clicks, 1)

        # Shortener index renders /links/ prefix (not legacy /r/)
        links_page = self.client.get('/links/')
        self.assertIn(f'/links/{code}'.encode(), links_page.data)
        self.assertNotIn(f'/r/{code}'.encode(), links_page.data)

        # Switch to Bob and verify cross-user authorization blocks every action
        self.logout()
        self.login(email='bob@example.com')

        edit_post = self.client.post(f'/blog/post/{post_id}/edit', data={'title': 'Hacked', 'content': 'No'}, follow_redirects=True)
        self.assertIn(b'not authorized', edit_post.data)
        del_post = self.client.post(f'/blog/post/{post_id}/delete', follow_redirects=True)
        self.assertIn(b'not authorized', del_post.data)

        tog_task = self.client.post(f'/tasks/{task_id}/complete', follow_redirects=True)
        self.assertIn(b'not authorized', tog_task.data)
        del_task = self.client.post(f'/tasks/{task_id}/delete', follow_redirects=True)
        self.assertIn(b'not authorized', del_task.data)

        del_link = self.client.post(f'/links/{link_id}/delete', follow_redirects=True)
        self.assertIn(b'not authorized', del_link.data)

        # Bob can shorten the same URL independently without colliding with Alice
        bob_link = self.client.post('/links/create', data={'original_url': 'https://example.com/page'}, follow_redirects=True)
        self.assertIn(b'Success! Your short link is ready', bob_link.data)


class DownloaderSecurityAndLogicTests(BaseAppTestCase):
    def test_url_and_path_helpers(self):
        self.assertTrue(is_safe_http_url('https://youtube.com/shorts/UCLZJfqj5Z4', allow_private_hosts=False))
        self.assertFalse(is_safe_http_url('file:///etc/passwd', allow_private_hosts=False))
        self.assertFalse(is_safe_http_url('http://127.0.0.1:5000/', allow_private_hosts=False))
        self.assertFalse(is_safe_http_url('http://localhost/admin', allow_private_hosts=False))
        self.assertFalse(is_safe_http_url('http://169.254.169.254/latest/meta-data', allow_private_hosts=False))

        self.assertEqual(sanitize_filename('../../../etc/passwd'), 'etcpasswd')
        self.assertEqual(sanitize_filename('   '), 'video')
        self.assertFalse(is_path_within('/tmp/a', '/tmp/ab/file.mp4'))

    def test_downloader_requires_auth_and_blocks_ssrf(self):
        self.assertEqual(self.client.get('/downloader/download').status_code, 302)
        self.assertEqual(self.client.get('/downloader/my-files').status_code, 302)

        self.register()
        self.login()

        ssrf_resp = self.client.post('/downloader/download', data={'youtube_url': 'http://127.0.0.1:5000/'}, follow_redirects=True)
        self.assertIn(b'valid public http:// or https://', ssrf_resp.data)

    def test_downloader_path_traversal_and_ownership(self):
        self.register(username='alice', email='alice@example.com')
        self.register(username='bob', email='bob@example.com')
        self.login(email='alice@example.com')

        with self.app.app_context():
            alice = User.query.filter_by(username='alice').first()
            alice_id = alice.id
            fake_meta = {
                'title': 'Sample Short',
                'uploader': 'Creator',
                'duration': 42,
                'thumbnail': 'https://i.ytimg.com/vi/UCLZJfqj5Z4/hqdefault.jpg',
                'formats': [
                    {
                        'format_id': '18',
                        'height': 360,
                        'ext': 'mp4',
                        'acodec': 'mp4a.40.2',
                        'vcodec': 'avc1.42001E',
                        'url': 'https://example.com/video.mp4',
                        'filesize': 1024 * 1024 * 2,
                    }
                ],
            }
            with patch('app.blueprints.downloader.service._extract_with_yt_dlp', return_value=fake_meta):
                info = dl_service.fetch_media_options(
                    'https://youtube.com/shorts/UCLZJfqj5Z4',
                    alice_id,
                    self.app,
                )

        self.assertEqual(info['duration_str'], '0:42')
        self.assertGreaterEqual(len(info['options']), 3)
        task_key = info['options'][0]['task_key']

        # Path traversal blocked on get-file & delete-file
        for bad_name in ('../secret.mp4', 'sub/video.mp4', '..\\video.mp4'):
            self.assertEqual(self.client.get(f'/downloader/get-file/{bad_name}').status_code, 400)
            self.assertEqual(self.client.post(f'/downloader/delete-file/{bad_name}').status_code, 400)

        # Bob cannot initiate, inspect, download, or cancel Alice's task_key
        self.logout()
        self.login(email='bob@example.com')
        self.assertEqual(self.client.post(f'/downloader/initiate/{task_key}').status_code, 403)
        self.assertEqual(self.client.get(f'/downloader/status/{task_key}').status_code, 404)
        self.assertEqual(self.client.post(f'/downloader/cancel/{task_key}').status_code, 404)

    def test_friendly_error_messages(self):
        self.assertIn('PROXY_URL', dl_service.format_friendly_error("Sign in to confirm you're not a bot"))
        self.assertIn('expired', dl_service.format_friendly_error("Sign in to confirm you're not a bot", has_cookies=True))
        self.assertIn('PROXY_URL', dl_service.format_friendly_error('HTTP Error 403: Forbidden', is_youtube=True))
        self.assertIn('PROXY_URL', dl_service.format_friendly_error('The downloaded file is empty', is_youtube=True))
        self.assertIn('private', dl_service.format_friendly_error('Private video').lower())
        self.assertIn('age-restricted', dl_service.format_friendly_error('Sign in to confirm your age').lower())
        self.assertIn('authentication', dl_service.format_friendly_error('The web client only works when logged-in. Use --cookies').lower())
        self.assertIn('timed out', dl_service.format_friendly_error('Read timed out.').lower())


if __name__ == '__main__':
    unittest.main()
