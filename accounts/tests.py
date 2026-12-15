from datetime import date
from io import StringIO
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import TestCase
from django.urls import reverse

from accounts.graduation import deactivate_graduates
from accounts.models import Department, Student, User
from accounts.testing import at, make_student
from library.models import Book, Rental


class DeactivateGraduatesTests(TestCase):
    def setUp(self):
        self.dept = Department.objects.create(name="テスト学科", course_years=2)
        self.student = self._student("4250001", 2025)  # 卒業日 2027/3/31

    def _student(self, no, year, **kwargs):
        user = User.objects.create_user(email=f"{no}@morijyobi.ac.jp", password="x")
        return make_student(
            user=user, student_no=no, name="生徒" + no,
            department=self.dept, enrollment_year=year, **kwargs,
        )

    def is_active(self, student):
        return User.objects.get(pk=student.user_id).is_active

    def test_not_on_graduation_date(self):
        self.assertEqual(deactivate_graduates(date(2027, 3, 31)), [])
        self.assertTrue(self.is_active(self.student))

    def test_day_after_graduation(self):
        younger = self._student("4260001", 2026)
        self.assertEqual(deactivate_graduates(date(2027, 4, 1)), [self.student])
        self.assertFalse(self.is_active(self.student))
        self.assertTrue(self.is_active(younger))
        self.assertEqual(deactivate_graduates(date(2027, 4, 2)), [])  # 2回目は対象なし

    def test_late_run(self):
        self.assertEqual(len(deactivate_graduates(date(2027, 5, 10))), 1)

    def test_extension(self):
        repeater = self._student("4250002", 2025, graduation_extension=1)
        deactivate_graduates(date(2027, 4, 1))
        self.assertTrue(self.is_active(repeater))
        deactivate_graduates(date(2028, 4, 1))
        self.assertFalse(self.is_active(repeater))

    def test_other_roles_are_untouched(self):
        self.student.user.role = User.Role.ADMIN
        self.student.user.save()
        self.assertEqual(deactivate_graduates(date(2027, 4, 1)), [])

    def test_unreturned_count(self):
        for i, extra in enumerate([{}, {"returned_at": at(date(2027, 3, 1))}, {"is_lost": True}]):
            book = Book.objects.create(title=f"本{i}", isbn=f"978000000000{i}")
            Rental.objects.create(student=self.student, book=book, checkout_at=at(date(2027, 2, 1)), **extra)
        self.assertEqual(deactivate_graduates(date(2027, 4, 1))[0].unreturned, 1)
        self.assertFalse(self.is_active(self.student))

    def test_logged_in_student_is_logged_out(self):
        self.client.force_login(self.student.user)
        url = reverse("phone:mypage")
        self.assertEqual(self.client.get(url).status_code, 200)
        deactivate_graduates(date(2027, 4, 1))
        self.assertIn(reverse("phone:login"), self.client.get(url).url)
        self.assertFalse(self.client.login(username=self.student.user.email, password="x"))

    def test_command(self):
        out = StringIO()
        with mock.patch("django.utils.timezone.localdate", return_value=date(2027, 4, 1)):
            call_command("deactivate_graduates", dry_run=True, stdout=out)
            self.assertIn("無効化予定: 1 件", out.getvalue())
            self.assertTrue(self.is_active(self.student))
            call_command("deactivate_graduates", stdout=out)
        self.assertFalse(self.is_active(self.student))

    def test_command_date(self):
        with mock.patch("django.utils.timezone.localdate", return_value=date(2026, 11, 24)):
            with self.assertRaises(CommandError):
                call_command("deactivate_graduates", date="2027-04-01")
            with self.assertRaises(CommandError):
                call_command("deactivate_graduates", date="abc")
            out = StringIO()
            call_command("deactivate_graduates", date="2027-04-01", dry_run=True, stdout=out)
        self.assertIn("無効化予定: 1 件", out.getvalue())
        self.assertTrue(self.is_active(self.student))
