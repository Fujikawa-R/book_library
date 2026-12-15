import calendar
from datetime import date

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from .shortcuts import DEFAULT_LENDER_LOGOUT_SHORTCUT, validate_shortcut


def add_months(base, months):
    """base の months か月後の日付を返す。月末は存在する日に丸める（例: 11/30 + 3か月 = 2/28）。"""
    month_index = base.month - 1 + months
    year = base.year + month_index // 12
    month = month_index % 12 + 1
    day = min(base.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


# ---------------------------------------------------------------------------
# システム設定
# ---------------------------------------------------------------------------

MAX_LOANS_UPPER = 10  # 「同時に借りられる冊数」に設定できる最大値


class SiteSetting(models.Model):
    """管理画面から変更できるシステム設定。1行だけ保存する（pk=1）。"""
    book_tag_review_threshold = models.PositiveSmallIntegerField(
        "本のタグにする口コミ件数",
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="同じタグがこの件数以上の有効な口コミに付いたら、本のタグとして自動で付けます。",
    )
    max_loans = models.PositiveSmallIntegerField(
        "同時に借りられる冊数",
        default=2,
        validators=[MinValueValidator(1), MaxValueValidator(MAX_LOANS_UPPER)],
        help_text="1人の生徒が同時に借りられる本の冊数です。貸借PCで貸出するときに確かめます。",
    )
    lender_logout_shortcut = models.CharField(
        "貸借PCのログアウトのショートカットキー",
        max_length=30,
        default=DEFAULT_LENDER_LOGOUT_SHORTCUT,
        validators=[validate_shortcut],
        help_text="貸借PCでこのキーを押すと、ログアウトのダイアログが開きます（ロゴの5秒長押しでも開けます）。",
    )
    due_soon_days = models.PositiveSmallIntegerField(
        "返却期限前の通知を送る日（期限の何日前か）",
        default=7,
        help_text=(
            "返却期限のこの日数前になった貸出に、「返却期限前」の通知を1回送ります。（1～30日）"
            "管理者向けの「返却期限間近」の通知にも使います。"
        ),
    )

    class Meta:
        verbose_name = "システム設定"
        verbose_name_plural = "システム設定"

    def save(self, *args, **kwargs):
        self.pk = 1  # 常に1行だけにする
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return "システム設定"


# ---------------------------------------------------------------------------
# 図書
# ---------------------------------------------------------------------------

class Tag(models.Model):
    """タグ。図書と評価の両方に付ける。"""
    name = models.CharField("タグ名", max_length=50, unique=True)

    def __str__(self):
        return self.name


class Book(models.Model):
    """図書。ISBN単位で1件。貸出可能数は保存せず、貸出中の件数から計算する。"""
    title = models.CharField("タイトル", max_length=255)
    author = models.CharField("著者", max_length=255, blank=True)
    isbn = models.CharField("ISBN", max_length=13, unique=True)  # ハイフンなし13桁に正規化して保存する
    edition_year = models.PositiveSmallIntegerField("出版年", null=True, blank=True)
    # 本の内容紹介。追加時に openBD から取れればその文、取れなければ管理者が入力する（空でもよい）
    description = models.TextField("概要", blank=True)
    total_copies = models.PositiveIntegerField("冊数", default=1)  # 紛失時は減らす
    shelf = models.CharField("本棚", max_length=50, blank=True)  # 本が置いてある本棚（例: A-3）
    is_suspended = models.BooleanField("貸出停止", default=False)
    created_at = models.DateTimeField("登録日時", default=timezone.now)

    tags = models.ManyToManyField(Tag, through="BookTag", related_name="books")

    def __str__(self):
        return self.title

    @property
    def lending_count(self):
        """貸出中の冊数。紛失扱いのものは数えない。"""
        return self.rentals.filter(returned_at__isnull=True, is_lost=False).count()

    @property
    def available_copies(self):
        return self.total_copies - self.lending_count


class BookTag(models.Model):
    """図書とタグの中間テーブル。削除せず無効化する。"""
    book = models.ForeignKey(Book, verbose_name="図書", on_delete=models.CASCADE)
    tag = models.ForeignKey(Tag, verbose_name="タグ", on_delete=models.CASCADE)
    is_active = models.BooleanField("有効", default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["book", "tag"], name="unique_book_tag"),
        ]

    def __str__(self):
        return f"{self.book} - {self.tag}"


# ---------------------------------------------------------------------------
# 貸出
# ---------------------------------------------------------------------------

class Rental(models.Model):
    """貸出記録。returned_at が NULL の間は貸出中。"""
    student = models.ForeignKey(
        "accounts.Student", verbose_name="生徒", on_delete=models.PROTECT, related_name="rentals"
    )
    book = models.ForeignKey(
        Book, verbose_name="図書", on_delete=models.PROTECT, related_name="rentals"
    )
    checkout_at = models.DateTimeField("貸出日時", default=timezone.now)
    due_date = models.DateField("返却期限", blank=True)  # 未指定なら save() で貸出日の3か月後を入れる
    returned_at = models.DateTimeField("返却日時", null=True, blank=True)
    is_lost = models.BooleanField("紛失", default=False)

    # 管理者が「強制返却」「紛失」にしたときの記録（普通の返却では空のまま）
    admin_reason = models.TextField("強制返却・紛失の理由", blank=True)
    admin_user = models.ForeignKey(
        "accounts.User", verbose_name="処理した管理者", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    admin_processed_at = models.DateTimeField("処理日時", null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["student", "returned_at"], name="rental_student_return_idx"),
            models.Index(fields=["book", "returned_at"], name="rental_book_return_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(returned_at__isnull=True) | Q(returned_at__gte=F("checkout_at")),
                name="rental_return_after_checkout",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.due_date is None:
            self.due_date = add_months(self.checkout_on, 3)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.student} - {self.book}（{self.checkout_on}）"

    @property
    def checkout_on(self):
        """貸出日（日本時間の日付）。"""
        return timezone.localdate(self.checkout_at)

    @property
    def returned_on(self):
        """返却日（日本時間の日付）。未返却なら None。"""
        return timezone.localdate(self.returned_at) if self.returned_at else None

    @property
    def is_lending(self):
        """貸出中かどうか。"""
        return self.returned_at is None and not self.is_lost

    @property
    def is_overdue(self):
        return self.is_lending and self.due_date < timezone.localdate()

    @property
    def is_force_returned(self):
        """管理者が強制返却したか（理由つきで返却日が入っている）。"""
        return self.admin_processed_at is not None and self.returned_at is not None and not self.is_lost


# ---------------------------------------------------------------------------
# 評価・通報
# ---------------------------------------------------------------------------

class Review(models.Model):
    """図書の評価。1人1冊につき1件。削除せず無効化する。
    投稿者は生徒（student）か管理者（admin_user）のどちらか一方。"""
    student = models.ForeignKey(
        "accounts.Student", verbose_name="生徒", on_delete=models.PROTECT, related_name="reviews",
        null=True, blank=True,
    )
    admin_user = models.ForeignKey(
        "accounts.User", verbose_name="管理者", on_delete=models.PROTECT, related_name="admin_reviews",
        null=True, blank=True,
    )
    book = models.ForeignKey(
        Book, verbose_name="図書", on_delete=models.PROTECT, related_name="reviews"
    )
    point = models.PositiveSmallIntegerField(
        "評価点", validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    comment = models.TextField("コメント", blank=True)
    # 投稿した時点の学年。学年は年度で変わるので、表示には今の学年ではなくこれを使う。管理者の口コミは空
    grade = models.PositiveSmallIntegerField("投稿時の学年", null=True, blank=True)
    created_at = models.DateTimeField("投稿日時", default=timezone.now)
    updated_at = models.DateTimeField("更新日時", auto_now=True)
    is_active = models.BooleanField("有効", default=True)  # ER図の is_deleted の逆

    tags = models.ManyToManyField(Tag, through="ReviewTag", related_name="reviews")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["student", "book"], name="unique_review_per_student_book"),
            models.UniqueConstraint(fields=["admin_user", "book"], name="unique_review_per_admin_book"),
            models.CheckConstraint(
                condition=Q(point__gte=1, point__lte=5),
                name="review_point_range",
            ),
            # 生徒と管理者のどちらか一方だけを入れる
            models.CheckConstraint(
                condition=(Q(student__isnull=False, admin_user__isnull=True)
                           | Q(student__isnull=True, admin_user__isnull=False)),
                name="review_author_student_xor_admin",
            ),
        ]

    def save(self, *args, **kwargs):
        # 生徒の口コミは、初めて保存するときの学年を記録する（編集しても変えない）
        if self.grade is None and self.student_id is not None:
            self.grade = self.student.grade
            if "update_fields" in kwargs and kwargs["update_fields"] is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "grade"}
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.book}：{self.point}点（{self.reviewer_name}）"

    @property
    def reviewer_name(self):
        """画面に出す投稿者名。生徒は「学科/投稿時の学年」、管理者は「先生」と表示する。"""
        if self.student_id is not None:
            return f"{self.student.department.name}/{self.grade or self.student.grade}年"
        return "先生"

    @property
    def is_deleted(self):
        return not self.is_active


class ReviewTag(models.Model):
    """評価とタグの中間テーブル。"""
    review = models.ForeignKey(Review, verbose_name="評価", on_delete=models.CASCADE)
    tag = models.ForeignKey(Tag, verbose_name="タグ", on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["review", "tag"], name="unique_review_tag"),
        ]

    def __str__(self):
        return f"{self.review_id} - {self.tag}"


class ReportClass(models.Model):
    """通報の種別（マスタ）。"""
    name = models.CharField("通報種別", max_length=50)

    def __str__(self):
        return self.name


class Report(models.Model):
    """評価の通報。同じ生徒は同じ評価を1回だけ通報できる。"""
    student = models.ForeignKey(
        "accounts.Student", verbose_name="通報した生徒", on_delete=models.CASCADE, related_name="reports"
    )
    review = models.ForeignKey(
        Review, verbose_name="通報された評価", on_delete=models.CASCADE, related_name="reports"
    )
    report_class = models.ForeignKey(
        ReportClass, verbose_name="通報種別", on_delete=models.PROTECT, related_name="reports"
    )
    reported_at = models.DateTimeField("通報日時", default=timezone.now)
    comment = models.TextField("コメント", blank=True)
    is_seen = models.BooleanField("既読", default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["student", "review"], name="unique_report_per_student_review"),
        ]

    def __str__(self):
        return f"{self.student} → 評価{self.review_id}（{self.report_class}）"


# ---------------------------------------------------------------------------
# 通知
# ---------------------------------------------------------------------------

class NoticeClassQuerySet(models.QuerySet):
    def for_students(self):
        """生徒向けの Slack 通知の種別だけにする（管理者向けのアプリ内通知の種別を除く）。"""
        # code が空（管理者が画面から追加した種別）は残る
        return self.exclude(code__in=NoticeClass.ADMIN_CODES)


class NoticeClass(models.Model):
    """通知の種別と通知文のテンプレート（マスタ）。

    生徒向けの Slack 通知（Notice）と、管理者向けのアプリ内通知（AdminNotice）の種別が同じ表に入っている。
    管理者向けの種別は ADMIN_CODES のコードを持ち、定期通知（送り先・通知日）にはできない。
    """

    class Code(models.TextChoices):
        """プログラムから種別を探すための固定コード。name は画面表示用なので自由に変えてよい。"""
        DUE_SOON = "due_soon", "返却期限前"
        OVERDUE = "overdue", "返却期限超過"
        GRADUATION = "graduation", "卒業前の返却"
        MANUAL = "manual", "個別通知"  # 管理者が貸出詳細から本文を書いて送る通知
        REVIEW_REQUEST = "review_request", "評価のお願い"  # 貸借PCで返却した直後に送る通知
        WELCOME = "welcome", "アカウント登録"  # 生徒がアカウントを作った直後に送る通知
        # ここから下は管理者向けのアプリ内通知（AdminNotice）の種別
        LEND = "lend", "貸出"
        RETURN = "return", "返却"
        LONG_LOAN = "long_loan", "4か月貸出中"
        GRADUATING_SOON = "graduating_soon", "卒業間近"
        DUE_SOON_ADMIN = "due_soon_admin", "返却期限間近"  # 生徒の返却期限がシステム設定の日数以内に迫ったとき
        OVERDUE_ADMIN = "overdue_admin", "返却期限切れ"  # 返却期限の翌日になっても返却されていないとき
        FORCE_RETURN = "force_return", "強制返却"  # 管理者が manager で強制返却したとき
        SHORTCUT_CHANGE = "shortcut_change", "ログアウトキー変更"  # システム設定で貸借PCのログアウトキーを変えたとき

    class Target(models.TextChoices):
        """定期通知（NoticeDate の日に送る通知）の送り先。"""
        LENDING = "lending", "本を借りている生徒"
        GRADUATING = "graduating", "今年度卒業する、本を借りている生徒"

    code = models.CharField(
        "コード", max_length=30, choices=Code.choices, unique=True, null=True, blank=True
    )  # 空なのは管理者が画面から追加した種別だけ（削除できるのもこれだけ）
    name = models.CharField("通知種別", max_length=50)
    text = models.TextField("通知文")
    # 送り先を入れると、NoticeDate の日に定期通知として送る。空なら定期通知にしない（期限前・期限超過など）
    target = models.CharField("定期通知の送り先", max_length=20, choices=Target.choices, null=True, blank=True)
    # 定期通知（送り先あり）を一時的に止めるスイッチ。通知日は残したまま送らなくなる。
    # 日付が決まっていない通知（送り先なし）には使わない
    is_enabled = models.BooleanField("定期通知を送る", default=True)

    # 管理者向けのアプリ内通知（AdminNotice）の種別。通知内容・送信設定の画面には出さない
    ADMIN_CODES = frozenset({
        Code.LEND, Code.RETURN, Code.LONG_LOAN, Code.GRADUATING_SOON, Code.DUE_SOON_ADMIN, Code.OVERDUE_ADMIN,
        Code.FORCE_RETURN, Code.SHORTCUT_CHANGE,
    })

    objects = NoticeClassQuerySet.as_manager()

    def __str__(self):
        return self.name

    @property
    def is_admin_notice(self):
        return self.code in self.ADMIN_CODES

    def clean(self):
        # 送り先を入れると生徒に Slack で送られてしまうので、管理者向けの種別には入れさせない
        if self.target and self.is_admin_notice:
            raise ValidationError({"target": "管理者向けの通知種別は定期通知にできません。"})


class NoticeDate(models.Model):
    """通知を送る日。interval_days が NULL なら1回のみ、あれば終了日まで間隔を空けて繰り返す。"""
    notice_class = models.ForeignKey(
        NoticeClass, verbose_name="通知種別", on_delete=models.CASCADE, related_name="dates"
    )
    notice_month = models.PositiveSmallIntegerField("開始月")
    notice_day = models.PositiveSmallIntegerField("開始日")
    interval_days = models.PositiveSmallIntegerField("繰り返し間隔（日）", null=True, blank=True)
    end_month = models.PositiveSmallIntegerField("終了月", null=True, blank=True)
    end_day = models.PositiveSmallIntegerField("終了日", null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(notice_month__gte=1, notice_month__lte=12),
                name="notice_date_month_range",
            ),
            models.CheckConstraint(
                condition=Q(notice_day__gte=1, notice_day__lte=31),
                name="notice_date_day_range",
            ),
            # 終了月と終了日は両方入れるか、両方空にする
            models.CheckConstraint(
                condition=(Q(end_month__isnull=True, end_day__isnull=True)
                           | Q(end_month__isnull=False, end_day__isnull=False)),
                name="notice_date_end_both_or_none",
            ),
            models.UniqueConstraint(
                fields=["notice_class", "notice_month", "notice_day"],
                name="unique_notice_date",
            ),
        ]

    def __str__(self):
        return f"{self.notice_class} {self.notice_month}/{self.notice_day}"

    def clean(self):
        """管理画面などのフォームで保存するときの入力チェック。"""
        errors = {}
        # 2/29 も設定できるよう、うるう年で日付が存在するか確かめる
        if self.notice_month and self.notice_day and not _is_valid_month_day(self.notice_month, self.notice_day):
            errors["notice_day"] = "存在しない日付です。"
        if (self.end_month is None) != (self.end_day is None):
            errors["end_day"] = "終了月と終了日は両方入力するか、両方空にしてください。"
        elif self.end_month and not _is_valid_month_day(self.end_month, self.end_day):
            errors["end_day"] = "存在しない日付です。"
        if "end_day" in errors:
            pass  # 終了日の入力が直るまで、繰り返し間隔との組み合わせはチェックしない
        elif self.interval_days == 0:
            errors["interval_days"] = "繰り返し間隔は1日以上にしてください。"
        elif self.interval_days and self.end_month is None:
            errors["end_month"] = "繰り返す場合は終了月・終了日を入力してください。"
        elif self.interval_days is None and self.end_month is not None:
            errors["interval_days"] = "終了日を入れる場合は繰り返し間隔も入力してください。"
        if self.notice_class_id and self.notice_class.target is None:
            errors["notice_class"] = "定期通知の送り先が設定されていない通知種別には、通知日を設定できません。"
        if errors:
            raise ValidationError(errors)


def _is_valid_month_day(month, day):
    try:
        date(2024, month, day)
    except ValueError:
        return False
    return True


class Notice(models.Model):
    """生徒へのSlack通知の送信履歴。1行が1通。"""
    student = models.ForeignKey(
        "accounts.Student", verbose_name="宛先の生徒", on_delete=models.CASCADE, related_name="notices"
    )
    notice_class = models.ForeignKey(
        NoticeClass, verbose_name="通知種別", on_delete=models.PROTECT, related_name="notices"
    )
    rental = models.ForeignKey(
        Rental, verbose_name="対象の貸出", on_delete=models.CASCADE, related_name="notices"
    )
    sent_at = models.DateTimeField("送信日時", default=timezone.now)
    is_success = models.BooleanField("送信成功", default=True)  # Slack送信の成否
    # 管理者が貸出詳細から送った通知のときだけ入る（自動の通知では空）
    text = models.TextField("送信した本文", blank=True)
    admin_user = models.ForeignKey(
        "accounts.User", verbose_name="送信した管理者", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )

    def __str__(self):
        return f"{self.notice_class} → {self.student}"


class AdminNotice(models.Model):
    """管理者向けのアプリ内通知（Slackは使わない）。貸出・返却・4か月貸出中・卒業間近・返却期限間近・返却期限切れなどで作られる。

    貸出に関係しない通知（貸借PCのログアウトキー変更など）は student・rental が空で、
    内容（detail）と操作した管理者（admin_user）を持つ。
    """
    notice_class = models.ForeignKey(
        NoticeClass, verbose_name="通知種別", on_delete=models.PROTECT, related_name="admin_notices"
    )
    student = models.ForeignKey(
        "accounts.Student", verbose_name="対象の生徒", on_delete=models.CASCADE, related_name="admin_notices",
        null=True, blank=True,
    )
    rental = models.ForeignKey(
        Rental, verbose_name="対象の貸出", on_delete=models.CASCADE, related_name="admin_notices",
        null=True, blank=True,
    )
    detail = models.CharField("内容", max_length=200, blank=True)
    admin_user = models.ForeignKey(
        "accounts.User", verbose_name="操作した管理者", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    created_at = models.DateTimeField("通知日時", default=timezone.now)
    is_seen = models.BooleanField("既読", default=False)  # 管理者全員で共通

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            # 同じ貸出について、同じ種別の通知は1回だけ作る（二重通知の防止）
            models.UniqueConstraint(
                fields=["notice_class", "rental"], name="unique_admin_notice_per_rental"
            ),
        ]

    def __str__(self):
        return f"{self.notice_class}（{self.student or self.detail}）"