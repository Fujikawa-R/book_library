from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Department, Student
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
