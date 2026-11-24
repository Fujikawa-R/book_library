"""卒業した生徒のアカウントの無効化。毎日1回 `python manage.py deactivate_graduates` で実行する想定。

卒業日（3/31）の翌日（4/1）以降に無効化する。実行できない日があっても、次の実行でまとめて処理される。
"""
from django.db.models import Count, Q
from django.utils import timezone

from .models import Student, User


def deactivate_graduates(today=None, dry_run=False):
    """卒業日を過ぎた有効な生徒を無効化し、対象の生徒のリストを返す。

    各生徒には未返却の冊数 unreturned が付く。未返却の本があっても無効化する
    （無効化後も貸借PCでの返却はできる）。
    """
    today = today or timezone.localdate()
    students = (
        Student.objects.filter(
            user__is_active=True, user__role=User.Role.STUDENT, user__is_superuser=False
        )
        .select_related("user", "department")
        .annotate(unreturned=Count(
            "rentals", filter=Q(rentals__return_date__isnull=True, rentals__is_lost=False)
        ))
        .order_by("student_no")
    )
    graduates = [s for s in students if s.graduation_date < today]
    if not dry_run:
        for student in graduates:
            student.user.is_active = False
            student.user.save(update_fields=["is_active"])
    return graduates
