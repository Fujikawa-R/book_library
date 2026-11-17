from unittest import mock

import requests
from django.test import SimpleTestCase, override_settings

from library import slack


def _response(json_data):
    res = mock.Mock()
    res.json.return_value = json_data
    res.raise_for_status.return_value = None
    return res


@override_settings(SLACK_BOT_TOKEN="xoxb-test")
class GetSlackIdByEmailTests(SimpleTestCase):
    @mock.patch("library.slack.requests.get")
    def test_found(self, get):
        get.return_value = _response({"ok": True, "user": {"id": "U123", "deleted": False}})
        self.assertEqual(slack.get_slack_id_by_email("a@morijyobi.ac.jp"), "U123")
        _, kwargs = get.call_args
        self.assertEqual(kwargs["params"], {"email": "a@morijyobi.ac.jp"})
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer xoxb-test")

    @mock.patch("library.slack.requests.get")
    def test_not_found(self, get):
        get.return_value = _response({"ok": False, "error": "users_not_found"})
        with self.assertRaises(slack.SlackUserNotFound):
            slack.get_slack_id_by_email("x@morijyobi.ac.jp")

    @mock.patch("library.slack.requests.get")
    def test_deleted_user_is_not_found(self, get):
        get.return_value = _response({"ok": True, "user": {"id": "U1", "deleted": True}})
        with self.assertRaises(slack.SlackUserNotFound):
            slack.get_slack_id_by_email("x@morijyobi.ac.jp")

    @mock.patch("library.slack.requests.get")
    def test_api_error(self, get):
        get.return_value = _response({"ok": False, "error": "invalid_auth"})
        with self.assertRaises(slack.SlackError) as cm:
            slack.get_slack_id_by_email("x@morijyobi.ac.jp")
        self.assertNotIsInstance(cm.exception, slack.SlackUserNotFound)

    @mock.patch("library.slack.requests.get", side_effect=requests.Timeout)
    def test_network_error(self, get):
        with self.assertRaises(slack.SlackError):
            slack.get_slack_id_by_email("x@morijyobi.ac.jp")


# ---------------------------------------------------------------------------
# 通知（send_notices）
# ---------------------------------------------------------------------------
from datetime import date, datetime, timedelta  # noqa: E402

from django.test import TestCase  # noqa: E402
from django.utils import timezone  # noqa: E402

from accounts.models import Department, Student, User  # noqa: E402
from library import notices  # noqa: E402
from library.models import Book, Notice, Rental  # noqa: E402


def _aware(d):
    return timezone.make_aware(datetime(d.year, d.month, d.day, 9, 0))


@override_settings(SLACK_BOT_TOKEN="xoxb-test")
@mock.patch("library.notices.slack.send_dm")
class SendNoticesTests(TestCase):
    def setUp(self):
        dept = Department.objects.create(name="情報システム科", course_years=2)
        # 2025年入学・2年制 → 卒業日 2027/3/31
        self.student = self._student(dept, "4250001", "U1", 2025)
        self.book = Book.objects.create(title="Django入門", isbn="9780000000001")

    def _student(self, dept, no, slack_id, year):
        user = User.objects.create_user(email=f"s{no}@morijyobi.ac.jp", password="x", role=User.Role.STUDENT)
        return Student.objects.create(user=user, student_no=no, student_name=f"生徒{no}",
                                      department=dept, enrollment_year=year, slack_id=slack_id)

    def _rental(self, due, student=None):
        return Rental.objects.create(student=student or self.student, book=self.book,
                                     checkout_date=due - timedelta(days=90), due_date=due)

    def _log(self, rental, code, day):
        Notice.objects.create(student=rental.student, rental=rental,
                              notice_class=notices.get_notice_class(code), sent_at=_aware(day))

    # --- 期限前 ---
    def test_due_soon_sent_once(self, send_dm):
        today = date(2026, 11, 10)
        self._rental(today + timedelta(days=7))
        self.assertEqual(notices.send_notices(today).sent, 1)
        self.assertIn("あと7日", send_dm.call_args.args[1])
        # 翌日はもう送らない
        notices.send_notices(today + timedelta(days=1))
        self.assertEqual(send_dm.call_count, 1)

    def test_due_soon_not_yet(self, send_dm):
        today = date(2026, 11, 10)
        self._rental(today + timedelta(days=8))
        self.assertEqual(notices.send_notices(today).sent, 0)

    def test_returned_rental_ignored(self, send_dm):
        today = date(2026, 11, 10)
        r = self._rental(today + timedelta(days=3))
        r.return_date = today
        r.save()
        self.assertEqual(notices.send_notices(today).sent, 0)

    # --- 期限超過 ---
    def test_overdue_weekly(self, send_dm):
        due = date(2026, 11, 1)
        r = self._rental(due)
        self._log(r, notices.DUE_SOON, due - timedelta(days=7))
        # 期限の翌日に1回目
        self.assertEqual(notices.send_notices(due + timedelta(days=1)).sent, 1)
        self.assertIn("1日過ぎています", send_dm.call_args.args[1])
        # 6日後はまだ、7日後に2回目
        self.assertEqual(notices.send_notices(due + timedelta(days=7)).sent, 0)
        self.assertEqual(notices.send_notices(due + timedelta(days=8)).sent, 1)

    def test_failed_send_is_retried(self, send_dm):
        due = date(2026, 11, 1)
        self._rental(due)
        send_dm.side_effect = slack.SlackError("channel_not_found")
        result = notices.send_notices(due + timedelta(days=1))
        self.assertEqual((result.sent, result.failed), (0, 1))
        self.assertFalse(Notice.objects.get(notice_class__code=notices.OVERDUE).is_success)
        send_dm.side_effect = None
        self.assertEqual(notices.send_notices(due + timedelta(days=2)).sent, 1)

    # --- 卒業前 ---
    def test_graduation_daily_from_feb1(self, send_dm):
        self._rental(date(2027, 5, 1))
        Rental.objects.create(student=self.student, book=Book.objects.create(title="Python", isbn="9780000000002"),
                              checkout_date=date(2027, 1, 10), due_date=date(2027, 4, 10))
        self.assertEqual(notices.send_notices(date(2027, 1, 31)).sent, 0)
        self.assertEqual(notices.send_notices(date(2027, 2, 1)).sent, 1)  # 2冊まとめて1通
        text = send_dm.call_args.args[1]
        self.assertIn("Django入門", text)
        self.assertIn("Python", text)
        self.assertEqual(Notice.objects.filter(notice_class__code=notices.GRADUATION).count(), 2)
        self.assertEqual(notices.send_notices(date(2027, 2, 1)).sent, 0)  # 同じ日に2回は送らない
        self.assertEqual(notices.send_notices(date(2027, 2, 2)).sent, 1)
        self.assertEqual(notices.send_notices(date(2027, 3, 31)).sent, 1)
        self.assertEqual(notices.send_notices(date(2027, 4, 1)).sent, 0)

    def test_graduation_not_this_year(self, send_dm):
        dept = Department.objects.create(name="ゲーム科", course_years=3)
        student = self._student(dept, "4250002", "U2", 2025)  # 卒業 2028
        self._rental(date(2027, 5, 1), student=student)
        self.assertEqual(notices.send_notices(date(2027, 2, 1)).sent, 0)

    # --- 共通 ---
    def test_no_slack_id_skipped(self, send_dm):
        self.student.slack_id = None
        self.student.save()
        today = date(2026, 11, 10)
        self._rental(today + timedelta(days=1))
        result = notices.send_notices(today)
        self.assertEqual(result.sent, 0)
        self.assertEqual(result.skipped_no_slack, [self.student])
        send_dm.assert_not_called()

    def test_dry_run_sends_nothing(self, send_dm):
        today = date(2026, 11, 10)
        self._rental(today + timedelta(days=1))
        result = notices.send_notices(today, dry_run=True)
        self.assertEqual(result.sent, 1)
        student, notice_class, rentals, success = result.deliveries[0]
        self.assertEqual((student, notice_class.code, success), (self.student, notices.DUE_SOON, True))
        send_dm.assert_not_called()
        self.assertFalse(Notice.objects.exists())


@override_settings(SLACK_BOT_TOKEN="xoxb-test")
class SendDmTests(SimpleTestCase):
    @mock.patch("library.slack.requests.post")
    def test_send_dm(self, post):
        post.return_value = _response({"ok": True})
        slack.send_dm("U1", "hello")
        self.assertEqual(post.call_args.kwargs["json"], {"channel": "U1", "text": "hello"})

    @mock.patch("library.slack.requests.post")
    def test_send_dm_error(self, post):
        post.return_value = _response({"ok": False, "error": "not_in_channel"})
        with self.assertRaises(slack.SlackError):
            slack.send_dm("U1", "hello")


class NoticeClassCodeTests(TestCase):
    def test_seeded_after_migrate(self):
        from library.models import NoticeClass
        codes = set(NoticeClass.objects.exclude(code=None).values_list("code", flat=True))
        self.assertEqual(codes, {"due_soon", "overdue", "graduation"})
        self.assertTrue(notices.get_notice_class(notices.GRADUATION).dates.exists())

    @override_settings(SLACK_BOT_TOKEN="xoxb-test")
    @mock.patch("library.notices.slack.send_dm")
    def test_renamed_class_still_found(self, send_dm):
        from library.models import NoticeClass
        NoticeClass.objects.filter(code="due_soon").update(name="もうすぐ期限です")
        dept = Department.objects.create(name="情報システム科")
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x", role=User.Role.STUDENT)
        student = Student.objects.create(user=user, student_no="1", student_name="生徒",
                                         department=dept, enrollment_year=2025, slack_id="U1")
        today = date(2026, 11, 10)
        Rental.objects.create(student=student, book=Book.objects.create(title="本", isbn="9780000000009"),
                              checkout_date=today - timedelta(days=80), due_date=today + timedelta(days=3))
        self.assertEqual(notices.send_notices(today).sent, 1)
        self.assertEqual(NoticeClass.objects.filter(name="返却期限前").count(), 0)  # 名前で新しく作られない


class EnsureNoticeClassesTests(TestCase):
    def test_recreates_missing_without_overwriting(self):
        from django.apps import apps
        from library.models import NoticeClass, NoticeDate
        from library.seeds import ensure_notice_classes

        NoticeClass.objects.filter(code="due_soon").update(text="編集した通知文")
        NoticeClass.objects.filter(code__in=["overdue", "graduation"]).delete()  # flush 後などを想定

        self.assertEqual(ensure_notice_classes(apps), 2)
        self.assertEqual(NoticeClass.objects.get(code="due_soon").text, "編集した通知文")
        self.assertEqual(NoticeDate.objects.filter(notice_class__code="graduation").count(), 1)
        # もう一度呼んでも増えない
        self.assertEqual(ensure_notice_classes(apps), 0)
        self.assertEqual(NoticeClass.objects.exclude(code=None).count(), 3)

    def test_adopts_row_with_same_name(self):
        from django.apps import apps
        from library.models import NoticeClass
        from library.seeds import ensure_notice_classes

        NoticeClass.objects.filter(code="overdue").update(code=None)
        old_id = NoticeClass.objects.get(name="返却期限超過").id
        ensure_notice_classes(apps)
        self.assertEqual(NoticeClass.objects.get(code="overdue").id, old_id)
        self.assertEqual(NoticeClass.objects.filter(name="返却期限超過").count(), 1)
