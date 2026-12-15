import datetime

import django.utils.timezone
from django.db import migrations, models
from django.db.models import F, Q
from django.utils import timezone


def _school_year(day):
    return day.year if day.month >= 4 else day.year - 1


def fill_review_grade(apps, schema_editor):
    """既存の生徒の口コミに、投稿日時の年度から計算した学年を入れる。"""
    Review = apps.get_model("library", "Review")
    for review in Review.objects.filter(student__isnull=False).select_related("student"):
        posted_on = timezone.localdate(review.created_at)
        review.grade = _school_year(posted_on) - review.student.enrollment_year + 1
        review.save(update_fields=["grade"])


def _midnight(day):
    """日付だけの記録は、その日の 0:00（日本時間）として扱う。"""
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time.min))


def dates_to_datetimes(apps, schema_editor):
    Rental = apps.get_model("library", "Rental")
    for rental in Rental.objects.all():
        rental.checkout_at = _midnight(rental.checkout_date)
        rental.returned_at = _midnight(rental.return_date) if rental.return_date else None
        rental.save(update_fields=["checkout_at", "returned_at"])


def datetimes_to_dates(apps, schema_editor):
    Rental = apps.get_model("library", "Rental")
    for rental in Rental.objects.all():
        rental.checkout_date = timezone.localdate(rental.checkout_at)
        rental.return_date = timezone.localdate(rental.returned_at) if rental.returned_at else None
        rental.save(update_fields=["checkout_date", "return_date"])


class Migration(migrations.Migration):
    """図書に本棚、口コミに投稿時の学年を追加し、貸出日・返却日を日時（checkout_at / returned_at）にする。"""

    dependencies = [
        ("accounts", "0003_move_name_slack_id_to_user"),
        ("library", "0018_admin_notice_shortcut_change"),
    ]

    operations = [
        # 図書の本棚
        migrations.AddField(
            model_name="book",
            name="shelf",
            field=models.CharField(blank=True, max_length=50, verbose_name="本棚"),
        ),
        # 口コミの投稿時の学年
        migrations.AddField(
            model_name="review",
            name="grade",
            field=models.PositiveSmallIntegerField(blank=True, null=True, verbose_name="投稿時の学年"),
        ),
        migrations.RunPython(fill_review_grade, migrations.RunPython.noop),
        # 貸出日・返却日を日時に（新しい列を作って値を移し、古い列を消す）
        migrations.RemoveConstraint(model_name="rental", name="rental_return_after_checkout"),
        migrations.RemoveIndex(model_name="rental", name="rental_student_return_idx"),
        migrations.RemoveIndex(model_name="rental", name="rental_book_return_idx"),
        migrations.AddField(
            model_name="rental",
            name="checkout_at",
            field=models.DateTimeField(null=True, verbose_name="貸出日時"),
        ),
        migrations.AddField(
            model_name="rental",
            name="returned_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="返却日時"),
        ),
        # 戻すときに古い列へ値を入れられるよう、古い列は一時的に空を許す
        migrations.AlterField(
            model_name="rental",
            name="checkout_date",
            field=models.DateField(null=True, verbose_name="貸出日"),
        ),
        migrations.RunPython(dates_to_datetimes, datetimes_to_dates),
        migrations.RemoveField(model_name="rental", name="checkout_date"),
        migrations.RemoveField(model_name="rental", name="return_date"),
        migrations.AlterField(
            model_name="rental",
            name="checkout_at",
            field=models.DateTimeField(default=django.utils.timezone.now, verbose_name="貸出日時"),
        ),
        migrations.AddIndex(
            model_name="rental",
            index=models.Index(fields=["student", "returned_at"], name="rental_student_return_idx"),
        ),
        migrations.AddIndex(
            model_name="rental",
            index=models.Index(fields=["book", "returned_at"], name="rental_book_return_idx"),
        ),
        migrations.AddConstraint(
            model_name="rental",
            constraint=models.CheckConstraint(
                condition=Q(returned_at__isnull=True) | Q(returned_at__gte=F("checkout_at")),
                name="rental_return_after_checkout",
            ),
        ),
    ]
