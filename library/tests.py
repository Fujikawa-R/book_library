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
from accounts.testing import at, make_student  # noqa: E402
from library import notices  # noqa: E402
from library.models import AdminNotice, Book, Notice, Rental  # noqa: E402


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
        return make_student(user=user, student_no=no, name=f"生徒{no}",
                                      department=dept, enrollment_year=year, slack_id=slack_id)

    def _rental(self, due, student=None):
        return Rental.objects.create(student=student or self.student, book=self.book,
                                     checkout_at=at(due - timedelta(days=90)), due_date=due)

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
        r.returned_at = at(today)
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
                              checkout_at=at(date(2027, 1, 10)), due_date=date(2027, 4, 10))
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
        self.student.user.slack_id = None
        self.student.user.save()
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
        self.assertEqual(codes, {"due_soon", "overdue", "graduation", "manual", "review_request", "welcome",
                                 "lend", "return", "long_loan", "graduating_soon", "due_soon_admin",
                                 "overdue_admin", "force_return", "shortcut_change"})
        self.assertTrue(notices.get_notice_class(notices.GRADUATION).dates.exists())
        # 0002 / 0006 で名前だけで作られた管理者向けの種別にも、作り直さずにコードが付く
        for name in ("貸出", "返却", "4か月貸出中", "卒業間近", "強制返却"):
            self.assertEqual(NoticeClass.objects.filter(name=name).count(), 1)
        self.assertFalse(NoticeClass.objects.filter(code=None).exists())

    @override_settings(SLACK_BOT_TOKEN="xoxb-test")
    @mock.patch("library.notices.slack.send_dm")
    def test_renamed_class_still_found(self, send_dm):
        from library.models import NoticeClass
        NoticeClass.objects.filter(code="due_soon").update(name="もうすぐ期限です")
        dept = Department.objects.create(name="情報システム科")
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x", role=User.Role.STUDENT)
        student = make_student(user=user, student_no="1", name="生徒",
                                         department=dept, enrollment_year=2025, slack_id="U1")
        today = date(2026, 11, 10)
        Rental.objects.create(student=student, book=Book.objects.create(title="本", isbn="9780000000009"),
                              checkout_at=at(today - timedelta(days=80)), due_date=today + timedelta(days=3))
        self.assertEqual(notices.send_notices(today).sent, 1)
        self.assertEqual(NoticeClass.objects.filter(name="返却期限前").count(), 0)  # 名前で新しく作られない


class EnsureNoticeClassesTests(TestCase):
    def test_recreates_missing_without_overwriting(self):
        from django.apps import apps
        from library.models import NoticeClass, NoticeDate
        from library.seeds import NOTICE_CLASSES, ensure_notice_classes

        NoticeClass.objects.filter(code="due_soon").update(text="編集した通知文")
        NoticeClass.objects.filter(code__in=["overdue", "graduation"]).delete()  # flush 後などを想定

        self.assertEqual(ensure_notice_classes(apps), 2)
        self.assertEqual(NoticeClass.objects.get(code="due_soon").text, "編集した通知文")
        self.assertEqual(NoticeDate.objects.filter(notice_class__code="graduation").count(), 1)
        # もう一度呼んでも増えない
        self.assertEqual(ensure_notice_classes(apps), 0)
        self.assertEqual(NoticeClass.objects.exclude(code=None).count(), len(NOTICE_CLASSES))

    def test_adopts_row_with_same_name(self):
        from django.apps import apps
        from library.models import NoticeClass
        from library.seeds import ensure_notice_classes

        NoticeClass.objects.filter(code="overdue").update(code=None)
        old_id = NoticeClass.objects.get(name="返却期限超過").id
        ensure_notice_classes(apps)
        self.assertEqual(NoticeClass.objects.get(code="overdue").id, old_id)
        self.assertEqual(NoticeClass.objects.filter(name="返却期限超過").count(), 1)


# ---------------------------------------------------------------------------
# 定期通知（NoticeClass.target + NoticeDate）
# ---------------------------------------------------------------------------
from django.core.exceptions import ValidationError  # noqa: E402

from library.models import NoticeClass, NoticeDate  # noqa: E402


@override_settings(SLACK_BOT_TOKEN="xoxb-test")
@mock.patch("library.notices.slack.send_dm")
class ScheduledNoticeTests(TestCase):
    def setUp(self):
        dept = Department.objects.create(name="情報システム科", course_years=2)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x", role=User.Role.STUDENT)
        # 2026年入学・2年制 → 卒業 2028/3/31（2027年の卒業前通知の対象外）
        self.student = make_student(user=user, student_no="1", name="生徒",
                                              department=dept, enrollment_year=2026, slack_id="U1")
        self.rental = Rental.objects.create(
            student=self.student, book=Book.objects.create(title="本A", isbn="9780000000011"),
            checkout_at=at(date(2026, 11, 1)), due_date=date(2027, 2, 1))
        self.notice_class = NoticeClass.objects.create(
            name="返却のお願い", target=NoticeClass.Target.LENDING,
            text="{name}さん 借りている本:\n{title}\n一番近い期限 {due_date}（あと{days}日）")

    def add_date(self, **kwargs):
        return NoticeDate.objects.create(notice_class=self.notice_class, **kwargs)

    def sent_texts(self, send_dm):
        return [c.args[1] for c in send_dm.call_args_list]

    def test_one_time_notice_to_lending_students(self, send_dm):
        self.add_date(notice_month=1, notice_day=10)
        self.assertEqual(notices.send_notices(date(2027, 1, 9)).sent, 0)
        self.assertEqual(notices.send_notices(date(2027, 1, 10)).sent, 1)
        self.assertIn("本A", send_dm.call_args.args[1])
        self.assertIn("2027/02/01（あと22日）", send_dm.call_args.args[1])
        self.assertEqual(notices.send_notices(date(2027, 1, 10)).sent, 0)  # 同じ日に2回は送らない
        self.assertEqual(notices.send_notices(date(2027, 1, 11)).sent, 0)

    def test_returned_student_not_notified(self, send_dm):
        self.add_date(notice_month=1, notice_day=10)
        self.rental.returned_at = at(date(2027, 1, 5))
        self.rental.save()
        self.assertEqual(notices.send_notices(date(2027, 1, 10)).sent, 0)

    def test_interval_across_new_year(self, send_dm):
        self.add_date(notice_month=12, notice_day=25, interval_days=7, end_month=1, end_day=10)
        sent_days = [d for d in (date(2026, 12, 24) + timedelta(days=i) for i in range(20))
                     if notices.send_notices(d).sent]
        self.assertEqual(sent_days, [date(2026, 12, 25), date(2027, 1, 1), date(2027, 1, 8)])

    def test_graduating_target_excludes_others(self, send_dm):
        self.notice_class.target = NoticeClass.Target.GRADUATING
        self.notice_class.save()
        self.add_date(notice_month=1, notice_day=10)
        self.assertEqual(notices.send_notices(date(2027, 1, 10)).sent, 0)  # 卒業は2028年
        notices.send_notices(date(2028, 1, 10))  # この日は期限超過の通知も送られる
        self.assertEqual(Notice.objects.filter(notice_class=self.notice_class).count(), 1)

    def test_class_without_target_is_not_scheduled(self, send_dm):
        self.add_date(notice_month=1, notice_day=10)
        self.notice_class.target = None
        self.notice_class.save()
        self.assertEqual(notices.send_notices(date(2027, 1, 10)).sent, 0)

    def test_graduation_seed_uses_target(self, send_dm):
        self.assertEqual(notices.get_notice_class(notices.GRADUATION).target, NoticeClass.Target.GRADUATING)


class NoticeDateValidationTests(TestCase):
    def setUp(self):
        self.scheduled = NoticeClass.objects.create(name="定期", text="t", target=NoticeClass.Target.LENDING)

    def error_fields(self, **kwargs):
        kwargs.setdefault("notice_class", self.scheduled)
        try:
            NoticeDate(**kwargs).clean()
        except ValidationError as e:
            return set(e.message_dict)
        return set()

    def test_valid(self):
        self.assertEqual(self.error_fields(notice_month=2, notice_day=29), set())
        self.assertEqual(self.error_fields(notice_month=12, notice_day=1, interval_days=1,
                                           end_month=1, end_day=31), set())

    def test_invalid(self):
        self.assertEqual(self.error_fields(notice_month=2, notice_day=30), {"notice_day"})
        self.assertEqual(self.error_fields(notice_month=4, notice_day=1, end_month=4), {"end_day"})
        self.assertEqual(self.error_fields(notice_month=4, notice_day=1, interval_days=0,
                                           end_month=4, end_day=30), {"interval_days"})
        self.assertEqual(self.error_fields(notice_month=4, notice_day=1, interval_days=7), {"end_month"})
        self.assertEqual(self.error_fields(notice_month=4, notice_day=1, end_month=4, end_day=30),
                         {"interval_days"})

    def test_class_without_target(self):
        due_soon = notices.get_notice_class(notices.DUE_SOON)
        self.assertEqual(self.error_fields(notice_class=due_soon, notice_month=4, notice_day=1),
                         {"notice_class"})


from django.test import TestCase  # noqa: E402
from django.urls import reverse  # noqa: E402

from accounts.models import User  # noqa: E402
from library.models import Book, BookTag, Review, SiteSetting, Tag  # noqa: E402
from library.tags import sync_book_tags_from_reviews  # noqa: E402

THRESHOLD = 3


class SyncBookTagsFromReviewsTests(TestCase):
    def setUp(self):
        SiteSetting.objects.create(book_tag_review_threshold=THRESHOLD)
        self.book = Book.objects.create(title="テスト本", isbn="9784000000001")
        self.tag = Tag.objects.create(name="泣ける")
        self.admins = [
            User.objects.create_user(f"admin{i}@example.com", "pass", role=User.Role.ADMIN)
            for i in range(THRESHOLD)
        ]

    def review(self, user, tags=(), is_active=True):
        r = Review.objects.create(book=self.book, admin_user=user, point=4, is_active=is_active)
        r.tags.set(tags)
        return r

    def test_not_added_below_threshold(self):
        for user in self.admins[:-1]:
            self.review(user, [self.tag])
        self.assertEqual(sync_book_tags_from_reviews(self.book), [])
        self.assertFalse(BookTag.objects.filter(book=self.book).exists())

    def test_added_at_threshold(self):
        for user in self.admins:
            self.review(user, [self.tag])
        self.assertEqual(sync_book_tags_from_reviews(self.book), [self.tag])
        self.assertTrue(BookTag.objects.filter(book=self.book, tag=self.tag, is_active=True).exists())

    def test_inactive_reviews_not_counted(self):
        for user in self.admins[:-1]:
            self.review(user, [self.tag])
        self.review(self.admins[-1], [self.tag], is_active=False)
        self.assertEqual(sync_book_tags_from_reviews(self.book), [])

    def test_tag_removed_by_manager_is_not_restored(self):
        BookTag.objects.create(book=self.book, tag=self.tag, is_active=False)
        for user in self.admins:
            self.review(user, [self.tag])
        self.assertEqual(sync_book_tags_from_reviews(self.book), [])
        self.assertFalse(BookTag.objects.get(book=self.book, tag=self.tag).is_active)

    def test_posting_review_adds_book_tag(self):
        for user in self.admins[:-1]:
            self.review(user, [self.tag])
        self.client.force_login(self.admins[-1])
        res = self.client.post(
            reverse("phone:book_detail", args=[self.book.isbn]),
            {"point": "5", "comment": "", "tags": [str(self.tag.pk)]},
        )
        self.assertEqual(res.status_code, 302)
        self.assertTrue(BookTag.objects.filter(book=self.book, tag=self.tag, is_active=True).exists())
        res = self.client.get(reverse("phone:book_detail", args=[self.book.isbn]))
        self.assertContains(res, "#泣ける")

    def test_threshold_from_manager_setting(self):
        self.review(self.admins[0], [self.tag])
        self.assertEqual(sync_book_tags_from_reviews(self.book), [])
        setting = SiteSetting.load()
        setting.book_tag_review_threshold = 1
        setting.save()
        self.assertEqual(sync_book_tags_from_reviews(self.book), [self.tag])


class SiteSettingViewTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin@example.com", "pass", role=User.Role.ADMIN)
        self.client.force_login(self.admin)
        self.url = reverse("manager:site_setting")

    def test_default_is_one(self):
        self.assertEqual(SiteSetting.load().book_tag_review_threshold, 1)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_save(self):
        res = self.client.post(self.url, {"book_tag_review_threshold": "5"})
        self.assertRedirects(res, self.url, fetch_redirect_response=False)
        self.assertEqual(SiteSetting.load().book_tag_review_threshold, 5)

    def test_invalid_value_not_saved(self):
        for bad in ("0", "abc", "101"):
            self.client.post(self.url, {"book_tag_review_threshold": bad})
        self.assertEqual(SiteSetting.load().book_tag_review_threshold, 1)


def _isbn13(first12):
    """先頭12桁にチェックデジットを付けて、正しい ISBN-13 にする。"""
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(first12))
    return first12 + str((10 - total % 10) % 10)


@override_settings(SLACK_BOT_TOKEN="")
class MaxLoansTests(TestCase):
    """システム設定の「同時に借りられる冊数」と、貸借PCでの貸出。"""

    def setUp(self):
        self.admin = User.objects.create_user("admin@example.com", "pass", role=User.Role.ADMIN)
        self.url = reverse("manager:site_setting")
        dept = Department.objects.create(name="情報システム科", course_years=2)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="pw-for-test", role=User.Role.STUDENT)
        self.student = make_student(user=user, student_no="4250001", name="生徒",
                                              department=dept, enrollment_year=2025)
        self.books = [Book.objects.create(title=f"本{i}", isbn=_isbn13(f"97840000000{i}")) for i in range(4)]
        self.lender = User.objects.create_user("lender@example.com", "pass", role=User.Role.LENDER)

    def _save(self, value):
        self.client.force_login(self.admin)
        return self.client.post(self.url, {"section": "loan", "max_loans": value})

    def _lend(self, books):
        self.client.force_login(self.lender)
        session = self.client.session
        session["selected_books_loan"] = [b.isbn for b in books]
        session.save()
        return self.client.post("/lender/auth/submit/loan/", {"student_id": "4250001", "password": "pw-for-test"})

    def test_default_is_two(self):
        self.assertEqual(SiteSetting.load().max_loans, 2)

    def test_save(self):
        res = self._save("5")
        self.assertRedirects(res, self.url, fetch_redirect_response=False)
        self.assertEqual(SiteSetting.load().max_loans, 5)

    def test_invalid_not_saved(self):
        for bad in ("0", "11", "-1", "abc", "", "2.5"):
            self._save(bad)
        self.assertEqual(SiteSetting.load().max_loans, 2)

    def test_saving_other_section_keeps_value(self):
        self._save("4")
        self.client.post(self.url, {"book_tag_review_threshold": "3"})
        self.assertEqual(SiteSetting.load().max_loans, 4)

    def test_lender_uses_setting(self):
        self._save("3")
        res = self._lend(self.books[:3])  # 3冊まで借りられる
        self.assertEqual(res.status_code, 302)
        self.assertEqual(Rental.objects.filter(student=self.student).count(), 3)
        res = self._lend(self.books[3:])  # 4冊目は借りられない
        self.assertContains(res, "同時に借りられるのは3冊までです", status_code=400)
        self.assertEqual(Rental.objects.filter(student=self.student).count(), 3)

    def _select(self, mode, books):
        self.client.force_login(self.lender)
        return self.client.post(f"/lender/selected/{mode}/", {"books": [{"isbn": b.isbn} for b in books]},
                                content_type="application/json")

    def test_scan_screen_uses_setting(self):
        self._save("3")
        self.client.force_login(self.lender)
        self.assertContains(self.client.get("/lender/scan/isbn/loan/"), "const MAX_BOOKS = 3;")
        self.assertContains(self.client.get("/lender/scan/isbn/return/"), "const MAX_BOOKS = 10;")

    def test_select_books_uses_setting(self):
        self._save("3")
        self.assertEqual(self._select("loan", self.books[:3]).status_code, 200)
        res = self._select("loan", self.books[:4])
        self.assertEqual(res.status_code, 400)
        self.assertIn("1～3冊", res.json()["error"])
        # 返却は、上限を下げる前に多く借りていた生徒も返せるよう、設定より多く選べる
        self._save("1")
        self.assertEqual(self._select("return", self.books[:4]).status_code, 200)

    def test_lowered_limit_blocks_new_loans(self):
        self._save("3")
        self._lend(self.books[:3])
        self._save("1")  # 減らしても、借りている本はそのまま
        self.assertEqual(Rental.objects.filter(student=self.student, returned_at__isnull=True).count(), 3)
        res = self._lend(self.books[3:])
        self.assertContains(res, "同時に借りられるのは1冊までです", status_code=400)


class LenderLogoutShortcutTests(TestCase):
    """システム設定の「貸借PCのログアウトのショートカットキー」。"""

    def setUp(self):
        self.admin = User.objects.create_user("admin@example.com", "pass", role=User.Role.ADMIN)
        self.client.force_login(self.admin)
        self.url = reverse("manager:site_setting")

    def _post(self, value, **extra):
        return self.client.post(self.url, {"section": "lender_shortcut", "lender_logout_shortcut": value, **extra})

    def test_default(self):
        self.assertEqual(SiteSetting.load().lender_logout_shortcut, "Ctrl+Shift+Alt+L")

    def test_save_is_normalized(self):
        res = self._post("alt + ctrl + k")
        self.assertRedirects(res, self.url, fetch_redirect_response=False)
        self.assertEqual(SiteSetting.load().lender_logout_shortcut, "Ctrl+Alt+K")
        self._post("Shift+Alt+7")
        self.assertEqual(SiteSetting.load().lender_logout_shortcut, "Shift+Alt+7")
        self._post("Ctrl+L")  # 修飾キー1つでもよい
        self.assertEqual(SiteSetting.load().lender_logout_shortcut, "Ctrl+L")
        self._post("f9")  # F1〜F12 は単独でもよい
        self.assertEqual(SiteSetting.load().lender_logout_shortcut, "F9")
        self._post("y+o+m")  # 英字だけなら3つ以上。同時押しなのでアルファベット順で保存
        self.assertEqual(SiteSetting.load().lender_logout_shortcut, "M+O+Y")
        self._post("Z+A+Q+B")
        self.assertEqual(SiteSetting.load().lender_logout_shortcut, "A+B+Q+Z")

    def test_invalid_not_saved(self):
        for bad in ("", "L", "5", "Ctrl+Shift+Enter", "Ctrl+Win+L", "Ctrl+Ctrl+L", "Ctrl+Shift+N", "Ctrl+W",
                    "Alt+F4", "F13",
                    "A+B", "A+B+1", "1+2+3", "A+A+B", "A+B+C+D+E", "Ctrl+A+B", "Ctrl+Shift", "F1+F2"):
            self._post(bad)
        self.assertEqual(SiteSetting.load().lender_logout_shortcut, "Ctrl+Shift+Alt+L")

    def test_reset_to_default(self):
        self._post("Ctrl+Alt+K")
        self._post("", reset="1")
        self.assertEqual(SiteSetting.load().lender_logout_shortcut, "Ctrl+Shift+Alt+L")

    def test_saving_threshold_keeps_shortcut(self):
        self._post("Ctrl+Alt+K")
        self.client.post(self.url, {"book_tag_review_threshold": "3"})
        setting = SiteSetting.load()
        self.assertEqual((setting.book_tag_review_threshold, setting.lender_logout_shortcut), (3, "Ctrl+Alt+K"))

    def test_lender_page_uses_letter_chord(self):
        self._post("Y+O+M")
        lender = User.objects.create_user("lender@example.com", "pass", role=User.Role.LENDER)
        self.client.force_login(lender)
        self.assertContains(self.client.get(reverse("lender:standby")), 'data-shortcut="M+O+Y"')

    def test_lender_page_uses_setting(self):
        self._post("Ctrl+Alt+K")
        lender = User.objects.create_user("lender@example.com", "pass", role=User.Role.LENDER)
        self.client.force_login(lender)
        res = self.client.get(reverse("lender:standby"))
        self.assertContains(res, 'data-shortcut="Ctrl+Alt+K"')

    def _shortcut_notices(self):
        return AdminNotice.objects.filter(notice_class__code=NoticeClass.Code.SHORTCUT_CHANGE)

    def test_change_creates_admin_notice(self):
        self._post("Ctrl+Alt+K")
        notice = self._shortcut_notices().get()
        self.assertEqual(
            (notice.detail, notice.admin_user, notice.student, notice.rental, notice.is_seen),
            ("Ctrl+Shift+Alt+L → Ctrl+Alt+K", self.admin, None, None, False),
        )

    def test_notice_is_shown_in_notice_list(self):
        self._post("Ctrl+Alt+K")
        res = self.client.get(reverse("manager:notice_list"))
        self.assertContains(res, "ログアウトキー変更")
        self.assertContains(res, "Ctrl+Shift+Alt+L → Ctrl+Alt+K")
        self.assertContains(res, "admin@example.com")
        self.assertContains(res, f'href="{self.url}"')

    def test_reset_creates_notice_only_when_changed(self):
        self._post("", reset="1")  # すでに既定値なので変わらない
        self.assertFalse(self._shortcut_notices().exists())
        self._post("Ctrl+Alt+K")
        self._post("", reset="1")
        self.assertEqual(
            list(self._shortcut_notices().order_by("pk").values_list("detail", flat=True)),
            ["Ctrl+Shift+Alt+L → Ctrl+Alt+K", "Ctrl+Alt+K → Ctrl+Shift+Alt+L"],
        )

    def test_same_or_invalid_value_creates_no_notice(self):
        self._post("ctrl+shift+alt+l")  # 正規化すると今と同じ
        self._post("L")  # 不正
        self.assertFalse(self._shortcut_notices().exists())

    def test_shortcut_notice_is_not_a_student_notice_class(self):
        self.assertFalse(
            NoticeClass.objects.for_students().filter(code=NoticeClass.Code.SHORTCUT_CHANGE).exists()
        )


@override_settings(SLACK_BOT_TOKEN="xoxb-test", SITE_URL="")
@mock.patch("library.notices.slack.send_dm")
class ReviewRequestTests(TestCase):
    """貸借PCで返却した直後の「評価のお願い」通知。"""

    def setUp(self):
        dept = Department.objects.create(name="情報システム科", course_years=2)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="pw-for-test",
                                        role=User.Role.STUDENT)
        self.student = make_student(user=user, student_no="4250001", name="生徒",
                                              department=dept, enrollment_year=2025, slack_id="U1")
        self.book = Book.objects.create(title="Django入門", isbn="9784000000001")
        today = timezone.localdate()
        self.rental = Rental.objects.create(student=self.student, book=self.book,
                                            checkout_at=at(today - timedelta(days=7)),
                                            due_date=today + timedelta(days=30), returned_at=at(today))

    def _sent_notices(self):
        return Notice.objects.filter(notice_class__code="review_request")

    def test_sends_link_to_book(self, send_dm):
        self.assertEqual(notices.send_review_requests([self.rental.id], "https://example.test/"), 1)
        slack_id, text = send_dm.call_args.args
        self.assertEqual(slack_id, "U1")
        self.assertIn("『Django入門』", text)
        self.assertIn("https://example.test/phone/books/9784000000001/", text)
        self.assertTrue(self._sent_notices().get().is_success)

    def test_not_sent_twice(self, send_dm):
        notices.send_review_requests([self.rental.id], "https://example.test")
        notices.send_review_requests([self.rental.id], "https://example.test")
        self.assertEqual(send_dm.call_count, 1)

    def test_skip_already_reviewed(self, send_dm):
        from library.models import Review
        Review.objects.create(student=self.student, book=self.book, point=4)
        self.assertEqual(notices.send_review_requests([self.rental.id], "https://example.test"), 0)
        send_dm.assert_not_called()

    def test_skip_without_slack_id(self, send_dm):
        User.objects.filter(pk=self.student.user_id).update(slack_id="")
        notices.send_review_requests([self.rental.id], "https://example.test")
        send_dm.assert_not_called()

    @override_settings(SLACK_BOT_TOKEN="")
    def test_skip_without_token(self, send_dm):
        notices.send_review_requests([self.rental.id], "https://example.test")
        send_dm.assert_not_called()
        self.assertFalse(self._sent_notices().exists())

    def test_failure_is_recorded(self, send_dm):
        send_dm.side_effect = slack.SlackError("not_in_channel")
        self.assertEqual(notices.send_review_requests([self.rental.id], "https://example.test"), 0)
        self.assertFalse(self._sent_notices().get().is_success)

    @override_settings(SITE_URL="https://yomyom.example.test", ALLOWED_HOSTS=["testserver"])
    def test_lender_return_sends_request(self, send_dm):
        """貸借PCで返却すると、評価のお願いが送られる（スレッドはその場で実行して確かめる）。"""
        Rental.objects.filter(pk=self.rental.pk).update(returned_at=None)
        lender = User.objects.create_user(email="lender@morijyobi.ac.jp", password="pw-for-test",
                                          role=User.Role.LENDER)
        self.client.force_login(lender)
        session = self.client.session
        session["selected_books_return"] = [self.book.isbn]
        session.save()

        class RunNow:
            def __init__(self, target, daemon=None):
                self.target = target

            def start(self):
                self.target()

        with mock.patch("lender.views.threading.Thread", RunNow),                 mock.patch("lender.views.connections.close_all"):
            res = self.client.post("/lender/auth/submit/return/",
                                   {"student_id": "4250001", "password": "pw-for-test"})
        self.assertEqual(res.status_code, 302)
        self.rental.refresh_from_db()
        self.assertIsNotNone(self.rental.returned_at)
        _, text = send_dm.call_args.args
        self.assertIn("https://yomyom.example.test/phone/books/9784000000001/", text)


class PhoneSettingIconTests(TestCase):
    """スマホの設定画面のアイコンは、生徒と管理者で分ける。"""

    def _get(self, user):
        self.client.force_login(user)
        return self.client.get(reverse("phone:setting"))

    def test_student_icon(self):
        dept = Department.objects.create(name="情報システム科", course_years=2)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="pw-for-test",
                                        role=User.Role.STUDENT)
        make_student(user=user, student_no="4250001", name="生徒",
                               department=dept, enrollment_year=2025)
        res = self._get(user)
        self.assertContains(res, 'class="student-icon"')
        self.assertNotContains(res, "student-icon is-admin")

    def test_admin_icon(self):
        admin = User.objects.create_user("admin@example.com", "pass", role=User.Role.ADMIN)
        res = self._get(admin)
        self.assertContains(res, 'class="student-icon is-admin"')
        self.assertNotContains(res, 'class="student-icon"')


class ForceReturnAdminNoticeTests(TestCase):
    """manager で強制返却したら、通知一覧に「強制返却」の通知が出る（普通の返却とは別）。"""

    def setUp(self):
        dept = Department.objects.create(name="情報システム科", course_years=2)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="pw-for-test",
                                        role=User.Role.STUDENT)
        self.student = make_student(user=user, student_no="4250001", name="生徒",
                                              department=dept, enrollment_year=2025)
        self.book = Book.objects.create(title="Django入門", isbn="9784000000001")
        self.rental = Rental.objects.create(student=self.student, book=self.book)
        self.admin = User.objects.create_user("admin@example.com", "pass", role=User.Role.ADMIN)
        self.client.force_login(self.admin)

    def _force_return(self):
        return self.client.post(reverse("manager:rental_force_return", args=[self.rental.id]),
                                {"reason": "卒業したため"})

    def test_creates_force_return_notice(self):
        self._force_return()
        notice = AdminNotice.objects.get(rental=self.rental)
        self.assertEqual(notice.notice_class.code, "force_return")
        self.assertEqual(notice.student, self.student)
        self.assertFalse(notice.is_seen)

    def test_notice_list_shows_force_return_without_reason(self):
        self._force_return()
        res = self.client.get(reverse("manager:notice_list"))
        self.assertContains(res, "is-force-return")
        self.assertNotContains(res, "卒業したため")  # 理由は詳細でだけ見せる
        notice = AdminNotice.objects.get(rental=self.rental)
        self.assertContains(res, reverse("manager:notice_detail", args=[notice.pk]))

    def test_notice_detail_shows_reason_and_marks_seen(self):
        self._force_return()
        notice = AdminNotice.objects.get(rental=self.rental)
        res = self.client.get(reverse("manager:notice_detail", args=[notice.pk]))
        self.assertContains(res, "卒業したため")
        self.assertContains(res, "admin@example.com")
        notice.refresh_from_db()
        self.assertTrue(notice.is_seen)

    def test_notice_pages_are_admin_only(self):
        self._force_return()
        notice = AdminNotice.objects.get(rental=self.rental)
        self.client.force_login(self.student.user)
        self.assertEqual(self.client.get(reverse("manager:notice_list")).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("manager:notice_detail", args=[notice.pk])).status_code, 403
        )

    def test_no_notice_when_already_returned(self):
        self._force_return()
        self._force_return()  # 2回目は「すでに返却済み」で何もしない
        self.assertEqual(AdminNotice.objects.filter(rental=self.rental).count(), 1)

    def test_rental_detail_links_back_to_notice_detail(self):
        self._force_return()
        notice = AdminNotice.objects.get(rental=self.rental)
        detail_url = reverse("manager:notice_detail", args=[notice.pk])
        rental_url = reverse("manager:rental_detail", args=[self.rental.id])

        # 通知詳細の「貸出詳細を見る」に、戻るための印が付いている
        res = self.client.get(detail_url + "?next=/manager/notices/%3Fpage%3D2")
        self.assertContains(res, f"{rental_url}?notice={notice.pk}")

        # 貸出詳細に「通知詳細に戻る」が出て、通知一覧のページも引き継ぐ
        res = self.client.get(rental_url, {"notice": notice.pk, "notice_next": "/manager/notices/?page=2"})
        self.assertContains(res, "通知詳細に戻る")
        self.assertContains(res, detail_url + "?next=%2Fmanager%2Fnotices%2F%3Fpage%3D2")

        # 印がなければ出ない。別の貸出の通知や、外へのURLは受け付けない
        self.assertNotContains(self.client.get(rental_url), "通知詳細に戻る")
        other = Rental.objects.create(student=self.student, book=Book.objects.create(title="別の本", isbn="9784000000002"))
        res = self.client.get(reverse("manager:rental_detail", args=[other.id]), {"notice": notice.pk})
        self.assertNotContains(res, "通知詳細に戻る")
        res = self.client.get(rental_url, {"notice": notice.pk, "notice_next": "https://evil.example/"})
        self.assertNotContains(res, "evil.example")


@override_settings(DEBUG=False)
class PageNotFoundTests(TestCase):
    """404 は自作の画面を出し、「戻る」先をアカウントに合わせる。"""

    def _get(self, path):
        res = self.client.get(path)
        self.assertEqual(res.status_code, 404)
        self.assertTemplateUsed(res, "404.html")
        return res

    def test_anonymous_goes_to_login(self):
        res = self._get("/no-such-page/")
        self.assertContains(res, "ページが見つかりません", status_code=404)
        self.assertContains(res, reverse("phone:login"), status_code=404)

    def test_student_goes_to_mypage(self):
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x", role=User.Role.STUDENT)
        self.client.force_login(user)
        res = self._get("/phone/books/9784000000999/")  # ない本（ビューの Http404）
        self.assertContains(res, reverse("phone:mypage"), status_code=404)

    def test_admin_in_manager_goes_to_manager(self):
        admin = User.objects.create_user("admin@example.com", "pass", role=User.Role.ADMIN)
        self.client.force_login(admin)
        res = self._get("/manager/rentals/999999/")
        self.assertContains(res, reverse("manager:rental_list"), status_code=404)

    def test_lender_goes_to_standby(self):
        lender = User.objects.create_user("lender@example.com", "pass", role=User.Role.LENDER)
        self.client.force_login(lender)
        res = self._get("/lender/no-such-page/")
        self.assertContains(res, reverse("lender:standby"), status_code=404)


class PermissionDeniedTests(TestCase):
    """403 は DEBUG に関係なく自作の画面を出す。"""

    def test_student_opening_manager(self):
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x", role=User.Role.STUDENT)
        self.client.force_login(user)
        res = self.client.get(reverse("manager:notice_list"))
        self.assertEqual(res.status_code, 403)
        self.assertTemplateUsed(res, "403.html")
        self.assertContains(res, "このページは開けません", status_code=403)
        self.assertContains(res, reverse("phone:mypage"), status_code=403)


class MypageLoanLimitTests(TestCase):
    """マイページに、同時に借りられる冊数（システム設定）を出す。"""

    def setUp(self):
        dept = Department.objects.create(name="情報システム科", course_years=2)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x", role=User.Role.STUDENT)
        self.student = make_student(user=user, student_no="4250001", name="生徒",
                                              department=dept, enrollment_year=2025)
        self.client.force_login(user)
        setting = SiteSetting.load()
        setting.max_loans = 3
        setting.save()

    def test_shows_limit_and_remaining(self):
        Rental.objects.create(student=self.student, book=Book.objects.create(title="本1", isbn="9784000000001"))
        res = self.client.get(reverse("phone:mypage"))
        self.assertContains(res, "1 / 3冊")
        self.assertContains(res, "同時に3冊まで借りられます（あと2冊）")

    def test_shows_when_limit_reached(self):
        for i in range(3):
            Rental.objects.create(student=self.student,
                                  book=Book.objects.create(title=f"本{i}", isbn=f"978400000001{i}"))
        res = self.client.get(reverse("phone:mypage"))
        self.assertContains(res, "3 / 3冊")
        self.assertContains(res, "同時に借りられるのは3冊までです")


@override_settings(DEBUG=True)
class PageNotFoundInDebugTests(TestCase):
    """DEBUG = True でも、HTML の 404 は自作の画面にする（JSON の 404 はそのまま）。"""

    def test_unknown_url_shows_custom_page(self):
        res = self.client.get("/no-such-page/")
        self.assertEqual(res.status_code, 404)
        self.assertContains(res, "ページが見つかりません", status_code=404)
        self.assertContains(res, reverse("phone:login"), status_code=404)

    def test_view_http404_shows_custom_page(self):
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x", role=User.Role.STUDENT)
        self.client.force_login(user)
        res = self.client.get("/phone/books/9784000000999/")
        self.assertContains(res, "ページが見つかりません", status_code=404)
        self.assertContains(res, reverse("phone:mypage"), status_code=404)

    def test_json_404_is_kept(self):
        from django.http import JsonResponse
        from config.middleware import ErrorPageMiddleware
        from django.test import RequestFactory
        mw = ErrorPageMiddleware(lambda r: JsonResponse({"error": "x"}, status=404))
        res = mw(RequestFactory().get("/lender/x/"))
        self.assertEqual(res["Content-Type"], "application/json")


class ManagerBookDetailBorrowersTests(TestCase):
    """manager の図書詳細に、今その本を借りている生徒の一覧を出す。"""

    def setUp(self):
        self.dept = Department.objects.create(name="情報システム科", course_years=2)
        self.book = Book.objects.create(title="Django入門", isbn="9784000000001", total_copies=3)
        admin = User.objects.create_user("admin@example.com", "pass", role=User.Role.ADMIN)
        self.client.force_login(admin)

    def _student(self, no, name):
        user = User.objects.create_user(email=f"s{no}@morijyobi.ac.jp", password="x", role=User.Role.STUDENT)
        return make_student(user=user, student_no=no, name=name,
                                      department=self.dept, enrollment_year=2025)

    def test_lists_only_current_borrowers(self):
        today = timezone.localdate()
        lending = Rental.objects.create(student=self._student("4250001", "貸出中さん"), book=self.book,
                                        due_date=today - timedelta(days=2))
        Rental.objects.create(student=self._student("4250002", "返却済みさん"), book=self.book,
                              checkout_at=at(today - timedelta(days=5)), returned_at=at(today))
        Rental.objects.create(student=self._student("4250003", "紛失さん"), book=self.book, is_lost=True)

        res = self.client.get(reverse("manager:book_detail", args=[self.book.isbn]))
        self.assertContains(res, "貸出中さん")
        self.assertContains(res, "2日超過")
        self.assertContains(res, "1 / 3冊")
        self.assertContains(res, reverse("manager:rental_detail", kwargs={"rental_id": lending.id}))
        self.assertNotContains(res, "返却済みさん")
        self.assertNotContains(res, "紛失さん")

    def test_no_borrowers(self):
        res = self.client.get(reverse("manager:book_detail", args=[self.book.isbn]))
        self.assertContains(res, "今この本を借りている生徒はいません")


class ManagerBookListStockTests(TestCase):
    """manager の図書一覧に、全部の冊数・貸出中の冊数・貸出可能な冊数を出す。"""

    def test_shows_counts(self):
        dept = Department.objects.create(name="情報システム科", course_years=2)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x", role=User.Role.STUDENT)
        student = make_student(user=user, student_no="4250001", name="生徒",
                                         department=dept, enrollment_year=2025)
        book = Book.objects.create(title="Django入門", isbn="9784000000001", total_copies=3)
        Rental.objects.create(student=student, book=book)
        Rental.objects.create(student=student, book=book, is_lost=True)  # 紛失は貸出中に数えない
        admin = User.objects.create_user("admin@example.com", "pass", role=User.Role.ADMIN)
        self.client.force_login(admin)

        res = self.client.get(reverse("manager:book_list"))
        self.assertContains(res, "全3冊")
        self.assertContains(res, "貸出中 1冊")
        self.assertContains(res, "貸出可能 2冊")


class ManagerBookListPageJumpTests(TestCase):
    """manager の図書一覧で、ページ番号を入れてそのページへ移動できる。"""

    def setUp(self):
        for i in range(25):  # 1ページ10件なので3ページ
            Book.objects.create(title=f"本{i:02d}", isbn=f"97840000001{i:02d}", total_copies=1)
        admin = User.objects.create_user("admin@example.com", "pass", role=User.Role.ADMIN)
        self.client.force_login(admin)

    def test_page_input_is_shown(self):
        res = self.client.get(reverse("manager:book_list"), {"q": "本", "order": "old"})
        self.assertContains(res, 'name="page"')
        self.assertContains(res, 'max="3"')
        # 検索語と並び順を引き継ぐ
        self.assertContains(res, '<input type="hidden" name="q" value="本">', html=True)
        self.assertContains(res, '<input type="hidden" name="order" value="old">', html=True)

    def test_jump_to_typed_page(self):
        res = self.client.get(reverse("manager:book_list"), {"q": "", "order": "old", "page": "3"})
        self.assertEqual(res.context["page_obj"].number, 3)
        self.assertContains(res, "本24")

    def test_out_of_range_page_goes_to_last(self):
        res = self.client.get(reverse("manager:book_list"), {"page": "99"})
        self.assertEqual(res.context["page_obj"].number, 3)


class PhoneBookSearchPageJumpTests(TestCase):
    """スマホの図書検索で、ページ番号を入れてそのページへ移動できる。"""

    def setUp(self):
        for i in range(65):  # 1ページ30件なので3ページ
            Book.objects.create(title=f"本{i:02d}", isbn=f"97840000002{i:02d}", total_copies=1)
        dept = Department.objects.create(name="情報システム科", course_years=2)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x", role=User.Role.STUDENT)
        make_student(user=user, student_no="4250001", name="生徒", department=dept, enrollment_year=2025)
        self.client.force_login(user)

    def test_page_input_keeps_search_conditions(self):
        res = self.client.get(reverse("phone:book_search"), {"q": "本", "sort": "stock"})
        self.assertContains(res, 'class="page-jump"')
        self.assertContains(res, 'max="3"')
        self.assertContains(res, '<input type="hidden" name="q" value="本">', html=True)
        self.assertContains(res, '<input type="hidden" name="sort" value="stock">', html=True)

    def test_jump_to_typed_page(self):
        res = self.client.get(reverse("phone:book_search"), {"q": "本", "sort": "stock", "page": "3"})
        self.assertEqual(res.context["page_obj"].number, 3)
        self.assertEqual(len(res.context["page_obj"]), 5)

    def test_no_input_when_one_page(self):
        res = self.client.get(reverse("phone:book_search"), {"q": "本00"})
        self.assertNotContains(res, 'class="page-jump"')


class PhoneSettingDepartmentTests(TestCase):
    """スマホの設定画面では、生徒は学科を変更できない（名前などは変更できる）。"""

    def setUp(self):
        self.dept = Department.objects.create(name="情報システム科", course_years=2)
        self.other = Department.objects.create(name="高度情報科", course_years=4)
        self.user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="pw-for-test",
                                             role=User.Role.STUDENT)
        self.student = make_student(user=self.user, student_no="4250001", name="生徒",
                                              department=self.dept, enrollment_year=2025)
        self.client.force_login(self.user)

    def test_department_is_shown_without_select(self):
        res = self.client.get(reverse("phone:setting"))
        self.assertContains(res, "情報システム科")
        self.assertNotContains(res, 'name="department"')
        self.assertNotContains(res, "高度情報科")

    def test_posted_department_is_ignored(self):
        res = self.client.post(reverse("phone:setting"), {
            "email": "s1@morijyobi.ac.jp", "student_name": "新しい名前", "department": self.other.pk,
        })
        self.assertRedirects(res, reverse("phone:setting") + "?saved=1")
        self.student.refresh_from_db()
        self.assertEqual((User.objects.get(pk=self.student.user_id).name, self.student.department), ("新しい名前", self.dept))

    def test_can_save_without_department(self):
        res = self.client.post(reverse("phone:setting"), {
            "email": "s1@morijyobi.ac.jp", "student_name": "名前だけ変更",
        })
        self.assertRedirects(res, reverse("phone:setting") + "?saved=1")
        self.student.refresh_from_db()
        self.assertEqual(User.objects.get(pk=self.student.user_id).name, "名前だけ変更")


class PhoneSettingEmailTests(TestCase):
    """スマホの設定画面では、生徒も管理者もメールアドレスを変更できない。"""

    def setUp(self):
        dept = Department.objects.create(name="情報システム科", course_years=2)
        self.user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="pw-for-test",
                                             role=User.Role.STUDENT)
        make_student(user=self.user, student_no="4250001", name="生徒",
                     department=dept, enrollment_year=2025)
        self.admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="pw-for-test",
                                              role=User.Role.ADMIN, name="管理者")

    def test_email_is_shown_without_input(self):
        self.client.force_login(self.user)
        res = self.client.get(reverse("phone:setting"))
        self.assertContains(res, "s1@morijyobi.ac.jp")
        self.assertNotContains(res, 'name="email"')

    def test_posted_email_is_ignored_for_student(self):
        self.client.force_login(self.user)
        res = self.client.post(reverse("phone:setting"), {
            "email": "4250002@morijyobi.ac.jp", "student_name": "新しい名前",
        })
        self.assertRedirects(res, reverse("phone:setting") + "?saved=1")
        self.user.refresh_from_db()
        self.assertEqual((self.user.email, self.user.name), ("s1@morijyobi.ac.jp", "新しい名前"))

    def test_posted_email_is_ignored_for_admin(self):
        self.client.force_login(self.admin)
        res = self.client.post(reverse("phone:setting"), {
            "email": "other@morijyobi.ac.jp", "student_name": "管理者",
        })
        self.assertRedirects(res, reverse("phone:setting") + "?saved=1")
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.email, "admin@morijyobi.ac.jp")

    def test_password_cannot_be_changed(self):
        self.client.force_login(self.user)
        self.assertNotContains(self.client.get(reverse("phone:setting")), 'name="new_password"')
        res = self.client.post(reverse("phone:setting"), {
            "student_name": "生徒", "current_password": "pw-for-test",
            "new_password": "New-pass-1234", "confirm_password": "New-pass-1234",
        })
        self.assertRedirects(res, reverse("phone:setting") + "?saved=1")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("pw-for-test"))


# ---------------------------------------------------------------------------
# 口コミの投稿時の学年・貸出日時
# ---------------------------------------------------------------------------

from datetime import datetime  # noqa: E402


class ReviewGradeTests(TestCase):
    def setUp(self):
        dept = Department.objects.create(name="学科", course_years=3)
        user = User.objects.create_user(email="s@morijyobi.ac.jp", password="x")
        self.student = make_student(user=user, name="生徒", student_no="1", department=dept,
                                    enrollment_year=timezone.localdate().year - 1)
        self.book = Book.objects.create(title="本", isbn="9784000000001")

    def test_grade_is_recorded_on_create(self):
        review = Review.objects.create(student=self.student, book=self.book, point=4)
        self.assertEqual(review.grade, self.student.grade)

    def test_grade_is_kept_on_update(self):
        review = Review.objects.create(student=self.student, book=self.book, point=4)
        Review.objects.filter(pk=review.pk).update(grade=1)
        review.refresh_from_db()
        review.point = 5
        review.save(update_fields=["point"])
        review.refresh_from_db()
        self.assertEqual(review.grade, 1)
        self.assertEqual(review.reviewer_name, "学科/1年")

    def test_admin_review_has_no_grade(self):
        admin = User.objects.create_user(email="a@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        review = Review.objects.create(admin_user=admin, book=self.book, point=3)
        self.assertIsNone(review.grade)
        self.assertEqual(review.reviewer_name, "先生")


class RentalDateTimeTests(TestCase):
    def setUp(self):
        dept = Department.objects.create(name="学科", course_years=3)
        user = User.objects.create_user(email="s@morijyobi.ac.jp", password="x")
        self.student = make_student(user=user, name="生徒", student_no="1", department=dept,
                                    enrollment_year=timezone.localdate().year)
        self.book = Book.objects.create(title="本", isbn="9784000000001")

    def test_checkout_records_time_and_due_date(self):
        rental = Rental.objects.create(student=self.student, book=self.book, checkout_at=at(date(2026, 11, 30), 18))
        self.assertEqual(rental.checkout_at.hour, 18)
        self.assertEqual(rental.checkout_on, date(2026, 11, 30))
        self.assertEqual(rental.due_date, date(2027, 2, 28))  # 3か月後（月末は丸める）

    def test_checkout_on_uses_local_date(self):
        # 日本時間 0:30 は UTC では前日だが、貸出日は日本時間の日付になる
        rental = Rental.objects.create(student=self.student, book=self.book,
                                       checkout_at=timezone.make_aware(datetime(2026, 12, 1, 0, 30)))
        self.assertEqual(rental.checkout_on, date(2026, 12, 1))
        self.assertIsNone(rental.returned_on)
