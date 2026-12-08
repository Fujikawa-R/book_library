"""生徒への Slack 通知。毎日1回 `python manage.py send_notices` で実行する想定。

通知の種類:
    1. 返却期限前   : 返却期限の DUE_SOON_DAYS 日前になったら1回だけ
    2. 返却期限超過 : 期限の翌日から、返却されるまで OVERDUE_INTERVAL_DAYS 日ごと
    3. 定期通知     : NoticeClass.target（送り先）が入っている種別を、NoticeDate の日に送る。
                      管理画面で種別と通知日を追加すれば、コードを変えずに増やせる。
                      「卒業前の返却」（送り先=今年度卒業する生徒、2/1〜3/31 毎日）もこの仕組みで送る。
    4. 評価のお願い : 貸借PCで返却した直後に、send_review_requests() で1冊ごとに送る（毎日の実行では送らない）
    5. アカウント登録: 生徒がアカウントを作った直後に、send_welcome() で送る（毎日の実行では送らない）

送信に失敗した通知は is_success=False で記録し、次回の実行で再送する（評価のお願いは再送しない）。
"""
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from django.urls import reverse
from django.utils import timezone

from library import slack
from library.models import Notice, NoticeClass, Rental, Review

logger = logging.getLogger(__name__)

DUE_SOON_DAYS = 7          # 期限の何日前に「期限前」通知を送るか
OVERDUE_INTERVAL_DAYS = 7  # 期限超過後、何日ごとに通知するか

# 通知の種別は NoticeClass.code で探す（name は管理画面で自由に変えてよい）。
# 種別の行と初期の通知文・卒業前の通知期間は、migrate 後に library/seeds.py で作られる。
DUE_SOON = NoticeClass.Code.DUE_SOON
OVERDUE = NoticeClass.Code.OVERDUE
GRADUATION = NoticeClass.Code.GRADUATION
REVIEW_REQUEST = NoticeClass.Code.REVIEW_REQUEST
WELCOME = NoticeClass.Code.WELCOME


# 通知文で使える置き換え文字（_render に渡す値）。通知管理の編集画面のボタンにも使う。
# 送る処理で値を足したら、ここも合わせて直す
_BASIC_PLACEHOLDERS = [
    ("name", "生徒の名前"),
    ("title", "本のタイトル"),
    ("due_date", "期限日"),
    ("days", "期限までの日数"),
]
PLACEHOLDERS = {
    REVIEW_REQUEST: [("name", "生徒の名前"), ("title", "本のタイトル"), ("url", "本の詳細ページのURL")],
    WELCOME: [("name", "生徒の名前"), ("url", "マイページのURL")],
}


def placeholders_for(notice_class):
    """その通知種別の通知文で使える置き換え文字を [(名前, 説明), ...] で返す。

    返却期限前・期限超過・個別通知・定期通知（管理者が追加した種別を含む）は _BASIC_PLACEHOLDERS。
    """
    return PLACEHOLDERS.get(notice_class.code, _BASIC_PLACEHOLDERS)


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


def _period(nd, today):
    """today を含みうる NoticeDate の期間 (開始日, 終了日) を返す。日付が作れなければ None。

    12/1〜1/31 のように年をまたぐ期間は、today が開始日より前なら前年の開始日から数える。
    """
    def make(year, month, day):
        try:
            return date(year, month, day)
        except ValueError:  # 2/29（うるう年以外）や 2/30 など
            return None

    if nd.end_month is None:
        start = make(today.year, nd.notice_month, nd.notice_day)
        return (start, start) if start else None

    crosses_year = (nd.end_month, nd.end_day) < (nd.notice_month, nd.notice_day)
    start_year = today.year
    if crosses_year and (today.month, today.day) < (nd.notice_month, nd.notice_day):
        start_year -= 1
    end_year = start_year + 1 if crosses_year else start_year
    start = make(start_year, nd.notice_month, nd.notice_day)
    end = make(end_year, nd.end_month, nd.end_day)
    if end is None and (nd.end_month, nd.end_day) == (2, 29):  # うるう年以外は 2/28 まで
        end = date(end_year, 2, 28)
    return (start, end) if start and end else None


def is_notice_day(notice_class, today):
    """NoticeDate の設定から、today が通知を送る日かどうかを判定する。"""
    for nd in notice_class.dates.all():
        period = _period(nd, today)
        if period is None:
            continue
        start, end = period
        if not (start <= today <= end):
            continue
        if not nd.interval_days or (today - start).days % nd.interval_days == 0:
            return True
    return False


def _lending_rentals():
    return (
        Rental.objects.filter(returned_at__isnull=True, is_lost=False, student__user__is_active=True)
        .select_related("student__user", "student__department", "book")
    )


def _render(notice_class, **values):
    try:
        return notice_class.text.format(**values)
    except (KeyError, IndexError, ValueError):
        # 管理者が通知文に未知の {xxx} を書いた場合でも送信は止めない
        logger.warning("通知文の置き換えに失敗しました: %s", notice_class.name)
        return notice_class.text


def _send(student, notice_class, rentals, text, result, dry_run, sent_at):
    """1人に1通送り、対象の貸出ごとに Notice を記録する。"""
    if not student.user.slack_id:
        result.skipped_no_slack.append(student)
        return
    if dry_run:
        result.sent += 1
        result.deliveries.append((student, notice_class, rentals, True))
        return
    try:
        slack.send_dm(student.user.slack_id, text)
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


def _is_target(student, target, today):
    if target == NoticeClass.Target.LENDING:
        return True
    if target == NoticeClass.Target.GRADUATING:
        return student.graduation_date.year == today.year
    return False


def find_scheduled(today):
    """今日が通知日の定期通知ごとに、送り先の生徒と貸出中の本の一覧を返す。

    戻り値: [(通知種別, {生徒: [貸出, ...]}), ...]
    """
    results = []
    # 管理者向けの種別は、DB を直接書き換えて送り先が入っていても生徒には送らない。
    # 通知内容・送信設定で OFF にした種別も送らない（OFF の間の分を ON に戻したときにまとめて送ることもしない）
    notice_classes = (
        NoticeClass.objects.for_students().filter(target__isnull=False, is_enabled=True)
        .prefetch_related("dates").order_by("id")
    )
    for notice_class in notice_classes:
        if not is_notice_day(notice_class, today):
            continue
        # 同じ日に2回は送らない
        already = set(
            Notice.objects.filter(notice_class=notice_class, is_success=True, sent_at__date=today)
            .values_list("rental_id", flat=True)
        )
        by_student = defaultdict(list)
        for rental in _lending_rentals():
            if rental.id not in already and _is_target(rental.student, notice_class.target, today):
                by_student[rental.student].append(rental)
        if by_student:
            results.append((notice_class, by_student))
    return results


def send_notices(today=None, dry_run=False):
    today = today or timezone.localdate()
    # --date で別の日として実行したときも、その日に送った記録として残す
    sent_at = timezone.make_aware(datetime.combine(today, timezone.localtime().time()))
    result = Result()

    notice_class, rentals = find_due_soon(today)
    for r in rentals:
        text = _render(notice_class, name=r.student.user.name, title=r.book.title,
                       due_date=f"{r.due_date:%Y/%m/%d}", days=(r.due_date - today).days)
        _send(r.student, notice_class, [r], text, result, dry_run, sent_at)

    notice_class, rentals = find_overdue(today)
    for r in rentals:
        text = _render(notice_class, name=r.student.user.name, title=r.book.title,
                       due_date=f"{r.due_date:%Y/%m/%d}", days=(today - r.due_date).days)
        _send(r.student, notice_class, [r], text, result, dry_run, sent_at)

    # 定期通知の {title} は借りている本の一覧。{due_date} {days} は、卒業生向けなら卒業日とその日までの日数、
    # それ以外は一番近い返却期限とその日までの日数（過ぎていればマイナス）
    for notice_class, by_student in find_scheduled(today):
        for student, rentals in by_student.items():
            titles = "\n".join(f"・『{r.book.title}』（期限 {r.due_date:%Y/%m/%d}）" for r in rentals)
            if notice_class.target == NoticeClass.Target.GRADUATING:
                deadline = student.graduation_date
            else:
                deadline = min(r.due_date for r in rentals)
            text = _render(notice_class, name=student.user.name, title=titles,
                           due_date=f"{deadline:%Y/%m/%d}", days=(deadline - today).days)
            _send(student, notice_class, rentals, text, result, dry_run, sent_at)

    return result


def send_review_requests(rental_ids, base_url):
    """返却した本ごとに「評価のお願い」を Slack の DM で送り、Notice に記録する。送った通数を返す。

    base_url は生徒のスマホから開けるサイトの先頭（例: https://yomyom.example.com）。
    次の場合は送らない:
        - Slack の Bot Token が未設定
        - 生徒の Slack ID が未登録
        - その本の評価をもう書いている（消した評価は書いていない扱い）
        - 同じ貸出にもう送っている
    """
    if not slack.is_configured():
        return 0
    notice_class = NoticeClass.objects.filter(code=REVIEW_REQUEST).first()
    if notice_class is None:
        logger.warning("通知種別 code=%r がありません。migrate を実行してください。", REVIEW_REQUEST)
        return 0

    rentals = (
        Rental.objects.filter(pk__in=rental_ids, returned_at__isnull=False)
        .exclude(notices__notice_class=notice_class)
        .select_related("student", "book")
    )
    sent = 0
    for rental in rentals:
        student = rental.student
        if not student.user.slack_id:
            continue
        if Review.objects.filter(student=student, book=rental.book, is_active=True).exists():
            continue
        url = base_url.rstrip("/") + reverse("phone:book_detail", kwargs={"isbn": rental.book.isbn})
        text = _render(notice_class, name=student.user.name, title=rental.book.title, url=url)
        try:
            slack.send_dm(student.user.slack_id, text)
            success = True
            sent += 1
        except slack.SlackError:
            success = False
        Notice.objects.create(student=student, notice_class=notice_class, rental=rental, is_success=success)
    return sent


def send_welcome(student, base_url):
    """アカウントを作った生徒に「アカウント登録」の通知を Slack の DM で送る。送れたら True。

    base_url は生徒のスマホから開けるサイトの先頭（例: https://yomyom.example.com）。
    Bot Token 未設定・Slack ID 未登録・送信失敗のときは送らずに False を返す（登録は止めない）。
    Notice は貸出に結びつく送信履歴なので、この通知は記録しない。
    """
    if not slack.is_configured() or not student.user.slack_id:
        return False
    notice_class = NoticeClass.objects.filter(code=WELCOME).first()
    if notice_class is None:
        logger.warning("通知種別 code=%r がありません。migrate を実行してください。", WELCOME)
        return False

    url = base_url.rstrip("/") + reverse("phone:mypage")
    text = _render(notice_class, name=student.user.name, url=url)
    try:
        slack.send_dm(student.user.slack_id, text)
    except slack.SlackError:
        logger.exception("アカウント登録の通知の送信に失敗しました: %s", student.user.slack_id)
        return False
    return True
