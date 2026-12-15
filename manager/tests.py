from datetime import date, timedelta
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse, reverse_lazy
from django.utils import timezone

from accounts.models import Department, GraduationDateLog, Student, User
from accounts.testing import at, make_student
from library.models import Book, NoticeClass, NoticeDate
from manager.forms import StudentForm


class RegularNoticeDetailTests(TestCase):
    def setUp(self):
        admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(admin)
        self.nc = NoticeClass.objects.create(name="定期", text="本文", target=NoticeClass.Target.LENDING)
        self.date = NoticeDate.objects.create(notice_class=self.nc, notice_month=4, notice_day=1)
        self.url = reverse("manager:regular_notice_detail", args=[self.nc.pk])

    def post_data(self, rows, **class_fields):
        data = {"name": "定期", "text": "本文", "target": NoticeClass.Target.LENDING, **class_fields}
        data.update({
            "dates-TOTAL_FORMS": len(rows),
            "dates-INITIAL_FORMS": sum(1 for r in rows if "id" in r),
            "dates-MIN_NUM_FORMS": 0,
            "dates-MAX_NUM_FORMS": 1000,
        })
        for i, row in enumerate(rows):
            for key, value in row.items():
                data[f"dates-{i}-{key}"] = value
        return data

    def test_get(self):
        res = self.client.get(self.url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "通知日を追加")

    def test_edit_class_and_dates(self):
        rows = [
            {"id": self.date.pk, "notice_month": 5, "notice_day": 10},
            {"notice_month": 2, "notice_day": 1, "interval_days": 7, "end_month": 3, "end_day": 31},
        ]
        res = self.client.post(self.url, self.post_data(rows, name="新しい名前", target="graduating"))
        self.assertRedirects(res, self.url)
        self.nc.refresh_from_db()
        self.assertEqual((self.nc.name, self.nc.target), ("新しい名前", "graduating"))
        self.assertEqual(
            sorted(self.nc.dates.values_list("notice_month", "notice_day", "interval_days")),
            [(2, 1, 7), (5, 10, None)],
        )

    def test_delete_date(self):
        rows = [{"id": self.date.pk, "notice_month": 4, "notice_day": 1, "DELETE": "on"}]
        self.client.post(self.url, self.post_data(rows))
        self.assertFalse(self.nc.dates.exists())

    def test_invalid_date_is_not_saved(self):
        rows = [{"id": self.date.pk, "notice_month": 2, "notice_day": 30}]
        res = self.client.post(self.url, self.post_data(rows, name="変えた"))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "存在しない日付です。")
        self.nc.refresh_from_db()
        self.assertEqual(self.nc.name, "定期")

    def test_duplicate_dates(self):
        rows = [
            {"id": self.date.pk, "notice_month": 4, "notice_day": 1},
            {"notice_month": 4, "notice_day": 1},
        ]
        res = self.client.post(self.url, self.post_data(rows))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.nc.dates.count(), 1)

    def test_target_has_no_empty_choice(self):
        res = self.client.get(self.url)
        choices = [value for value, _ in res.context["form"].fields["target"].choices]
        self.assertNotIn("", choices)
        self.assertNotContains(res, "定期通知にしない</option>")

    def test_cannot_clear_target(self):
        rows = [{"id": self.date.pk, "notice_month": 4, "notice_day": 1, "DELETE": "on"}]
        res = self.client.post(self.url, self.post_data(rows, target=""))
        self.assertEqual(res.status_code, 200)
        self.nc.refresh_from_db()
        self.assertEqual(self.nc.target, NoticeClass.Target.LENDING)
        self.assertTrue(self.nc.dates.exists())

    def test_delete_all_dates_keeps_target(self):
        rows = [{"id": self.date.pk, "notice_month": 4, "notice_day": 1, "DELETE": "on"}]
        res = self.client.post(self.url, self.post_data(rows))
        self.assertRedirects(res, self.url)
        self.nc.refresh_from_db()
        self.assertEqual(self.nc.target, NoticeClass.Target.LENDING)
        self.assertFalse(self.nc.dates.exists())


class EventNoticeTargetLockTests(TestCase):
    """日付が決まっていない通知（送り先が空）は、送り先を変えられない。"""

    def setUp(self):
        admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(admin)
        self.nc = NoticeClass.objects.get(code=NoticeClass.Code.DUE_SOON)
        self.url = reverse("manager:regular_notice_detail", args=[self.nc.pk])

    post_data = RegularNoticeDetailTests.post_data

    def test_get_shows_locked_target_without_dates(self):
        res = self.client.get(self.url)
        self.assertNotIn("target", res.context["form"].fields)
        self.assertNotContains(res, 'name="target"')
        self.assertNotContains(res, "通知日を追加")

    def test_post_cannot_set_target(self):
        res = self.client.post(self.url, self.post_data([], name="期限前", target=NoticeClass.Target.LENDING))
        self.assertRedirects(res, self.url)
        self.nc.refresh_from_db()
        self.assertEqual(self.nc.name, "期限前")
        self.assertIsNone(self.nc.target)

    def test_scheduled_notice_target_is_editable(self):
        graduation = NoticeClass.objects.get(code=NoticeClass.Code.GRADUATION)
        res = self.client.get(reverse("manager:regular_notice_detail", args=[graduation.pk]))
        self.assertIn("target", res.context["form"].fields)
        self.assertContains(res, "通知日を追加")


class RegularNoticeAddTests(TestCase):
    url = reverse_lazy("manager:regular_notice_add")

    def setUp(self):
        admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(admin)

    post_data = RegularNoticeDetailTests.post_data

    def test_get(self):
        res = self.client.get(self.url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "通知種別の作成")

    def test_create_with_dates(self):
        rows = [
            {"notice_month": 2, "notice_day": 1, "interval_days": 7, "end_month": 3, "end_day": 31},
            {"notice_month": 4, "notice_day": 1, "DELETE": "on"},  # 削除にした行は作らない
        ]
        res = self.client.post(self.url, self.post_data(rows, name="新しい通知"))
        nc = NoticeClass.objects.get(name="新しい通知")
        self.assertRedirects(res, reverse("manager:regular_notice_detail", args=[nc.pk]))
        self.assertIsNone(nc.code)
        self.assertEqual(nc.target, NoticeClass.Target.LENDING)
        self.assertEqual(list(nc.dates.values_list("notice_month", "notice_day", "interval_days")), [(2, 1, 7)])

    def test_create_without_target(self):
        res = self.client.post(self.url, self.post_data([], name="お知らせ", target=""))
        nc = NoticeClass.objects.get(name="お知らせ")
        self.assertRedirects(res, reverse("manager:regular_notice_detail", args=[nc.pk]))
        self.assertIsNone(nc.target)

    def test_required_fields(self):
        res = self.client.post(self.url, self.post_data([], name="", text=""))
        self.assertEqual(res.status_code, 200)
        self.assertFalse(NoticeClass.objects.filter(name="").exists())

    def test_invalid_date_creates_nothing(self):
        before = NoticeClass.objects.count()
        rows = [{"notice_month": 2, "notice_day": 30}]
        res = self.client.post(self.url, self.post_data(rows, name="作られない"))
        self.assertContains(res, "存在しない日付です。")
        self.assertEqual(NoticeClass.objects.count(), before)

    def test_dates_without_target_creates_nothing(self):
        rows = [{"notice_month": 4, "notice_day": 1}]
        res = self.client.post(self.url, self.post_data(rows, name="作られない", target=""))
        self.assertContains(res, "通知日をすべて削除するか", count=1)
        self.assertFalse(NoticeClass.objects.filter(name="作られない").exists())

    def test_duplicate_dates_creates_nothing(self):
        rows = [{"notice_month": 4, "notice_day": 1}, {"notice_month": 4, "notice_day": 1}]
        res = self.client.post(self.url, self.post_data(rows, name="作られない"))
        self.assertEqual(res.status_code, 200)
        self.assertFalse(NoticeClass.objects.filter(name="作られない").exists())


class DepartmentReactivateTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(self.admin)
        self.active = Department.objects.create(name="有効な学科", course_years=2)
        self.inactive = Department.objects.create(name="消した学科", course_years=4, is_active=False)
        self.list_url = reverse("manager:department_list")
        self.inactive_url = f"{self.list_url}?mode=inactive"

    def reactivate(self, dept):
        return self.client.post(reverse("manager:department_reactivate", args=[dept.pk]), follow=True)

    def test_normal_list_shows_only_active(self):
        res = self.client.get(self.list_url)
        self.assertContains(res, "有効な学科")
        self.assertNotContains(res, "消した学科")
        self.assertContains(res, 'id="dept-form"')

    def test_inactive_list_shows_only_inactive(self):
        res = self.client.get(self.inactive_url)
        self.assertContains(res, "消した学科")
        self.assertNotContains(res, "有効な学科")
        self.assertNotContains(res, 'id="dept-form"')

    def test_reactivate(self):
        res = self.reactivate(self.inactive)
        self.assertRedirects(res, self.inactive_url)
        self.assertContains(res, "「消した学科」を復活しました。")
        self.inactive.refresh_from_db()
        self.assertTrue(self.inactive.is_active)
        self.assertEqual(self.inactive.course_years, 4)

    def test_reactivate_active_department_does_nothing(self):
        self.assertContains(self.reactivate(self.active), "無効化されていません")

    def test_get_not_allowed(self):
        res = self.client.get(reverse("manager:department_reactivate", args=[self.inactive.pk]))
        self.assertEqual(res.status_code, 405)

    def test_non_admin_forbidden(self):
        self.client.force_login(User.objects.create_user(email="s@morijyobi.ac.jp", password="x"))
        self.assertEqual(self.reactivate(self.inactive).status_code, 403)
        self.inactive.refresh_from_db()
        self.assertFalse(self.inactive.is_active)


class UserEditTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(self.admin)
        self.year = timezone.localdate().year
        self.dept = Department.objects.create(name="学科A", course_years=3)
        self.other = Department.objects.create(name="学科B", course_years=4)
        self.closed = Department.objects.create(name="旧学科", course_years=3, is_active=False)
        self.student = self.make_student("4250001", "生徒一")
        self.make_student("4250002", "生徒二")
        self.url = reverse("manager:user_edit", args=[self.student.user_id])
        self.detail = reverse("manager:user_detail", args=[self.student.user_id])

    def make_student(self, no, name):
        user = User.objects.create_user(email=f"{no}@morijyobi.ac.jp", password="x")
        return make_student(
            user=user, student_no=no, name=name, department=self.dept, enrollment_year=self.year,
        )

    def post(self, **kwargs):
        return self.client.post(self.url, {
            "student_no": "4250001", "name": "生徒一",
            "department": self.dept.pk, "enrollment_year": self.year, **kwargs,
        })

    def assert_rejected(self, res, field, text=""):
        self.assertIn(field, res.context["form"].errors)
        self.assertContains(res, text)
        self.assertContains(res, 'getElementById("editModal")')  # モーダルを開き直す
        after = Student.objects.get(pk=self.student.pk)
        for f in ("student_no", "department_id", "enrollment_year"):
            self.assertEqual(getattr(after, f), getattr(self.student, f))

    def test_detail_shows_form_closed(self):
        res = self.client.get(self.detail)
        self.assertContains(res, 'value="4250001"')
        self.assertNotContains(res, 'getElementById("editModal")')

    def test_edit_all_fields(self):
        res = self.post(student_no=" 4250009 ", name="新しい名前",
                        department=self.other.pk, enrollment_year=self.year - 1)
        self.assertRedirects(res, self.detail)
        s = Student.objects.get(pk=self.student.pk)
        self.assertEqual(
            (s.student_no, s.user.name, s.department, s.enrollment_year),
            ("4250009", "新しい名前", self.other, self.year - 1),
        )

    def test_no_change(self):
        self.assertRedirects(self.post(), self.detail)

    def test_duplicate_student_no(self):
        self.assert_rejected(self.post(student_no="4250002"), "student_no", "この学籍番号はすでに登録されています。")

    def test_blank_name_keeps_header(self):
        res = self.post(name=" ", student_no="999")
        self.assert_rejected(res, "name", "is-invalid")
        self.assertEqual(res.context["student"].student_no, "4250001")

    def test_year_out_of_range(self):
        for year in (1999, self.year + 1):
            self.assert_rejected(self.post(enrollment_year=year), "enrollment_year", "入学年は2000")

    def test_past_graduation(self):
        self.assert_rejected(self.post(enrollment_year=self.year - 6), "enrollment_year", "が過ぎてしまいます。")

    def test_past_graduation_allowed_for_inactive_user(self):
        User.objects.filter(pk=self.student.user_id).update(is_active=False)
        self.assertRedirects(self.post(enrollment_year=self.year - 6), self.detail)

    def test_inactive_department_only_if_current(self):
        self.assert_rejected(self.post(department=self.closed.pk), "department")
        Student.objects.filter(pk=self.student.pk).update(department=self.closed)
        self.assertRedirects(self.post(department=self.closed.pk, name="改名"), self.detail)

    def test_permission_and_method(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.force_login(self.student.user)
        self.assertEqual(self.post().status_code, 403)


class RegularNoticeDeleteTests(TestCase):
    def setUp(self):
        admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(admin)
        self.custom = NoticeClass.objects.create(name="追加した通知", text="本文", target=NoticeClass.Target.LENDING)
        NoticeDate.objects.create(notice_class=self.custom, notice_month=4, notice_day=1)

    def delete(self, nc):
        return self.client.post(reverse("manager:regular_notice_delete", args=[nc.pk]), follow=True)

    def add_history(self, nc):
        from library.models import AdminNotice, Book, Rental
        dept = Department.objects.create(name="学科", course_years=2)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x")
        student = make_student(user=user, student_no="4250001", name="生徒",
                                         department=dept, enrollment_year=timezone.localdate().year)
        rental = Rental.objects.create(student=student, book=Book.objects.create(title="本", isbn="9780000000001"))
        AdminNotice.objects.create(notice_class=nc, student=student, rental=rental)

    def test_delete_custom_class(self):
        res = self.delete(self.custom)
        self.assertRedirects(res, reverse("manager:regular_notice_list"))
        self.assertContains(res, "通知種別「追加した通知」を削除しました。")
        self.assertFalse(NoticeClass.objects.filter(pk=self.custom.pk).exists())
        self.assertFalse(NoticeDate.objects.filter(notice_class_id=self.custom.pk).exists())

    def test_detail_shows_delete_button_only_for_custom(self):
        res = self.client.get(reverse("manager:regular_notice_detail", args=[self.custom.pk]))
        self.assertContains(res, 'id="delete-form"')
        system = NoticeClass.objects.get(code=NoticeClass.Code.DUE_SOON)
        res = self.client.get(reverse("manager:regular_notice_detail", args=[system.pk]))
        self.assertNotContains(res, "この通知種別を削除")

    def test_system_classes_cannot_be_deleted(self):
        for nc in NoticeClass.objects.for_students().exclude(code=None):
            res = self.delete(nc)
            self.assertContains(res, "システムが使う通知種別のため削除できません")
        for nc in NoticeClass.objects.filter(code__in=NoticeClass.ADMIN_CODES):
            self.assertEqual(self.delete(nc).status_code, 404)
        self.assertEqual(NoticeClass.objects.exclude(code=None).count(), len(NoticeClass.Code))

    def test_class_with_history_cannot_be_deleted(self):
        self.add_history(self.custom)
        res = self.client.get(reverse("manager:regular_notice_detail", args=[self.custom.pk]))
        self.assertNotContains(res, 'id="delete-form"')
        self.assertContains(self.delete(self.custom), "送信履歴があるため削除できません")
        self.assertTrue(NoticeClass.objects.filter(pk=self.custom.pk).exists())

    def test_get_not_allowed(self):
        res = self.client.get(reverse("manager:regular_notice_delete", args=[self.custom.pk]))
        self.assertEqual(res.status_code, 405)

    def test_non_admin_forbidden(self):
        self.client.force_login(User.objects.create_user(email="s@morijyobi.ac.jp", password="x"))
        self.assertEqual(self.delete(self.custom).status_code, 403)
        self.assertTrue(NoticeClass.objects.filter(pk=self.custom.pk).exists())


class AdminNoticeCodeLookupTests(TestCase):
    """管理者向け通知の種別は名前を変えてもコードで見つかる。"""

    def test_create_admin_notices_after_rename(self):
        from datetime import timedelta
        from io import StringIO

        from django.core.management import call_command

        from library.models import AdminNotice, Book, Rental

        NoticeClass.objects.filter(code=NoticeClass.Code.LONG_LOAN).update(name="長期貸出")
        dept = Department.objects.create(name="学科", course_years=2)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x")
        student = make_student(user=user, student_no="4250001", name="生徒",
                                         department=dept, enrollment_year=timezone.localdate().year)
        Rental.objects.create(student=student, book=Book.objects.create(title="本", isbn="9780000000001"),
                              checkout_at=at(timezone.localdate() - timedelta(days=200)))
        call_command("create_admin_notices", stdout=StringIO())
        self.assertTrue(AdminNotice.objects.filter(notice_class__code=NoticeClass.Code.LONG_LOAN).exists())


class DueSoonAdminNoticeTests(TestCase):
    """返却期限がシステム設定の日数以内に迫った貸出に、管理者向けの「返却期限間近」通知を作る。"""

    def setUp(self):
        from library.models import Book, SiteSetting
        setting = SiteSetting.load()
        setting.due_soon_days = 7
        setting.save()
        dept = Department.objects.create(name="学科", course_years=2)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x")
        self.student = make_student(user=user, student_no="4250001", name="生徒",
                                    department=dept, enrollment_year=timezone.localdate().year)
        self.book = Book.objects.create(title="本", isbn="9780000000001", total_copies=10)
        self.today = timezone.localdate()

    def rent(self, due_in_days, **kwargs):
        from datetime import timedelta

        from library.models import Rental
        return Rental.objects.create(student=self.student, book=self.book, checkout_at=at(self.today - timedelta(days=1)),
                                     due_date=self.today + timedelta(days=due_in_days), **kwargs)

    def run_command(self):
        from io import StringIO

        from django.core.management import call_command
        call_command("create_admin_notices", stdout=StringIO())

    def due_soon_rental_ids(self):
        from library.models import AdminNotice
        return set(AdminNotice.objects.filter(notice_class__code=NoticeClass.Code.DUE_SOON_ADMIN)
                   .values_list("rental_id", flat=True))

    def test_only_rentals_within_days(self):
        today_due = self.rent(0)
        within = self.rent(7)
        too_far = self.rent(8)
        overdue = self.rent(-1)
        self.run_command()
        ids = self.due_soon_rental_ids()
        self.assertIn(today_due.pk, ids)
        self.assertIn(within.pk, ids)
        self.assertNotIn(too_far.pk, ids)
        self.assertNotIn(overdue.pk, ids)

    def test_uses_site_setting_days(self):
        # システム設定の「返却期限前の通知を送る日」を変えると、管理者向けの通知もその日数で判定する
        from library.models import SiteSetting
        setting = SiteSetting.load()
        setting.due_soon_days = 3
        setting.save()
        within = self.rent(3)
        outside = self.rent(4)
        self.run_command()
        ids = self.due_soon_rental_ids()
        self.assertIn(within.pk, ids)
        self.assertNotIn(outside.pk, ids)

    def test_returned_or_lost_rentals_excluded(self):
        returned = self.rent(3, returned_at=timezone.now())
        lost = self.rent(3, is_lost=True)
        self.run_command()
        self.assertFalse(self.due_soon_rental_ids() & {returned.pk, lost.pk})

    def test_not_created_twice(self):
        from library.models import AdminNotice
        self.rent(3)
        self.run_command()
        self.run_command()
        self.assertEqual(
            AdminNotice.objects.filter(notice_class__code=NoticeClass.Code.DUE_SOON_ADMIN).count(), 1
        )

    def test_shown_in_notice_list(self):
        self.rent(3)
        self.run_command()
        admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(admin)
        res = self.client.get(reverse("manager:notice_list"))
        self.assertContains(res, "is-due-soon")
        self.assertContains(res, "返却期限間近")


class OverdueAdminNoticeTests(TestCase):
    """返却期限の翌日になっても返却されていない貸出に、管理者向けの「返却期限切れ」通知を作る。"""

    def setUp(self):
        dept = Department.objects.create(name="学科", course_years=2)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x")
        self.student = make_student(user=user, student_no="4250001", name="生徒",
                                    department=dept, enrollment_year=timezone.localdate().year)
        self.book = Book.objects.create(title="本", isbn="9780000000001", total_copies=10)
        self.today = timezone.localdate()

    def rent(self, due_in_days, **kwargs):
        from library.models import Rental
        return Rental.objects.create(student=self.student, book=self.book,
                                     checkout_at=at(self.today - timedelta(days=30)),
                                     due_date=self.today + timedelta(days=due_in_days), **kwargs)

    def run_command(self):
        from io import StringIO

        from django.core.management import call_command
        call_command("create_admin_notices", stdout=StringIO())

    def overdue_rental_ids(self):
        from library.models import AdminNotice
        return set(AdminNotice.objects.filter(notice_class__code=NoticeClass.Code.OVERDUE_ADMIN)
                   .values_list("rental_id", flat=True))

    def test_created_from_day_after_due(self):
        due_today = self.rent(0)
        one_day_over = self.rent(-1)
        long_over = self.rent(-10)  # 実行しなかった日があっても、まだなければ作る
        self.run_command()
        ids = self.overdue_rental_ids()
        self.assertNotIn(due_today.pk, ids)
        self.assertIn(one_day_over.pk, ids)
        self.assertIn(long_over.pk, ids)

    def test_returned_or_lost_rentals_excluded(self):
        returned = self.rent(-1, returned_at=timezone.now())
        lost = self.rent(-1, is_lost=True)
        self.run_command()
        self.assertFalse(self.overdue_rental_ids() & {returned.pk, lost.pk})

    def test_not_created_twice(self):
        self.rent(-1)
        self.run_command()
        self.run_command()
        self.assertEqual(len(self.overdue_rental_ids()), 1)

    def test_shown_in_notice_list(self):
        self.rent(-1)
        self.run_command()
        admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(admin)
        res = self.client.get(reverse("manager:notice_list"))
        self.assertContains(res, "is-overdue")
        self.assertContains(res, "返却期限切れ</span>")


class NoticeListAccessTests(TestCase):
    """通知管理（管理者向け通知の一覧・既読）は管理者だけが使える。"""

    def setUp(self):
        from library.models import AdminNotice, Book, Rental
        dept = Department.objects.create(name="学科", course_years=2)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x")
        self.student_user = user
        student = make_student(user=user, student_no="4250001", name="生徒",
                                         department=dept, enrollment_year=timezone.localdate().year)
        rental = Rental.objects.create(student=student, book=Book.objects.create(title="本", isbn="9780000000001"))
        self.notice = AdminNotice.objects.create(
            notice_class=NoticeClass.objects.get(code=NoticeClass.Code.LEND), student=student, rental=rental,
        )
        self.list_url = reverse("manager:notice_list")
        self.seen_url = reverse("manager:notice_mark_seen", args=[self.notice.pk])

    def test_anonymous_redirected_to_login(self):
        self.assertEqual(self.client.get(self.list_url).status_code, 302)
        self.assertEqual(self.client.post(self.seen_url).status_code, 302)
        self.notice.refresh_from_db()
        self.assertFalse(self.notice.is_seen)

    def test_non_admin_forbidden(self):
        self.client.force_login(self.student_user)
        self.assertEqual(self.client.get(self.list_url).status_code, 403)
        self.assertEqual(self.client.post(self.seen_url).status_code, 403)
        self.notice.refresh_from_db()
        self.assertFalse(self.notice.is_seen)

    def test_admin_can_use(self):
        self.client.force_login(
            User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        )
        self.assertEqual(self.client.get(self.list_url).status_code, 200)
        self.client.post(self.seen_url)
        self.notice.refresh_from_db()
        self.assertTrue(self.notice.is_seen)


class AdminNoticeClassSeparationTests(TestCase):
    """管理者向けの通知種別（貸出・返却など）は通知内容・送信設定に出さず、定期通知にもできない。"""

    def setUp(self):
        admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(admin)
        self.lend = NoticeClass.objects.get(code=NoticeClass.Code.LEND)

    def test_list_excludes_admin_classes(self):
        res = self.client.get(reverse("manager:regular_notice_list"))
        names = {row["notice_class"].name for row in res.context["rows"]}
        self.assertIn("返却期限前", names)
        self.assertTrue(names.isdisjoint({"貸出", "返却", "4か月貸出中", "卒業間近"}))

    def test_list_keeps_custom_classes(self):
        NoticeClass.objects.create(name="追加した通知", text="本文")
        res = self.client.get(reverse("manager:regular_notice_list"))
        self.assertContains(res, "追加した通知")

    def test_list_splits_scheduled_and_event(self):
        NoticeClass.objects.create(name="追加した通知", text="本文")
        res = self.client.get(reverse("manager:regular_notice_list"))
        sections = {s["key"]: {row["notice_class"].name for row in s["rows"]} for s in res.context["sections"]}
        self.assertIn("卒業前の返却", sections["scheduled"])
        self.assertTrue({"返却期限前", "返却期限超過", "追加した通知"} <= sections["event"])
        self.assertNotIn("卒業前の返却", sections["event"])

    def test_admin_class_detail_is_404(self):
        res = self.client.get(reverse("manager:regular_notice_detail", args=[self.lend.pk]))
        self.assertEqual(res.status_code, 404)
        res = self.client.post(reverse("manager:regular_notice_detail", args=[self.lend.pk]),
                               {"name": "貸出", "text": "t", "target": "lending"})
        self.assertEqual(res.status_code, 404)
        self.lend.refresh_from_db()
        self.assertIsNone(self.lend.target)

    def test_model_rejects_target_on_admin_class(self):
        from django.core.exceptions import ValidationError
        self.lend.target = NoticeClass.Target.LENDING
        with self.assertRaises(ValidationError) as cm:
            self.lend.full_clean()
        self.assertIn("target", cm.exception.message_dict)

    def test_scheduled_sending_skips_admin_class(self):
        from datetime import date
        from library import notices
        from library.models import Book, Rental

        today = date(2027, 4, 1)
        dept = Department.objects.create(name="学科", course_years=4)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x")
        student = make_student(user=user, student_no="4250001", name="生徒",
                                         department=dept, enrollment_year=2026)
        Rental.objects.create(student=student, book=Book.objects.create(title="本", isbn="9780000000001"),
                              checkout_at=at(date(2027, 3, 1)))

        # DB を直接書き換えて送り先を入れても、管理者向けの種別は送らない
        NoticeClass.objects.filter(pk=self.lend.pk).update(target=NoticeClass.Target.LENDING)
        NoticeDate.objects.create(notice_class=self.lend, notice_month=4, notice_day=1)
        # 比較用：同じ条件の生徒向けの種別は送られる
        custom = NoticeClass.objects.create(name="追加", text="t", target=NoticeClass.Target.LENDING)
        NoticeDate.objects.create(notice_class=custom, notice_month=4, notice_day=1)

        scheduled = [nc for nc, _ in notices.find_scheduled(today)]
        self.assertIn(custom, scheduled)
        self.assertNotIn(self.lend, scheduled)


class RegularNoticeToggleTests(TestCase):
    """日付が決まっている通知（送り先あり）だけ ON・OFF を切り替えられる。"""

    def setUp(self):
        admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(admin)
        self.scheduled = NoticeClass.objects.create(name="定期", text="本文", target=NoticeClass.Target.LENDING)
        NoticeDate.objects.create(notice_class=self.scheduled, notice_month=4, notice_day=1)
        self.event = NoticeClass.objects.get(code=NoticeClass.Code.DUE_SOON)
        self.list_url = reverse("manager:regular_notice_list")

    def toggle(self, nc, value):
        return self.client.post(reverse("manager:regular_notice_toggle", args=[nc.pk]),
                                {"is_enabled": value}, follow=True)

    def test_turn_off_and_on(self):
        res = self.toggle(self.scheduled, "0")
        self.assertRedirects(res, self.list_url)
        self.assertContains(res, "「定期」を OFF にしました。")
        self.assertContains(res, "送信停止中")
        self.scheduled.refresh_from_db()
        self.assertFalse(self.scheduled.is_enabled)

        self.assertContains(self.toggle(self.scheduled, "1"), "「定期」を ON にしました。")
        self.scheduled.refresh_from_db()
        self.assertTrue(self.scheduled.is_enabled)

    def test_switch_only_on_scheduled_cards(self):
        res = self.client.get(self.list_url)
        self.assertContains(res, reverse("manager:regular_notice_toggle", args=[self.scheduled.pk]))
        self.assertNotContains(res, reverse("manager:regular_notice_toggle", args=[self.event.pk]))

    def test_event_notice_cannot_be_toggled(self):
        res = self.toggle(self.event, "0")
        self.assertContains(res, "日付が決まっていない通知のため")
        self.event.refresh_from_db()
        self.assertTrue(self.event.is_enabled)

    def test_admin_notice_class_is_404(self):
        lend = NoticeClass.objects.get(code=NoticeClass.Code.LEND)
        self.assertEqual(self.toggle(lend, "0").status_code, 404)

    def test_get_not_allowed(self):
        res = self.client.get(reverse("manager:regular_notice_toggle", args=[self.scheduled.pk]))
        self.assertEqual(res.status_code, 405)

    def test_non_admin_forbidden(self):
        self.client.force_login(User.objects.create_user(email="s@morijyobi.ac.jp", password="x"))
        self.assertEqual(self.toggle(self.scheduled, "0").status_code, 403)
        self.scheduled.refresh_from_db()
        self.assertTrue(self.scheduled.is_enabled)

    def test_detail_form_saves_switch(self):
        url = reverse("manager:regular_notice_detail", args=[self.scheduled.pk])
        date = self.scheduled.dates.get()
        data = {
            "name": "定期", "text": "本文", "target": NoticeClass.Target.LENDING,  # is_enabled なし = OFF
            "dates-TOTAL_FORMS": 1, "dates-INITIAL_FORMS": 1, "dates-MIN_NUM_FORMS": 0, "dates-MAX_NUM_FORMS": 1000,
            "dates-0-id": date.pk, "dates-0-notice_month": 4, "dates-0-notice_day": 1,
        }
        self.assertRedirects(self.client.post(url, data), url)
        self.scheduled.refresh_from_db()
        self.assertFalse(self.scheduled.is_enabled)
        self.assertTrue(self.scheduled.dates.exists())  # 通知日は残る

    def test_event_detail_has_no_switch(self):
        res = self.client.get(reverse("manager:regular_notice_detail", args=[self.event.pk]))
        self.assertNotIn("is_enabled", res.context["form"].fields)
        # POST で送られても変わらない
        self.client.post(reverse("manager:regular_notice_detail", args=[self.event.pk]), {
            "name": self.event.name, "text": self.event.text, "is_enabled": "",
            "dates-TOTAL_FORMS": 0, "dates-INITIAL_FORMS": 0, "dates-MIN_NUM_FORMS": 0, "dates-MAX_NUM_FORMS": 1000,
        })
        self.event.refresh_from_db()
        self.assertTrue(self.event.is_enabled)

    def test_disabled_class_is_not_sent(self):
        from datetime import date

        from library import notices
        from library.models import Book, Rental

        dept = Department.objects.create(name="学科", course_years=4)
        user = User.objects.create_user(email="s1@morijyobi.ac.jp", password="x")
        student = make_student(user=user, student_no="4250001", name="生徒",
                                         department=dept, enrollment_year=2026)
        Rental.objects.create(student=student, book=Book.objects.create(title="本", isbn="9780000000001"),
                              checkout_at=at(date(2027, 3, 1)))
        today = date(2027, 4, 1)
        self.assertIn(self.scheduled, [nc for nc, _ in notices.find_scheduled(today)])
        NoticeClass.objects.filter(pk=self.scheduled.pk).update(is_enabled=False)
        self.assertNotIn(self.scheduled, [nc for nc, _ in notices.find_scheduled(today)])


class ForceReturnIsAdminNoticeTests(TestCase):
    def test_force_return_hidden_from_regular_notices(self):
        admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(admin)
        nc = NoticeClass.objects.get(code=NoticeClass.Code.FORCE_RETURN)
        self.assertTrue(nc.is_admin_notice)
        res = self.client.get(reverse("manager:regular_notice_list"))
        self.assertNotIn(nc, [row["notice_class"] for row in res.context["rows"]])
        self.assertEqual(self.client.get(reverse("manager:regular_notice_detail", args=[nc.pk])).status_code, 404)


class NoticePlaceholderChipTests(TestCase):
    """通知文の置き換え文字ボタンは、その種別で使えるものだけ出す。"""

    def setUp(self):
        admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(admin)

    def chips(self, code=None, url=None):
        if url is None:
            nc = NoticeClass.objects.get(code=code)
            url = reverse("manager:regular_notice_detail", args=[nc.pk])
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        return [name for name, _ in res.context["placeholders"]], res

    def test_review_request_has_url(self):
        names, res = self.chips(NoticeClass.Code.REVIEW_REQUEST)
        self.assertEqual(names, ["name", "title", "url"])
        self.assertContains(res, 'data-ph="{url}"')

    def test_welcome_has_url_but_no_book(self):
        names, res = self.chips(NoticeClass.Code.WELCOME)
        self.assertEqual(names, ["name", "url"])
        self.assertNotContains(res, 'data-ph="{title}"')

    def test_others_have_no_url(self):
        for code in (NoticeClass.Code.DUE_SOON, NoticeClass.Code.GRADUATION):
            names, res = self.chips(code)
            self.assertEqual(names, ["name", "title", "due_date", "days"])
            self.assertNotContains(res, 'data-ph="{url}"')
        names, res = self.chips(url=reverse("manager:regular_notice_add"))
        self.assertNotIn("url", names)

    def test_placeholders_match_rendering(self):
        """ボタンに出す置き換え文字は、実際の送信で置き換わる（未知の {xxx} にならない）。"""
        from library import notices
        values = {"name": "生徒", "title": "本", "due_date": "2027/01/01", "days": 3, "url": "http://x"}
        for code in (NoticeClass.Code.REVIEW_REQUEST, NoticeClass.Code.WELCOME):
            nc = NoticeClass.objects.get(code=code)
            names = [n for n, _ in notices.placeholders_for(nc)]
            nc.text = "".join("{%s}" % n for n in names)
            self.assertNotIn("{", notices._render(nc, **{n: values[n] for n in names}))
class GraduationDateEditTests(TestCase):
    """ユーザー詳細の編集で卒業日（年月日）を直接変更する。変更すると履歴が残る。"""

    def setUp(self):
        self.admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(self.admin)
        self.year = timezone.localdate().year
        self.dept = Department.objects.create(name="学科A", course_years=2)
        self.other = Department.objects.create(name="学科B", course_years=4)
        user = User.objects.create_user(email="4250001@morijyobi.ac.jp", password="x")
        self.student = make_student(
            user=user, student_no="4250001", name="生徒一", department=self.dept, enrollment_year=self.year,
        )
        self.standard = date(self.year + 2, 3, 31)  # 入学年 + 修業年限 の3/31
        self.url = reverse("manager:user_edit", args=[user.pk])
        self.detail = reverse("manager:user_detail", args=[user.pk])

    def post(self, **kwargs):
        data = {
            "student_no": "4250001", "name": "生徒一",
            "department": self.dept.pk, "enrollment_year": self.year,
            "graduation_date": self.standard.isoformat(), **kwargs,
        }
        return self.client.post(self.url, data)

    def reload(self):
        self.student.refresh_from_db()
        return self.student

    def test_form_shows_current_graduation_date(self):
        Student.objects.filter(pk=self.student.pk).update(graduation_on=date(self.year + 2, 9, 30))
        res = self.client.get(self.detail)
        self.assertContains(res, f'name="graduation_date" value="{self.year + 2}-09-30"')
        self.assertContains(res, f"{self.year + 2}/09/30")

    def test_change_graduation_date_records_log(self):
        new = date(self.year + 2, 9, 30)
        res = self.post(graduation_date=new.isoformat())
        self.assertRedirects(res, self.detail)
        s = self.reload()
        self.assertEqual((s.graduation_on, s.graduation_date), (new, new))
        log = GraduationDateLog.objects.get()
        self.assertEqual((log.student, log.changed_by), (self.student, self.admin))
        self.assertEqual((log.graduation_before, log.graduation_after), (self.standard, new))

    def test_history_is_shown_on_detail(self):
        self.post(graduation_date=f"{self.year + 3}-03-31")
        self.post(graduation_date=f"{self.year + 2}-09-30")
        res = self.client.get(self.detail)
        self.assertContains(res, "卒業日の変更履歴")
        self.assertContains(res, "admin@morijyobi.ac.jp")
        content = res.content.decode()
        # 新しい順（2回目の変更 → 1回目の変更）
        self.assertLess(
            content.index(f"{self.year + 3}/03/31<i"), content.index(f"{self.standard:%Y/%m/%d}<i")
        )
        self.assertNotContains(res, "留年")

    def test_no_history(self):
        self.assertContains(self.client.get(self.detail), "卒業日の変更履歴はありません")

    def test_standard_date_is_stored_as_empty(self):
        # 標準の卒業日に戻すと、学科・入学年の変更に追従する状態に戻る
        Student.objects.filter(pk=self.student.pk).update(graduation_on=date(self.year + 2, 9, 30))
        self.post()
        self.assertIsNone(self.reload().graduation_on)
        self.assertEqual(GraduationDateLog.objects.count(), 1)

    def test_blank_means_standard(self):
        Student.objects.filter(pk=self.student.pk).update(graduation_on=date(self.year + 2, 9, 30))
        self.post(graduation_date="")
        s = self.reload()
        self.assertEqual((s.graduation_on, s.graduation_date), (None, self.standard))

    def test_graduation_extension_is_kept_in_standard(self):
        Student.objects.filter(pk=self.student.pk).update(graduation_extension=1)
        res = self.client.get(self.detail)
        self.assertContains(res, f'value="{self.year + 3}-03-31"')

    def test_no_change_has_no_log(self):
        res = self.client.post(self.url, {
            "student_no": "4250001", "name": "生徒一",
            "department": self.dept.pk, "enrollment_year": self.year,
            "graduation_date": self.standard.isoformat(),
        }, follow=True)
        self.assertContains(res, "変更はありません。")
        self.assertFalse(GraduationDateLog.objects.exists())

    def test_name_change_keeps_graduation_and_has_no_log(self):
        custom = date(self.year + 2, 9, 30)
        Student.objects.filter(pk=self.student.pk).update(graduation_on=custom)
        self.post(name="改名", graduation_date=custom.isoformat())
        s = self.reload()
        self.assertEqual((s.user.name, s.graduation_on), ("改名", custom))
        self.assertFalse(GraduationDateLog.objects.exists())

    def test_department_change_keeps_entered_graduation_date(self):
        # 学科を変えても、入力した卒業日がそのまま卒業日になる
        self.post(department=self.other.pk)
        s = self.reload()
        self.assertEqual((s.department, s.graduation_date), (self.other, self.standard))
        self.assertFalse(GraduationDateLog.objects.exists())

    def test_invalid_dates_are_rejected(self):
        too_late = date(self.year + StudentForm.GRADUATION_YEARS_MAX + 1, 1, 1)
        for value, text in [
            (f"{self.year}-04-01", "卒業日は"),
            (too_late.isoformat(), "卒業日は"),
            ("2030-02-30", "正しい日付"),
        ]:
            with self.subTest(value=value):
                res = self.post(graduation_date=value)
                self.assertIn("graduation_date", res.context["form"].errors)
                self.assertContains(res, text)
                self.assertContains(res, 'getElementById("editModal")')
        self.assertIsNone(self.reload().graduation_on)
        self.assertFalse(GraduationDateLog.objects.exists())

    def test_past_graduation_is_rejected_for_active_user(self):
        Student.objects.filter(pk=self.student.pk).update(enrollment_year=self.year - 3)
        yesterday = timezone.localdate() - timedelta(days=1)
        res = self.post(enrollment_year=self.year - 3, graduation_date=yesterday.isoformat())
        self.assertContains(res, "が過ぎてしまいます。")
        self.assertIn("graduation_date", res.context["form"].errors)
        self.assertIsNone(self.reload().graduation_on)

    def test_today_is_allowed(self):
        Student.objects.filter(pk=self.student.pk).update(enrollment_year=self.year - 3)
        today = timezone.localdate()
        self.assertRedirects(self.post(enrollment_year=self.year - 3, graduation_date=today.isoformat()), self.detail)
        self.assertEqual(self.reload().graduation_date, today)

    def test_past_graduation_allowed_for_inactive_user(self):
        User.objects.filter(pk=self.student.user_id).update(is_active=False)
        past = date(self.year - 1, 3, 31)
        res = self.post(enrollment_year=self.year - 3, graduation_date=past.isoformat())
        self.assertRedirects(res, self.detail)
        self.assertEqual(self.reload().graduation_date, past)

    def test_custom_date_is_used_for_deactivation(self):
        from accounts.graduation import deactivate_graduates
        custom = date(self.year + 2, 9, 30)
        Student.objects.filter(pk=self.student.pk).update(graduation_on=custom)
        self.assertEqual(deactivate_graduates(today=custom, dry_run=True), [])
        self.assertEqual(deactivate_graduates(today=date(self.year + 2, 10, 1), dry_run=True), [self.student])

    def test_old_extend_urls_are_gone(self):
        res = self.client.post(f"/manager/users/{self.student.user_id}/extend/")
        self.assertEqual(res.status_code, 404)

    def test_non_admin_is_forbidden(self):
        self.client.force_login(self.student.user)
        self.assertEqual(self.post(graduation_date=f"{self.year + 3}-03-31").status_code, 403)
        self.assertIsNone(self.reload().graduation_on)


class ReportDetailBookLinkTests(TestCase):
    """通報詳細の「詳細へ」は、レビューが実際に載っているかを確かめるためスマホ版の図書詳細へ飛ぶ。"""

    def setUp(self):
        from library.models import Book, Report, ReportClass, Review
        self.admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(self.admin)
        dept = Department.objects.create(name="学科A", course_years=2)
        year = timezone.localdate().year
        writer = make_student(
            user=User.objects.create_user(email="4250001@morijyobi.ac.jp", password="x"),
            student_no="4250001", name="書いた人", department=dept, enrollment_year=year,
        )
        reporter = make_student(
            user=User.objects.create_user(email="4250002@morijyobi.ac.jp", password="x"),
            student_no="4250002", name="通報した人", department=dept, enrollment_year=year,
        )
        self.book = Book.objects.create(title="テスト本", isbn="9784000000001")
        review = Review.objects.create(student=writer, book=self.book, point=3, comment="通報されたレビュー本文")
        self.report = Report.objects.create(
            student=reporter, review=review, report_class=ReportClass.objects.create(name="不適切"),
        )

    def test_link_goes_to_phone_book_detail(self):
        res = self.client.get(reverse("manager:report_detail", args=[self.report.pk]))
        phone_url = reverse("phone:book_detail", args=[self.book.isbn])
        self.assertContains(res, f'href="{phone_url}"')
        self.assertNotContains(res, f'href="{reverse("manager:book_detail", args=[self.book.isbn])}"')

    def test_admin_can_see_review_on_phone_book_detail(self):
        res = self.client.get(reverse("phone:book_detail", args=[self.book.isbn]))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "通報されたレビュー本文")


class AdminSignupLenderTests(TestCase):
    """アカウント作成画面：貸借用PCのアカウントがあれば作成フォームの代わりに情報を出し、ログアウトさせられる。"""

    def setUp(self):
        self.admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(self.admin)
        self.url = reverse("manager:admin_signup")

    def lender_post(self, number=1):
        return self.client.post(self.url, {
            "account_type": "lender", "lender-number": number,
            "lender-password1": "Lender-pass-2026", "lender-password2": "Lender-pass-2026",
        })

    def test_form_is_shown_when_no_lender(self):
        res = self.client.get(self.url)
        self.assertContains(res, 'name="lender-number"')
        self.assertContains(res, "貸借用PCを作成")

    def test_create_lender_then_info_is_shown(self):
        res = self.lender_post()
        self.assertRedirects(res, self.url + "?type=lender")
        res = self.client.get(self.url + "?type=lender")
        self.assertNotContains(res, 'name="lender-number"')
        self.assertContains(res, "lender1@lender.invalid")
        self.assertContains(res, "ログアウト中")
        # 管理者の作成フォームはそのまま
        self.assertContains(res, 'name="admin-email"')

    def test_second_lender_cannot_be_created(self):
        User.objects.create_lender(1, "Lender-pass-2026")
        res = self.lender_post(number=2)
        self.assertRedirects(res, self.url + "?type=lender")
        self.assertEqual(User.objects.filter(role=User.Role.LENDER).count(), 1)

    def test_force_logout(self):
        lender = User.objects.create_lender(1, "Lender-pass-2026")
        pc = self.client_class()
        pc.force_login(lender)
        self.assertEqual(pc.get(reverse("lender:standby")).status_code, 200)
        self.assertContains(self.client.get(self.url), "ログイン中")

        res = self.client.post(reverse("manager:lender_force_logout", args=[lender.pk]), follow=True)
        self.assertContains(res, "ログアウトさせました。")
        self.assertContains(res, "ログアウト中")
        # 貸借PC側はログイン画面へ戻される
        res = pc.get(reverse("lender:standby"))
        self.assertEqual(res.status_code, 302)
        self.assertIn(reverse("phone:login"), res["Location"])
        # 管理者自身はログインしたまま
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_force_logout_when_not_logged_in(self):
        lender = User.objects.create_lender(1, "Lender-pass-2026")
        res = self.client.post(reverse("manager:lender_force_logout", args=[lender.pk]), follow=True)
        self.assertContains(res, "ログインしていません。")

    def test_force_logout_only_for_lender(self):
        res = self.client.post(reverse("manager:lender_force_logout", args=[self.admin.pk]))
        self.assertEqual(res.status_code, 404)

    def test_force_logout_requires_admin_and_post(self):
        lender = User.objects.create_lender(1, "Lender-pass-2026")
        url = reverse("manager:lender_force_logout", args=[lender.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.force_login(lender)
        self.assertEqual(self.client.post(url).status_code, 403)


class AdminSignupNameSlackTests(TestCase):
    """管理者の作成：氏名を入れ、Slack ID はメールアドレスから取る。"""

    def setUp(self):
        self.admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(self.admin)
        self.url = reverse("manager:admin_signup")

    def post(self, **kwargs):
        return self.client.post(self.url, {
            "account_type": "admin", "admin-name": "新しい先生", "admin-email": "new@morijyobi.ac.jp",
            "admin-password1": "Admin-pass-2026", "admin-password2": "Admin-pass-2026", **kwargs,
        })

    @override_settings(SLACK_BOT_TOKEN="xoxb-test")
    @mock.patch("accounts.forms.slack.get_slack_id_by_email", return_value="UADMIN")
    def test_name_and_slack_id_saved(self, lookup):
        self.assertRedirects(self.post(), self.url)
        user = User.objects.get(email="new@morijyobi.ac.jp")
        self.assertEqual((user.name, user.slack_id, user.role), ("新しい先生", "UADMIN", User.Role.ADMIN))
        lookup.assert_called_once_with("new@morijyobi.ac.jp")

    @override_settings(SLACK_BOT_TOKEN="xoxb-test")
    @mock.patch("accounts.forms.slack.get_slack_id_by_email")
    def test_slack_user_not_found(self, lookup):
        from library import slack
        lookup.side_effect = slack.SlackUserNotFound
        res = self.post()
        self.assertContains(res, "Slackアカウントが見つかりません", status_code=400)
        self.assertFalse(User.objects.filter(email="new@morijyobi.ac.jp").exists())

    @override_settings(SLACK_BOT_TOKEN="xoxb-test")
    @mock.patch("accounts.forms.slack.get_slack_id_by_email", return_value="UADMIN")
    def test_slack_id_already_used(self, lookup):
        User.objects.filter(pk=self.admin.pk).update(slack_id="UADMIN")
        self.assertContains(self.post(), "すでに登録されています", status_code=400)

    @override_settings(SLACK_BOT_TOKEN="")
    @mock.patch("accounts.forms.slack.get_slack_id_by_email")
    def test_skipped_without_token(self, lookup):
        self.assertRedirects(self.post(), self.url)
        lookup.assert_not_called()
        self.assertIsNone(User.objects.get(email="new@morijyobi.ac.jp").slack_id)

    def test_name_required(self):
        self.post(**{"admin-name": ""})
        self.assertFalse(User.objects.filter(email="new@morijyobi.ac.jp").exists())

    def test_admin_list_search_by_name(self):
        User.objects.filter(pk=self.admin.pk).update(name="山田先生")
        res = self.client.get(reverse("manager:admin_list"), {"q": "山田"})
        self.assertContains(res, "山田先生")
        self.assertContains(res, "admin@morijyobi.ac.jp")


class BookShelfTests(TestCase):
    def setUp(self):
        admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(admin)
        self.book = Book.objects.create(title="本", author="著者", isbn="9784000000001")
        self.url = reverse("manager:book_detail", args=[self.book.isbn])

    def test_save_shelf(self):
        self.client.post(self.url, {"action": "save", "title": "本", "author": "著者",
                                    "total_copies": 1, "shelf": " A-3 "})
        self.book.refresh_from_db()
        self.assertEqual(self.book.shelf, "A-3")
        self.assertContains(self.client.get(self.url), 'value="A-3"')


class AdminDetailDeactivateTests(TestCase):
    """管理者一覧から詳細へ行けて、詳細で無効化・無効化取消ができる。"""

    def setUp(self):
        self.me = User.objects.create_user("me@example.com", "pass", role=User.Role.ADMIN, name="自分")
        self.other = User.objects.create_user("other@example.com", "pass", role=User.Role.ADMIN, name="他の管理者")
        self.client.force_login(self.me)

    def _deactivate(self, user):
        return self.client.post(reverse("manager:admin_deactivate", args=[user.pk]))

    def test_list_links_to_detail(self):
        res = self.client.get(reverse("manager:admin_list"))
        self.assertContains(res, reverse("manager:admin_detail", args=[self.other.pk]))
        self.assertContains(res, reverse("manager:admin_detail", args=[self.me.pk]))

    def test_detail_shows_account(self):
        res = self.client.get(reverse("manager:admin_detail", args=[self.other.pk]))
        self.assertContains(res, "他の管理者")
        self.assertContains(res, "other@example.com")
        self.assertContains(res, reverse("manager:admin_deactivate", args=[self.other.pk]))

    def test_detail_is_only_for_admin_accounts(self):
        student = User.objects.create_user("s1@morijyobi.ac.jp", "pass", role=User.Role.STUDENT)
        lender = User.objects.create_user("pc@example.com", "pass", role=User.Role.LENDER)
        for user in (student, lender):
            self.assertEqual(self.client.get(reverse("manager:admin_detail", args=[user.pk])).status_code, 404)
            self.assertEqual(self._deactivate(user).status_code, 404)

    def test_deactivate_other_admin(self):
        res = self._deactivate(self.other)
        self.assertRedirects(res, reverse("manager:admin_detail", args=[self.other.pk]))
        self.other.refresh_from_db()
        self.assertFalse(self.other.is_active)
        # 無効な管理者の一覧に出る
        res = self.client.get(reverse("manager:admin_list") + "?mode=inactive")
        self.assertContains(res, "other@example.com")

    def test_deactivated_admin_is_logged_out(self):
        other_client = self.client_class()
        other_client.force_login(self.other)
        self._deactivate(self.other)
        res = other_client.get(reverse("manager:admin_list"))
        self.assertNotEqual(res.status_code, 200)

    def test_cannot_deactivate_self(self):
        res = self.client.get(reverse("manager:admin_detail", args=[self.me.pk]))
        self.assertNotContains(res, reverse("manager:admin_deactivate", args=[self.me.pk]))
        self._deactivate(self.me)
        self.me.refresh_from_db()
        self.assertTrue(self.me.is_active)

    def test_reactivate(self):
        self._deactivate(self.other)
        res = self.client.post(reverse("manager:admin_reactivate", args=[self.other.pk]))
        self.assertRedirects(res, reverse("manager:admin_detail", args=[self.other.pk]))
        self.other.refresh_from_db()
        self.assertTrue(self.other.is_active)

    def test_get_is_not_allowed(self):
        res = self.client.get(reverse("manager:admin_deactivate", args=[self.other.pk]))
        self.assertEqual(res.status_code, 405)
        self.other.refresh_from_db()
        self.assertTrue(self.other.is_active)


class BookAddShelfTests(TestCase):
    """本追加で本棚も登録できる。"""

    def setUp(self):
        admin = User.objects.create_user(email="admin@morijyobi.ac.jp", password="x", role=User.Role.ADMIN)
        self.client.force_login(admin)
        self.url = reverse("manager:book_add")

    def _post(self, rows):
        import json
        return self.client.post(self.url, {"books": json.dumps(rows)})

    def test_new_book_with_shelf(self):
        self._post([{"isbn": "9784000000000", "title": "本", "author": "著者", "shelf": " A-3 ", "qty": 1}])
        self.assertEqual(Book.objects.get(isbn="9784000000000").shelf, "A-3")

    def test_existing_book_shelf_filled_only_if_empty(self):
        Book.objects.create(title="本1", author="著者", isbn="9784000000000")
        Book.objects.create(title="本2", author="著者", isbn="9784000000017", shelf="B-1")
        self._post([{"isbn": "9784000000000", "title": "本1", "author": "著者", "shelf": "A-3", "qty": 1},
                    {"isbn": "9784000000017", "title": "本2", "author": "著者", "shelf": "A-3", "qty": 1}])
        self.assertEqual(Book.objects.get(isbn="9784000000000").shelf, "A-3")
        self.assertEqual(Book.objects.get(isbn="9784000000017").shelf, "B-1")

    def test_existing_shelves_are_suggested(self):
        Book.objects.create(title="本", author="著者", isbn="9784000000000", shelf="C-2")
        self.assertContains(self.client.get(self.url), '<option value="C-2">')
