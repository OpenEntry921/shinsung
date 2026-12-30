from datetime import timedelta
from unittest.mock import Mock, patch

import requests

from django.test import Client, TestCase, override_settings
from django.utils import timezone

from .access import OPERATOR_POLICY_FIELDS, POLICY_FIELDS
from .models import Challenge, Member, Post, RateBucket
from .testing import approve

LOGIN = '/board/auth/'
VERIFY = '/board/verify/'


@override_settings(MEMBER_BOARD_ENABLED=True, SECURE_SSL_REDIRECT=False, DEV=True,
                   **{name: '가상 운영 설정' if name in OPERATOR_POLICY_FIELDS else '' for name in POLICY_FIELDS})
class BoardAuthenticationTests(TestCase):
    def setUp(self):
        self.member = Member.objects.create(name='가상 교인', phone='01000000001', synthetic=True)
        self.application = approve(self.member)
        self.client.get(LOGIN)
        self.sender = self.enterContext(patch('portal.board_auth.send_sms', return_value=True))

    def request_code(self, **changes):
        return self.client.post(LOGIN, {
            'name': self.member.name, 'phone': '010-0000-0001', 'acknowledged': 'yes', **changes,
        })

    def code(self):
        return self.sender.call_args.args[1]

    @override_settings(DEV=False, SMS_API_KEY='test-key', SMS_API_SECRET='test-secret',
                       SMS_SENDER='01000000000')
    def test_production_request_uses_operator_and_sms_settings_only(self):
        Member.objects.filter(pk=self.member.pk).update(synthetic=False)
        for setting in (*OPERATOR_POLICY_FIELDS, 'SMS_API_KEY', 'SMS_API_SECRET', 'SMS_SENDER'):
            with self.subTest(setting=setting), override_settings(**{setting: ''}):
                self.assertRedirects(self.request_code(), VERIFY)
                self.sender.assert_not_called()
                RateBucket.objects.all().delete()
        self.assertRedirects(self.request_code(), VERIFY)
        self.sender.assert_called_once()
        self.assertRedirects(self.client.post(VERIFY, {'code': self.code()}), '/posts/')

    def test_diagnostics_leave_response_generic_and_omit_identity(self):
        with self.assertLogs('portal.board_sms', level='INFO') as logs:
            self.assertRedirects(self.request_code(), VERIFY)
            self.assertRedirects(self.request_code(), VERIFY)
        self.assertEqual(logs.output, [
            'INFO:portal.board_sms:board_sms stage=challenge_ready',
            'INFO:portal.board_sms:board_sms stage=rate_limited',
        ])
        RateBucket.objects.all().delete()
        with self.assertLogs('portal.board_sms', level='INFO') as logs:
            self.assertRedirects(self.request_code(name='불일치'), VERIFY)
        self.assertEqual(logs.output, ['INFO:portal.board_sms:board_sms stage=roster_no_match'])

    @override_settings(DEV=False, SMS_API_KEY='test-key', SMS_API_SECRET='test-secret',
                       SMS_SENDER='01000000000')
    def test_provider_failures_log_only_the_stage_and_codes_stay_unusable(self):
        from .security import send_sms

        Member.objects.filter(pk=self.member.pk).update(synthetic=False)
        self.sender.side_effect = send_sms
        outcomes = (
            (Mock(status_code=403), None, 'provider_http_rejected'),
            (Mock(status_code=200, **{'json.return_value': {'statusCode': '9999'}}), None, 'provider_message_rejected'),
            (Mock(status_code=200, **{'json.side_effect': requests.exceptions.JSONDecodeError('bad', 'x', 0)}),
             None, 'provider_response_invalid'),
            (None, requests.Timeout('synthetic error details'), 'provider_transport_error'),
        )
        for response, exception, stage in outcomes:
            with self.subTest(stage=stage):
                RateBucket.objects.all().delete()
                with patch('portal.security.requests.post', return_value=response, side_effect=exception):
                    with self.assertLogs('portal.board_sms', level='INFO') as logs:
                        self.assertRedirects(self.request_code(), VERIFY)
                self.assertEqual(logs.output, [f'INFO:portal.board_sms:board_sms stage={stage}'])
                self.assertFalse(Challenge.objects.filter(used=False).exists())

    def test_home_to_real_name_post_and_logout(self):
        self.assertContains(self.client.get('/'), f'href="{LOGIN}"')
        self.assertEqual(self.client.get('/posts/').status_code, 403)
        self.assertRedirects(self.request_code(), VERIFY)
        before = self.client.session.session_key
        self.assertRedirects(self.client.post(VERIFY, {'code': self.code()}), '/posts/')
        self.assertNotEqual(self.client.session.session_key, before)
        self.assertNotIn('member_id', self.client.session)
        self.assertRedirects(self.client.get(LOGIN), '/posts/')
        self.assertContains(self.client.get('/'), 'href="/posts/">대화마당 들어가기')
        form = self.client.get('/posts/new/')
        self.assertContains(form, '명부에 등록된 실명이 인증된 교인에게 표시됩니다')
        self.client.post('/posts/new/', {'title': '가상 질문', 'body': '질문 본문', 'author_name': '조작'})
        post = Post.objects.get()
        self.assertEqual(post.author_name, self.member.name)
        detail = f'/posts/{post.pk}/'
        self.assertContains(self.client.get(detail), self.member.name)
        self.assertNotContains(self.client.get(detail), self.member.phone)
        for home in (self.client.get('/'), Client().get('/')):
            self.assertNotContains(home, post.title)
            self.assertNotContains(home, self.member.name)
        self.assertEqual(Client().get(detail).status_code, 403)
        self.assertEqual(self.client.get('/requests/').status_code, 403)
        self.assertEqual(self.client.get('/comments/E01/').status_code, 403)
        self.assertRedirects(self.client.get('/admin/'), '/admin/login/', fetch_redirect_response=False)
        self.client.post('/logout/')
        self.assertEqual(self.client.get(detail).status_code, 403)
        self.assertEqual(self.client.post(VERIFY, {'code': self.code()}).status_code, 400)

    def test_mismatch_shared_number_and_unapproved_have_identical_response(self):
        expected = self.request_code(name='불일치')
        self.assertEqual((expected.status_code, expected.url), (302, VERIFY))
        RateBucket.objects.all().delete()
        other = Member.objects.create(name='다른 교인', phone=self.member.phone, synthetic=True)
        shared = self.request_code()
        self.assertEqual((shared.status_code, shared.url, shared.content),
                         (expected.status_code, expected.url, expected.content))
        other.delete()
        RateBucket.objects.all().delete()
        self.application.delete()
        self.assertRedirects(self.request_code(), VERIFY)
        self.sender.assert_not_called()

    def test_attempt_limit_expiry_and_browser_binding(self):
        self.request_code()
        code = self.code()
        challenge = Challenge.objects.get()
        self.assertNotEqual(challenge.digest, code)
        other = Client()
        other.get(LOGIN)
        self.assertEqual(other.post(VERIFY, {'code': code}).status_code, 400)
        wrong = '000000' if code != '000000' else '000001'
        for _ in range(5):
            self.assertEqual(self.client.post(VERIFY, {'code': wrong}).status_code, 400)
        self.assertEqual(self.client.post(VERIFY, {'code': code}).status_code, 400)
        Challenge.objects.update(attempts=0, expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.client.post(VERIFY, {'code': code}).status_code, 400)

    def test_resend_replaces_old_code_and_failure_leaves_no_usable_challenge(self):
        with patch('portal.board_auth.secrets.randbelow', return_value=123456):
            self.request_code()
            old = self.code()
            self.request_code()
            self.assertEqual(self.sender.call_count, 1)
            RateBucket.objects.update(start=timezone.now() - timedelta(seconds=61))
            self.request_code()
        self.assertNotEqual(old, self.code())
        self.assertEqual(self.client.post(VERIFY, {'code': old}).status_code, 400)
        self.sender.return_value = False
        RateBucket.objects.update(start=timezone.now() - timedelta(seconds=61))
        self.assertRedirects(self.request_code(), VERIFY)
        self.assertEqual(self.client.post(VERIFY, {'code': self.code()}).status_code, 400)

    def test_consumption_and_revocation(self):
        self.request_code()
        from .board_auth import BROWSER_KEY, consume
        browser = self.client.session[BROWSER_KEY]
        self.assertRedirects(self.client.post(VERIFY, {'code': self.code()}), '/posts/')
        self.assertIsNone(consume(browser, self.code()))
        self.application.delete()
        self.assertEqual(self.client.get('/posts/').status_code, 403)

    def test_deactivation_invalidates_board_session(self):
        self.request_code()
        self.client.post(VERIFY, {'code': self.code()})
        self.member.active = False
        self.member.save()
        self.assertEqual(self.client.get('/posts/').status_code, 403)


@override_settings(MEMBER_BOARD_ENABLED=False, SECURE_SSL_REDIRECT=False)
class BoardUnavailableTests(TestCase):
    def test_disabled_for_visitors_members_and_staff(self):
        from django.contrib.auth import get_user_model

        from .testing import member_session

        member = Member.objects.create(name='가상 교인', phone='01000000001', synthetic=True)
        post = Post.objects.create(member=member, author_name=member.name, title='보존할 질문', body='본문')
        normal_member = Client()
        member_session(normal_member, member)
        staff = Client()
        staff.force_login(get_user_model().objects.create_user(username='board-test-staff', is_staff=True))
        paths = (LOGIN, VERIFY, '/posts/', '/posts/?q=질문', '/posts/new/', f'/posts/{post.pk}/',
                 f'/posts/{post.pk}/edit/', f'/posts/{post.pk}/delete/')
        with patch('portal.board_auth.send_sms') as sender:
            for client in (self.client, normal_member, staff):
                home = client.get('/')
                self.assertNotContains(home, f'href="{LOGIN}"')
                self.assertNotContains(home, 'href="/posts/"')
                for path in paths:
                    for method in (client.get, client.post):
                        with self.subTest(method=method.__name__, path=path):
                            response = method(path)
                            self.assertContains(response, '교인 질문 게시판은 현재 이용할 수 없습니다', status_code=503)
                            self.assertContains(response, 'href="/">홈으로 돌아가기', status_code=503)
            sender.assert_not_called()
        post.refresh_from_db()
        self.assertEqual(post.title, '보존할 질문')
        self.assertIsNone(post.deleted_at)
        self.assertFalse(Challenge.objects.exists())
        self.assertNotIn('board_identity', self.client.session)


    @override_settings(PUBLIC_READ_ONLY=True, MEMBER_BOARD_ENABLED=True)
    def test_public_read_only_blocks_old_sessions_and_static_reels(self):
        from .testing import member_session

        member = Member.objects.create(name='가상 교인', phone='01000000001', synthetic=True)
        previous_member = Client()
        member_session(previous_member, member)
        session = previous_member.session
        session['board_identity'] = [str(member.pk), member.session_version, 4102444800]
        session.save()
        with patch('portal.board_auth.send_sms') as sender:
            for client in (self.client, previous_member):
                for path in ('/', '/church-bylaws/', '/cases/material/E01/', '/policy/'):
                    response = client.get(path)
                    self.assertEqual(response.status_code, 200)
                    for fragment in ('/board/auth/', '신사모 대화마당', '<video', '의견 등록'):
                        self.assertNotContains(response, fragment)
                for path in (LOGIN, VERIFY, '/posts/', '/posts/1/comments/'):
                    self.assertEqual(client.get(path).status_code, 503)
                    self.assertEqual(client.post(path).status_code, 503)
                for path in ('/comments/E01/', '/comment-link/1/', '/requests/'):
                    self.assertEqual(client.post(path).status_code, 403)
                for filename in ('daily-participation.mp4', 'daily-participation.jpg',
                                 'daily-participation.abcdef012345.mp4'):
                    response = client.get('/static/portal/videos/' + filename)
                    self.assertEqual(response.status_code, 404)
                    self.assertEqual(response['Cache-Control'], 'no-store')
            sender.assert_not_called()
