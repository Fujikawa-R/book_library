from django.test import TestCase
from django.urls import reverse

from accounts.models import User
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
