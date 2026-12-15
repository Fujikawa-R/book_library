from datetime import timedelta
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Department, Student, User
from accounts.testing import at, make_student
from library import slack
from library.models import Book, Rental, Review


@override_settings(SLACK_BOT_TOKEN="xoxb-test")
class SignupSlackTests(TestCase):
    def setUp(self):
        self.department = Department.objects.create(name="情報システム科")
        # 登録後の「アカウント登録」通知で本物の Slack に送らないようにする
        self.send_dm = mock.patch("library.slack.send_dm").start()
        self.addCleanup(mock.patch.stopall)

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
        self.assertRedirects(res, reverse("phone:login"), fetch_redirect_response=False)
        self.assertEqual(Student.objects.get(student_no="4250001").user.slack_id, "U123")
        lookup.assert_called_once_with("t.taro.sys25@morijyobi.ac.jp")

    @mock.patch("phone.views.slack.get_slack_id_by_email", return_value="U123")
    def test_goes_to_login_without_logging_in(self, lookup):
        """登録したら自動ではログインせず、ログイン画面で「登録が完了しました」を出す。"""
        res = self.client.post(reverse("phone:signup"), {
            "email": "t.taro.sys25@morijyobi.ac.jp",
            "student_id": "4250001",
            "student_name": "テスト太郎",
            "department": str(self.department.id),
            "admission_year": "2025",
            "password1": "Very-Secret-pass123",
            "password2": "Very-Secret-pass123",
        }, follow=True)
        self.assertRedirects(res, reverse("phone:login"))
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertContains(res, "登録が完了しました")

    def _signup(self, student_id, admission_year, email="t.taro.sys25@morijyobi.ac.jp", year_confirmed=""):
        return self.client.post(reverse("phone:signup"), {
            "year_confirmed": year_confirmed,
            "email": email,
            "student_id": student_id,
            "student_name": "テスト太郎",
            "department": str(self.department.id),
            "admission_year": admission_year,
            "password1": "Very-Secret-pass123",
            "password2": "Very-Secret-pass123",
        }, follow=True)

    @mock.patch("phone.views.slack.get_slack_id_by_email", return_value="U123")
    def test_student_no_matches_year_no_warning(self, lookup):
        res = self._signup("4250001", "2025")
        self.assertContains(res, "登録が完了しました")
        self.assertNotContains(res, "warning-message")

    @mock.patch("phone.views.slack.get_slack_id_by_email", return_value="U123")
    def test_student_no_mismatch_warns_but_registers(self, lookup):
        """学籍番号の前半3桁に入学年の下2桁がなければ知らせるが、登録はできる。"""
        res = self._signup("4230001", "2025")
        self.assertRedirects(res, reverse("phone:login"))
        self.assertTrue(Student.objects.filter(student_no="4230001").exists())
        self.assertContains(res, "登録が完了しました")
        self.assertContains(res, "warning-message")
        self.assertContains(res, "学籍番号（4230001）に入学年（2025年）の下2桁「25」が見つかりませんでした")

    @mock.patch("phone.views.slack.get_slack_id_by_email", return_value="U123")
    def test_confirmed_mismatch_registers_without_warning(self, lookup):
        """確認ポップアップで「はい」を押していれば、ログイン画面では知らせない。"""
        res = self._signup("4230001", "2025", year_confirmed="4230001:2025")
        self.assertRedirects(res, reverse("phone:login"))
        self.assertTrue(Student.objects.filter(student_no="4230001").exists())
        self.assertNotContains(res, "warning-message")

    @mock.patch("phone.views.slack.get_slack_id_by_email", return_value="U123")
    def test_signup_page_has_confirm_popup(self, lookup):
        res = self.client.get(reverse("phone:signup"))
        self.assertContains(res, 'id="year-dialog"')
        self.assertContains(res, "はい（登録する）")
        self.assertContains(res, "いいえ（直す）")

    @mock.patch("phone.views.slack.get_slack_id_by_email", return_value="U123")
    def test_email_year_mismatch_no_longer_blocks(self, lookup):
        """入学年はメールアドレスではなく学籍番号で確かめるので、メールの年と違っても登録できる。"""
        res = self._signup("4240001", "2024")
        self.assertRedirects(res, reverse("phone:login"))
        self.assertTrue(Student.objects.filter(student_no="4240001").exists())
        self.assertNotContains(res, "warning-message")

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
        res = self.post(email="taro@gmail.com")  # 学校のアドレスではない
        self.assertContains(res, "学校のメールアドレスを入力してください")
        lookup.assert_not_called()

    @mock.patch("phone.views.slack.get_slack_id_by_email", return_value="U123")
    def test_any_school_address_format_is_ok(self, lookup):
        """メールアドレスは @morijyobi.ac.jp かどうかと、Slack ID が取れるかだけで判定する（形式は問わない）。"""
        res = self.post(email="Taro.Test@morijyobi.ac.jp")
        self.assertRedirects(res, reverse("phone:login"), fetch_redirect_response=False)
        self.assertEqual(Student.objects.get(student_no="4250001").user.email, "taro.test@morijyobi.ac.jp")

    @override_settings(SLACK_BOT_TOKEN="")
    @mock.patch("phone.views.slack.get_slack_id_by_email")
    def test_skipped_without_token(self, lookup):
        self.post()
        lookup.assert_not_called()
        self.assertIsNone(Student.objects.get(student_no="4250001").user.slack_id)


@override_settings(SLACK_BOT_TOKEN="xoxb-test")
class PasswordResetSlackTests(TestCase):
    email = "t.taro.sys25@morijyobi.ac.jp"

    def setUp(self):
        from django.core.cache import cache
        cache.clear()  # 送信回数の制限をテストごとにリセット
        department = Department.objects.create(name="情報システム科")
        user = User.objects.create_user(self.email, "Very-Secret-pass123")
        self.student = make_student(
            user=user, student_no="4250001", name="テスト太郎",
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
        self.student.user.slack_id = None
        self.student.user.save()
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

    @mock.patch("phone.views.slack.send_dm")
    def test_admin_url_sent_to_slack(self, send_dm):
        User.objects.create_user(
            "admin@morijyobi.ac.jp", "Very-Secret-pass123",
            role=User.Role.ADMIN, name="管理花子", slack_id="UADMIN",
        )
        self.post(email="admin@morijyobi.ac.jp")
        send_dm.assert_called_once()
        slack_id, text = send_dm.call_args.args
        self.assertEqual(slack_id, "UADMIN")
        self.assertIn("管理花子", text)
        url = next(line for line in text.splitlines() if "/password-reset/" in line)
        res = self.client.get(url.split("testserver", 1)[1], follow=True)
        self.assertTrue(res.context["validlink"])

    @mock.patch("phone.views.slack.send_dm")
    def test_admin_without_slack_id_not_sent(self, send_dm):
        User.objects.create_user("admin@morijyobi.ac.jp", "Very-Secret-pass123", role=User.Role.ADMIN)
        self.post(email="admin@morijyobi.ac.jp")
        send_dm.assert_not_called()

    @mock.patch("phone.views.slack.send_dm")
    def test_lender_not_sent(self, send_dm):
        lender = User.objects.create_lender(1, "Very-Secret-pass123")
        User.objects.filter(pk=lender.pk).update(slack_id="ULENDER")
        self.post(email=lender.email)
        send_dm.assert_not_called()


class ReviewPeriodTests(TestCase):
    """生徒は貸出中か返却から7日以内だけ、管理者はいつでも口コミを書ける。"""

    def setUp(self):
        self.user = User.objects.create_user("s@example.com", "pass")
        self.student = make_student(
            user=self.user, student_no="1", name="生徒",
            department=Department.objects.create(name="口コミテスト科"), enrollment_year=2025,
        )
        self.book = Book.objects.create(title="本", isbn="9784000000001")
        self.url = reverse("phone:book_detail", args=[self.book.isbn])
        self.client.force_login(self.user)

    def rent(self, returned_days_ago=None, **kwargs):
        today = timezone.localdate()
        if returned_days_ago is not None:
            kwargs["returned_at"] = at(today - timedelta(days=returned_days_ago))
        return Rental.objects.create(
            student=self.student, book=self.book, checkout_at=at(today - timedelta(days=30)), **kwargs)

    def assertCanReview(self, expected):
        form = 'id="review-form"'
        self.assertEqual(form in self.client.get(self.url).content.decode(), expected)
        res = self.client.post(self.url, {"point": "5"})
        self.assertEqual(res.status_code, 302 if expected else 200)
        self.assertEqual(Review.objects.filter(is_active=True).exists(), expected)

    def test_never_borrowed(self):
        self.assertCanReview(False)

    def test_lending(self):
        self.rent()
        self.assertCanReview(True)

    def test_returned_today(self):
        self.rent(0)
        self.assertCanReview(True)

    def test_returned_7_days_ago(self):
        self.rent(7)
        self.assertCanReview(True)

    def test_returned_8_days_ago(self):
        self.rent(8)
        self.assertCanReview(False)

    def test_borrowed_again(self):
        self.rent(20)
        self.rent()
        self.assertCanReview(True)

    def test_lost(self):
        self.rent(is_lost=True)
        self.assertCanReview(False)

    def test_other_book(self):
        rental = self.rent()
        rental.book = Book.objects.create(title="別の本", isbn="9784000000002")
        rental.save()
        self.assertCanReview(False)

    def test_other_student(self):
        rental = self.rent()
        rental.student = make_student(
            user=User.objects.create_user("s2@example.com", "pass"), student_no="2", name="別",
            department=self.student.department, enrollment_year=2025,
        )
        rental.save()
        self.assertCanReview(False)

    def test_after_period_cannot_edit_but_can_delete(self):
        self.rent(8)
        review = Review.objects.create(student=self.student, book=self.book, point=3)
        self.assertContains(self.client.get(self.url), 'id="review-delete-form"')
        self.client.post(self.url, {"point": "5"})
        review.refresh_from_db()
        self.assertEqual(review.point, 3)
        self.client.post(self.url, {"action": "delete"})
        review.refresh_from_db()
        self.assertFalse(review.is_active)

    def test_admin_always(self):
        self.client.force_login(
            User.objects.create_user("a@example.com", "pass", role=User.Role.ADMIN))
        self.assertCanReview(True)

    def test_lender_never(self):
        self.client.force_login(User.objects.create_lender(1))
        self.assertCanReview(False)


@override_settings(SLACK_BOT_TOKEN="xoxb-test", SITE_URL="https://yomyom.example.com")
@mock.patch("phone.views.slack.get_slack_id_by_email", return_value="U123")
class SignupWelcomeTests(TestCase):
    """アカウントを作った直後に「アカウント登録」の通知を Slack で送る。"""

    def setUp(self):
        self.department = Department.objects.create(name="情報システム科")

    def post(self):
        return self.client.post(reverse("phone:signup"), {
            "email": "t.taro.sys25@morijyobi.ac.jp",
            "student_id": "4250001",
            "student_name": "テスト太郎",
            "department": str(self.department.id),
            "admission_year": "2025",
            "password1": "Very-Secret-pass123",
            "password2": "Very-Secret-pass123",
        })

    @mock.patch("library.slack.send_dm")
    def test_welcome_sent(self, send_dm, lookup):
        res = self.post()
        self.assertRedirects(res, reverse("phone:login"), fetch_redirect_response=False)
        send_dm.assert_called_once()
        slack_id, text = send_dm.call_args.args
        self.assertEqual(slack_id, "U123")
        self.assertIn("テスト太郎さん", text)
        self.assertIn("https://yomyom.example.com/phone/mypage/", text)

    @mock.patch("library.slack.send_dm", side_effect=slack.SlackError("channel_not_found"))
    def test_send_failure_does_not_block_signup(self, send_dm, lookup):
        res = self.post()
        self.assertRedirects(res, reverse("phone:login"), fetch_redirect_response=False)
        self.assertTrue(Student.objects.filter(student_no="4250001").exists())

    @mock.patch("library.slack.send_dm")
    def test_edited_text_is_used(self, send_dm, lookup):
        from library.models import NoticeClass
        NoticeClass.objects.filter(code="welcome").update(text="ようこそ {name}さん")
        self.post()
        self.assertEqual(send_dm.call_args.args[1], "ようこそ テスト太郎さん")

    @mock.patch("library.slack.send_dm")
    def test_failed_signup_sends_nothing(self, send_dm, lookup):
        make_student(
            user=User.objects.create_user("other@morijyobi.ac.jp", "x"), student_no="4250001",
            name="先客", department=self.department, enrollment_year=2025)
        self.post()  # 学籍番号が重複して登録できない
        send_dm.assert_not_called()

    @override_settings(SLACK_BOT_TOKEN="")
    @mock.patch("library.slack.send_dm")
    def test_skipped_without_token(self, send_dm, lookup):
        self.post()
        send_dm.assert_not_called()


class AdminBookEditTests(TestCase):
    """管理者は phone の図書詳細で図書情報の編集・貸出停止ができる。生徒はできない。"""

    def setUp(self):
        self.admin = User.objects.create_user("admin@example.com", "pass", role=User.Role.ADMIN)
        self.book = Book.objects.create(title="本", author="著者", isbn="9784000000011", total_copies=2)
        self.url = reverse("phone:book_detail", args=[self.book.isbn])
        self.client.force_login(self.admin)

    def test_admin_sees_menu(self):
        self.assertContains(self.client.get(self.url), 'id="admin-edit-form"')

    def test_student_does_not_see_menu(self):
        user = User.objects.create_user("s2@example.com", "pass")
        make_student(
            user=user, student_no="2", name="生徒",
            department=Department.objects.create(name="管理テスト科"), enrollment_year=2025,
        )
        self.client.force_login(user)
        self.assertNotContains(self.client.get(self.url), 'id="admin-edit-form"')
        res = self.client.post(self.url, {"action": "suspend_book"})
        self.assertEqual(res.status_code, 403)
        res = self.client.post(self.url, {"action": "admin_save", "title": "変更", "total_copies": "1"})
        self.assertEqual(res.status_code, 403)
        self.book.refresh_from_db()
        self.assertFalse(self.book.is_suspended)
        self.assertEqual(self.book.title, "本")

    def test_save(self):
        res = self.client.post(self.url, {
            "action": "admin_save", "title": " 新しい本 ", "author": "",
            "total_copies": "5", "description": "概要",
        })
        self.assertRedirects(res, self.url)
        self.book.refresh_from_db()
        self.assertEqual(
            (self.book.title, self.book.author, self.book.total_copies, self.book.description),
            ("新しい本", "", 5, "概要"),
        )

    def test_save_invalid(self):
        for data in ({"title": "", "total_copies": "1"}, {"title": "本2", "total_copies": "-1"},
                     {"title": "本2", "total_copies": "1", "description": "a" * 2001}):
            res = self.client.post(self.url, {"action": "admin_save", **data})
            self.assertEqual(res.status_code, 200)
            self.assertIsNotNone(res.context["admin_error"])
        self.book.refresh_from_db()
        self.assertEqual((self.book.title, self.book.total_copies), ("本", 2))

    def test_suspend_and_resume(self):
        self.assertRedirects(self.client.post(self.url, {"action": "suspend_book"}), self.url)
        self.book.refresh_from_db()
        self.assertTrue(self.book.is_suspended)
        self.assertContains(self.client.get(self.url), "貸出を再開")
        self.assertRedirects(self.client.post(self.url, {"action": "resume_book"}), self.url)
        self.book.refresh_from_db()
        self.assertFalse(self.book.is_suspended)
