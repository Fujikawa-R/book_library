from django.test import TestCase
from django.urls import reverse, reverse_lazy

from accounts.models import Department, User
from library.models import NoticeClass, NoticeDate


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

    def test_clear_target_with_dates_shows_one_error(self):
        rows = [{"id": self.date.pk, "notice_month": 4, "notice_day": 1}]
        res = self.client.post(self.url, self.post_data(rows, target=""))
        self.assertContains(res, "通知日をすべて削除するか", count=1)
        self.nc.refresh_from_db()
        self.assertEqual(self.nc.target, NoticeClass.Target.LENDING)

    def test_clear_target_and_delete_dates(self):
        rows = [{"id": self.date.pk, "notice_month": 4, "notice_day": 1, "DELETE": "on"}]
        res = self.client.post(self.url, self.post_data(rows, target=""))
        self.assertRedirects(res, self.url)
        self.nc.refresh_from_db()
        self.assertIsNone(self.nc.target)
        self.assertFalse(self.nc.dates.exists())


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
