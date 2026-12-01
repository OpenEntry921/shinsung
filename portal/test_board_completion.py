from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .access import OPERATOR_POLICY_FIELDS, member_approved
from .models import AccessApplication, Audit, Member, Post, PostComment
from .testing import approve


@override_settings(DEV=True, SECURE_SSL_REDIRECT=False, MEMBER_BOARD_ENABLED=True,
                   **dict.fromkeys(OPERATOR_POLICY_FIELDS, '가상 운영 설정'))
class BoardCompletionTests(TestCase):
    def sign_in(self, client, member):
        client.get('/board/auth/')
        with patch('portal.board_auth.send_sms', return_value=True) as sender:
            self.assertRedirects(client.post('/board/auth/', {
                'name': member.name, 'phone': member.phone, 'acknowledged': 'yes',
            }), '/board/verify/')
            code = sender.call_args.args[1]
        self.assertRedirects(client.post('/board/verify/', {'code': code}), '/posts/')

    def admin_client(self):
        user = get_user_model().objects.create_user(username='approval-admin', is_superuser=True, is_staff=True)
        client = Client()
        client.force_login(user)
        session = client.session
        session['admin_mfa_until'] = timezone.now().timestamp() + 300
        session.save()
        return client

    def test_two_members_write_and_only_owner_can_change_comment(self):
        author = Member.objects.create(name='가상 작성자', phone='01000000001', synthetic=True)
        reader = Member.objects.create(name='가상 댓글 작성자', phone='01000000002', synthetic=True)
        approve(author)
        approve(reader)
        other = Client(REMOTE_ADDR='192.0.2.2')
        self.sign_in(self.client, author)
        self.sign_in(other, reader)
        self.client.post('/posts/new/', {'title': '가상 질문', 'body': '가상 본문'})
        post = Post.objects.get()
        thread = reverse('post', args=[post.pk])
        create = reverse('post_comment_create', args=[post.pk])
        self.assertEqual(Client().post(create, {'body': '가상 미인증 댓글'}).status_code, 403)
        self.assertRedirects(other.post(create, {'body': '가상 답변', 'author_name': '변조'}), thread)
        comment = PostComment.objects.get()
        self.assertEqual(comment.author_name, reader.name)
        self.assertContains(self.client.get(thread), reader.name)
        self.assertNotContains(self.client.get(thread), reader.phone)
        for text in (post.title, reader.name, comment.body, reader.phone):
            self.assertNotContains(Client().get('/'), text)
        edit = reverse('post_comment_edit', args=[post.pk, comment.pk])
        delete = reverse('post_comment_delete', args=[post.pk, comment.pk])
        self.assertEqual(self.client.post(edit, {'body': '가상 변조'}).status_code, 404)
        self.assertEqual(self.client.post(delete).status_code, 404)
        self.assertRedirects(other.post(edit, {'body': '가상 수정 답변'}), thread)
        self.assertContains(other.get(thread), '가상 수정 답변')
        with self.settings(MEMBER_BOARD_ENABLED=False):
            for url in (create, edit, delete):
                self.assertEqual(other.get(url).status_code, 503)
                self.assertEqual(other.post(url).status_code, 503)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.cookies.update(other.cookies)
        self.assertEqual(csrf_client.post(edit, {'body': '가상 CSRF'}).status_code, 403)
        moderator = self.admin_client()
        moderate = reverse('admin:portal_postcomment_change', args=[comment.pk])
        self.assertEqual(moderator.post(moderate, {'hidden': 'on', 'moderation_reason': '가상 조치'}).status_code, 302)
        self.assertTrue(Audit.objects.filter(action='moderate', target=f'postcomment:{comment.pk}').exists())
        self.assertNotContains(other.get(thread), '가상 수정 답변')
        self.assertEqual(other.post(delete).status_code, 404)
        PostComment.objects.filter(pk=comment.pk).update(hidden=False)
        self.assertRedirects(other.post(delete), thread)
        self.assertNotContains(other.get(thread), '가상 수정 답변')
        for index in range(21):
            Post.objects.create(member=author, author_name=author.name, title=f'가상 검색 {index}', body='분류어')
        self.assertContains(self.client.get('/posts/?q=분류어'), 'page=2')
        self.assertContains(self.client.get('/posts/?q=분류어&page=2'), '가상 검색 0')

    def test_admin_records_board_only_approval_and_audits_it(self):
        member = Member.objects.create(name='가상 승인자', phone='01000000003', synthetic=True)
        admin = self.admin_client()
        now = timezone.localtime().strftime('%Y-%m-%d %H:%M:%S')
        data = dict(member=member.pk, privacy_received=now, religious_received=now,
                    consent_evidence='가상 동의 기록', roster_checked_at_0=now[:10],
                    roster_checked_at_1=now[11:], roster_evidence='가상 명부 확인',
                    identity_checked_at_0=now[:10], identity_checked_at_1=now[11:],
                    identity_evidence='가상 별도 확인', approved='on')
        url = reverse('admin:portal_accessapplication_add')
        self.assertContains(admin.get(url), '실제 동의 확인 기록')
        self.assertEqual(admin.post(url, {**data, 'consent_evidence': ''}).status_code, 200)
        self.assertFalse(AccessApplication.objects.exists())
        self.assertEqual(admin.post(url, data).status_code, 302)
        application = AccessApplication.objects.get()
        self.assertTrue(application.board_only)
        self.assertIsNone(application.transfer_consent_at)
        self.assertTrue(member_approved(member, for_board=True))
        self.assertFalse(member_approved(member))
        self.assertTrue(Audit.objects.filter(action='board_application_create').exists())
        browser = Client()
        self.sign_in(browser, member)
        application.approved = False
        application.revoked_at = timezone.now()
        application.save()
        self.assertEqual(browser.get('/posts/').status_code, 403)
