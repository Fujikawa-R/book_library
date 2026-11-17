from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Department, Student, User
from library import slack


@override_settings(SLACK_BOT_TOKEN="xoxb-test")
class SignupSlackTests(TestCase):
    def setUp(self):
        self.department = Department.objects.create(name="情報システム科")

    def post(self, email="t.taro.sys25@morijyobi.ac.jp", student_id="4250001"):
        return self.client.post(reverse("phone:signup"), {
            "email": email,
            "student_id": student_id,
            "student_name": "テスト太郎",
            "department": str(self.department.id),
            "admission_year": "2025",
            "password1": "Very-Secret-pass123",
            "password2": "Very-Secret-pass123",
        })

    @mock.patch("phone.views.slack.get_slack_id_by_email", return_value="U123")
    def test_slack_id_saved(self, lookup):
        res = self.post()
        self.assertRedirects(res, reverse("phone:mypage"), fetch_redirect_response=False)
        self.assertEqual(Student.objects.get(student_no="4250001").slack_id, "U123")
        lookup.assert_called_once_with("t.taro.sys25@morijyobi.ac.jp")

    @mock.patch("phone.views.slack.get_slack_id_by_email", side_effect=slack.SlackUserNotFound)
    def test_slack_user_not_found(self, lookup):
        res = self.post()
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Slackアカウントが見つかりません")
        self.assertFalse(Student.objects.exists())

    @mock.patch("phone.views.slack.get_slack_id_by_email", side_effect=slack.SlackError("invalid_auth"))
    def test_slack_error(self, lookup):
        res = self.post()
        self.assertContains(res, "Slackとの通信に失敗しました")
        self.assertFalse(Student.objects.exists())

    @mock.patch("phone.views.slack.get_slack_id_by_email", return_value="U123")
    def test_slack_id_already_used(self, lookup):
        self.post()
        self.client.logout()
        res = self.post(email="h.hanako.sys25@morijyobi.ac.jp", student_id="4250002")
        self.assertContains(res, "すでに登録されています")
        self.assertEqual(Student.objects.count(), 1)

    @mock.patch("phone.views.slack.get_slack_id_by_email")
    def test_no_lookup_when_other_errors(self, lookup):
        self.post(email="bad-format@morijyobi.ac.jp")
        lookup.assert_not_called()

    @override_settings(SLACK_BOT_TOKEN="")
    @mock.patch("phone.views.slack.get_slack_id_by_email")
    def test_skipped_without_token(self, lookup):
        self.post()
        lookup.assert_not_called()
        self.assertIsNone(Student.objects.get(student_no="4250001").slack_id)


@override_settings(SLACK_BOT_TOKEN="xoxb-test")
class PasswordResetSlackTests(TestCase):
    email = "t.taro.sys25@morijyobi.ac.jp"

    def setUp(self):
        from django.core.cache import cache
        cache.clear()  # 送信回数の制限をテストごとにリセット
        department = Department.objects.create(name="情報システム科")
        user = User.objects.create_user(self.email, "Very-Secret-pass123")
        self.student = Student.objects.create(
            user=user, student_no="4250001", student_name="テスト太郎",
            slack_id="U123", department=department, enrollment_year=2025,
        )

    def post(self, email=None):
        return self.client.post(reverse("phone:password_reset"), {"email": email or self.email})

    @mock.patch("phone.views.slack.send_dm")
    def test_url_sent_to_slack(self, send_dm):
        res = self.post()
        self.assertRedirects(res, reverse("phone:password_reset_done"), fetch_redirect_response=False)
        send_dm.assert_called_once()
        slack_id, text = send_dm.call_args.args
        self.assertEqual(slack_id, "U123")
        self.assertIn("/phone/password-reset/", text)
        self.assertIn("テスト太郎", text)

    @mock.patch("phone.views.slack.send_dm")
    def test_sent_url_opens_confirm_page(self, send_dm):
        self.post()
        text = send_dm.call_args.args[1]
        url = next(line for line in text.splitlines() if "/password-reset/" in line)
        path = url.split("testserver", 1)[1]
        res = self.client.get(path, follow=True)
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.context["validlink"])

    @mock.patch("phone.views.slack.send_dm", side_effect=slack.SlackError("channel_not_found"))
    def test_slack_error_shows_same_page(self, send_dm):
        res = self.post()
        self.assertRedirects(res, reverse("phone:password_reset_done"), fetch_redirect_response=False)

    @mock.patch("phone.views.slack.send_dm")
    def test_unknown_email_not_sent(self, send_dm):
        res = self.post(email="nobody.sys25@morijyobi.ac.jp")
        self.assertRedirects(res, reverse("phone:password_reset_done"), fetch_redirect_response=False)
        send_dm.assert_not_called()

    @mock.patch("phone.views.slack.send_dm")
    def test_no_slack_id_not_sent(self, send_dm):
        self.student.slack_id = None
        self.student.save()
        self.post()
        send_dm.assert_not_called()

    @override_settings(SLACK_BOT_TOKEN="")
    @mock.patch("phone.views.slack.send_dm")
    def test_skipped_without_token(self, send_dm):
        self.post()
        send_dm.assert_not_called()

    @mock.patch("phone.views.slack.send_dm")
    def test_rate_limited(self, send_dm):
        for _ in range(4):
            self.post()
        self.assertEqual(send_dm.call_count, 3)
