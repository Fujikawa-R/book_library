from django.core.management.base import BaseCommand
from django.utils import timezone

from library.models import AdminNotice, NoticeClass, Rental

GRADUATION_NOTICE_START = (2, 1)  # 卒業の年の何月何日から通知するか（月, 日）


def add_months(d, months):
    """d の months か月後（月末を超える場合は月末に丸める）"""
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return d.replace(year=year, month=month, day=day)
        except ValueError:
            continue
    return d


class Command(BaseCommand):
    help = "4か月貸出中・卒業間近の管理者通知を作る（毎日1回の実行を想定。二重には作らない）"

    def handle(self, *args, **options):
        today = timezone.localdate()
        four = NoticeClass.objects.filter(code=NoticeClass.Code.LONG_LOAN).first()
        grad = NoticeClass.objects.filter(code=NoticeClass.Code.GRADUATING_SOON).first()
        if not four or not grad:
            self.stderr.write("通知種別がありません。先に python manage.py migrate を実行してください")
            return

        made_four = made_grad = 0
        rentals = (
            Rental.objects.filter(return_date__isnull=True, is_lost=False)
            .select_related("student", "student__department")
        )
        for r in rentals:
            if add_months(r.checkout_date, 4) <= today:
                _, created = AdminNotice.objects.get_or_create(
                    notice_class=four, rental=r, defaults={"student": r.student}
                )
                made_four += created

            grad_date = r.student.graduation_date
            start = grad_date.replace(
                month=GRADUATION_NOTICE_START[0], day=GRADUATION_NOTICE_START[1]
            )
            if start <= today <= grad_date:
                _, created = AdminNotice.objects.get_or_create(
                    notice_class=grad, rental=r, defaults={"student": r.student}
                )
                made_grad += created

        self.stdout.write(f"4か月貸出中: {made_four}件、卒業間近: {made_grad}件を作成しました")