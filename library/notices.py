"""生徒への Slack 通知。毎日1回 `python manage.py send_notices` で実行する想定。

通知の種類:
    1. 返却期限前   : 返却期限の DUE_SOON_DAYS 日前になったら1回だけ
    2. 返却期限超過 : 期限の翌日から、返却されるまで OVERDUE_INTERVAL_DAYS 日ごと
    3. 卒業前の返却 : 今年度卒業する生徒で貸出中の本がある人に、NoticeDate の期間中（初期値 2/1〜3/31）毎日

送信に失敗した通知は is_success=False で記録し、次回の実行で再送する。
"""
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from django.utils import timezone

from library import slack
from library.models import Notice, NoticeClass, Rental

logger = logging.getLogger(__name__)

DUE_SOON_DAYS = 7          # 期限の何日前に「期限前」通知を送るか
OVERDUE_INTERVAL_DAYS = 7  # 期限超過後、何日ごとに通知するか

# 通知の種別は NoticeClass.code で探す（name は管理画面で自由に変えてよい）。
# 種別の行と初期の通知文・卒業前の通知期間は、migrate 後に library/seeds.py で作られる。
DUE_SOON = NoticeClass.Code.DUE_SOON
OVERDUE = NoticeClass.Code.OVERDUE
GRADUATION = NoticeClass.Code.GRADUATION


@dataclass
class Result:
    sent: int = 0
    failed: int = 0
    skipped_no_slack: list = field(default_factory=list)  # Slack ID 未登録で送れなかった生徒
    deliveries: list = field(default_factory=list)  # (生徒, 通知種別, 本の一覧, 成功したか) を1通ずつ


def get_notice_class(code):
    """コードから通知種別を返す。なければマイグレーション未実行なのでエラーにする。"""
    try:
        return NoticeClass.objects.get(code=code)
    except NoticeClass.DoesNotExist:
        raise NoticeClass.DoesNotExist(
            f"通知種別 code={code!r} がありません。python manage.py migrate を実行してください。"
        ) from None


def is_notice_day(notice_class, today):
    """NoticeDate の設定から、today が通知を送る日かどうかを判定する。"""
    for nd in notice_class.dates.all():
        try:
            start = date(today.year, nd.notice_month, nd.notice_day)
            end = date(today.year, nd.end_month, nd.end_day) if nd.end_month else start
        except ValueError:  # 2/30 のような存在しない日付
            continue
        if not (start <= today <= end):
            continue
        if nd.interval_days is None:
            if today == start:
                return True
        elif (today - start).days % nd.interval_days == 0:
            return True
    return False


def _lending_rentals():
    return (
        Rental.objects.filter(return_date__isnull=True, is_lost=False, student__user__is_active=True)
        .select_related("student__user", "student__department", "book")
    )


def _sent_today(notice_class, rental, today):
    return Notice.objects.filter(
        notice_class=notice_class, rental=rental, is_success=True, sent_at__date=today
    ).exists()


def _render(notice_class, **values):
    try:
        return notice_class.text.format(**values)
    except (KeyError, IndexError, ValueError):
        # 管理者が通知文に未知の {xxx} を書いた場合でも送信は止めない
        logger.warning("通知文の置き換えに失敗しました: %s", notice_class.name)
        return notice_class.text


def _send(student, notice_class, rentals, text, result, dry_run, sent_at):
    """1人に1通送り、対象の貸出ごとに Notice を記録する。"""
    if not student.slack_id:
        result.skipped_no_slack.append(student)
        return
    if dry_run:
        result.sent += 1
        result.deliveries.append((student, notice_class, rentals, True))
        return
    try:
        slack.send_dm(student.slack_id, text)
        success = True
        result.sent += 1
    except slack.SlackError:
        success = False
        result.failed += 1
    result.deliveries.append((student, notice_class, rentals, success))
    Notice.objects.bulk_create([
        Notice(student=student, notice_class=notice_class, rental=r, is_success=success, sent_at=sent_at)
        for r in rentals
    ])


def find_due_soon(today):
    """期限の DUE_SOON_DAYS 日前〜期限当日の貸出で、まだ期限前通知を送れていないもの。"""
    notice_class = get_notice_class(DUE_SOON)
    rentals = _lending_rentals().filter(due_date__gte=today, due_date__lte=today + timedelta(days=DUE_SOON_DAYS))
    already = set(
        Notice.objects.filter(notice_class=notice_class, is_success=True, rental__in=rentals)
        .values_list("rental_id", flat=True)
    )
    return notice_class, [r for r in rentals if r.id not in already]


def find_overdue(today):
    """期限を過ぎた貸出で、最後の超過通知から OVERDUE_INTERVAL_DAYS 日以上たったもの（初回は期限の翌日）。"""
    notice_class = get_notice_class(OVERDUE)
    targets = []
    for rental in _lending_rentals().filter(due_date__lt=today):
        last = (
            Notice.objects.filter(notice_class=notice_class, rental=rental, is_success=True)
            .order_by("-sent_at").first()
        )
        if last is None or (today - timezone.localdate(last.sent_at)).days >= OVERDUE_INTERVAL_DAYS:
            targets.append(rental)
    return notice_class, targets


def find_graduating(today):
    """今年度卒業する生徒ごとの貸出中の本。通知日でなければ空。"""
    notice_class = get_notice_class(GRADUATION)
    by_student = defaultdict(list)
    if not is_notice_day(notice_class, today):
        return notice_class, by_student
    for rental in _lending_rentals():
        student = rental.student
        if student.graduation_date.year == today.year and not _sent_today(notice_class, rental, today):
            by_student[student].append(rental)
    return notice_class, by_student


def send_notices(today=None, dry_run=False):
    today = today or timezone.localdate()
    # --date で別の日として実行したときも、その日に送った記録として残す
    sent_at = timezone.make_aware(datetime.combine(today, timezone.localtime().time()))
    result = Result()

    notice_class, rentals = find_due_soon(today)
    for r in rentals:
        text = _render(notice_class, name=r.student.student_name, title=r.book.title,
                       due_date=f"{r.due_date:%Y/%m/%d}", days=(r.due_date - today).days)
        _send(r.student, notice_class, [r], text, result, dry_run, sent_at)

    notice_class, rentals = find_overdue(today)
    for r in rentals:
        text = _render(notice_class, name=r.student.student_name, title=r.book.title,
                       due_date=f"{r.due_date:%Y/%m/%d}", days=(today - r.due_date).days)
        _send(r.student, notice_class, [r], text, result, dry_run, sent_at)

    notice_class, by_student = find_graduating(today)
    for student, rentals in by_student.items():
        titles = "\n".join(f"・『{r.book.title}』（期限 {r.due_date:%Y/%m/%d}）" for r in rentals)
        text = _render(notice_class, name=student.student_name, title=titles,
                       due_date=f"{student.graduation_date:%Y/%m/%d}", days=(student.graduation_date - today).days)
        _send(student, notice_class, rentals, text, result, dry_run, sent_at)

    return result
