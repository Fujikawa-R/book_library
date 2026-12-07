import logging
import re
from datetime import timedelta
from django.http import Http404
from django.shortcuts import redirect, render, get_object_or_404
from django.db.models import Avg, Q
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.cache import cache
from django.utils.encoding import force_bytes
from django.utils.http import urlencode, urlsafe_base64_encode
from django.contrib.auth.views import LoginView, PasswordResetConfirmView, PasswordResetView
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from accounts.models import User
from library.models import Book, BookTag, Rental, Report, ReportClass, Review, SiteSetting, Tag
from library.tags import active_book_tags, sync_book_tags_from_reviews
from accounts.models import Student, Department, TransactionQR
from library import notices, slack
from accounts.validators import normalize_school_email, normalize_student_email, email_enrollment_year_suffix
from lender.views import normalize_isbn

import qrcode
import qrcode.image.svg

logger = logging.getLogger(__name__)

# TODO: 実装が進んだら、ログイン必須（@login_required）と処理を追加する


def make_qr_svg(data):
    """文字列をQRコードのSVG文字列にする（テンプレートにそのまま埋め込む用）。"""
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    return img.to_string(encoding="unicode")


def admin_mypage(request):
    """管理者用マイページ。管理画面へのリンクと、自分が書いた口コミを表示する。"""
    my_reviews = (
        Review.objects.filter(admin_user=request.user, is_active=True)
        .select_related("book")
        .order_by("-updated_at")
    )
    return render(request, "phone/admin_mypage.html", {
        "my_reviews": my_reviews,
    })


@login_required
def mypage(request):
    student = Student.objects.select_related("user").filter(user=request.user).first()
    if student is None:
        # 貸借PCアカウントは貸借PCの画面へ
        if request.user.role == User.Role.LENDER:
            return redirect("lender:standby")
        # 管理者は Student を持たないので管理者用マイページへ
        if is_admin_user(request.user):
            return admin_mypage(request)
        raise Http404("この画面は生徒・管理者のみ利用できます。")

    today = timezone.localdate()

    # 取引用QRは1日1つ。今日の分がなければ作る
    transaction_qr, _ = TransactionQR.objects.get_or_create(student=student, created_on=today)
    # TODO: QRに入れる中身は検討中。今は「日付:トークン」。
    #       トークンはDB上で生徒に紐づいているので、読み取り側は token で TransactionQR を引けば生徒を特定できる
    qr_data = f"{transaction_qr.created_on:%Y%m%d}:{transaction_qr.token}"

    rentals = student.rentals.select_related("book").order_by("-checkout_date")
    current_rentals = list(rentals.filter(return_date__isnull=True, is_lost=False))
    past_rentals = rentals.filter(return_date__isnull=False)

    # 返却期限までの残り日数（マイナスなら延滞）
    for rental in current_rentals:
        rental.days_left = (rental.due_date - today).days
        rental.overdue_days = -rental.days_left
        # カードの色分け: 期限切れ・当日=赤、2週間以内=黄、それ以外=primary(青)
        if rental.days_left <= 0:
            rental.level = "is-danger"
        elif rental.days_left <= 14:
            rental.level = "is-warning"
        else:
            rental.level = ""

    # 同時に借りられる冊数（manager のシステム設定）と、あと何冊借りられるか
    max_loans = SiteSetting.load().max_loans
    loans_left = max(max_loans - len(current_rentals), 0)

    return render(request, "phone/mypage.html", {
        "student": student,
        "qr_svg": make_qr_svg(qr_data),
        "current_rentals": current_rentals,
        "max_loans": max_loans,
        "loans_left": loans_left,
        "past_rentals": past_rentals,
    })

def is_admin_user(user):
    return user.is_authenticated and (user.role == User.Role.ADMIN or user.is_superuser)


class PhoneLoginView(LoginView):
    """スマホ用ログイン。生徒・管理者は phone のマイページへ（LOGIN_REDIRECT_URL）、
    貸借PCアカウントは貸借PCの待機画面へ。"""
    template_name = "registration/login.html"

    def get_success_url(self):
        if self.request.user.role == User.Role.LENDER:
            # 貸借PCは lender の画面以外に用はないので、next が lender 以外を指していても待機画面へ
            lender_home = reverse("lender:standby")
            url = self.get_redirect_url()
            return url if url.startswith(lender_home) else lender_home
        return super().get_success_url()


def check_student_name(name):
    """名前の入力チェック。問題があればエラーメッセージ、なければ None。"""
    if not name:
        return "名前を入力してください。"
    if len(name) > Student._meta.get_field("student_name").max_length:
        return "名前は50文字以内で入力してください。"
    return None


@login_required
def setting(request):
    # 生徒は Student を持つ。管理者は持たないので、メールとパスワードだけ変更できる
    student = Student.objects.select_related("user", "department").filter(user=request.user).first()
    is_admin = request.user.role == User.Role.ADMIN or request.user.is_superuser
    if student is None and not is_admin:
        raise Http404("この画面は生徒・管理者のみ利用できます。")

    error = None
    success = {
        "1": "設定を保存しました。",
        "password": "パスワードを変更しました。",
    }.get(request.GET.get("saved"))

    if request.method == "POST":
        email = request.POST.get("email", "").strip().lower()
        student_name = request.POST.get("student_name", "").strip()
        # 学科は生徒が変更できない（変更は管理者が manager のユーザー詳細で行う）

        current_password = request.POST.get("current_password", "")
        new_password = request.POST.get("new_password", "")
        confirm_password = request.POST.get("confirm_password", "")

        # メールアドレスを変更したときだけ形式をチェックする
        # （チェック導入前に登録したアカウントでも、名前やパスワードは変更できるように）
        email_changed = email != request.user.email.lower()
        email_error = None
        if email_changed and student is None:
            # 管理者：学校ドメインかどうかだけチェック
            try:
                email = normalize_school_email(email)
            except ValidationError as e:
                email_error = e.messages[0]
        elif email_changed:
            try:
                email = normalize_student_email(email)
            except ValidationError as e:
                email_error = e.messages[0]
            else:
                if email_enrollment_year_suffix(email) != str(student.enrollment_year)[-2:]:
                    email_error = "メールアドレスの入学年が登録済みの入学年と一致しません。"

        # 名前は生徒のときだけ
        name_error = check_student_name(student_name) if student else None

        if name_error:
            error = name_error

        elif email_error:
            error = email_error

        elif User.objects.filter(email__iexact=email).exclude(
            pk=request.user.pk
        ).exists():
            error = "このメールアドレスは既に使用されています。"

        elif current_password or new_password or confirm_password:
            if not all([current_password, new_password, confirm_password]):
                error = "パスワード変更欄をすべて入力してください。"

            elif not request.user.check_password(current_password):
                error = "現在のパスワードが正しくありません。"

            elif new_password != confirm_password:
                error = "新しいパスワードが一致しません。"

            else:
                try:
                    validate_password(new_password, request.user)
                except ValidationError as e:
                    error = " ".join(e.messages)

        if error is None:
            try:
                with transaction.atomic():
                    request.user.email = email

                    if new_password:
                        request.user.set_password(new_password)

                    request.user.save()

                    if student is not None:
                        student.student_name = student_name
                        student.save(update_fields=["student_name"])

                if new_password:
                    update_session_auth_hash(request, request.user)

                saved = "password" if new_password else "1"
                return redirect(f"{reverse('phone:setting')}?saved={saved}")

            except Exception:
                error = "保存に失敗しました。もう一度お試しください。"

    return render(request, "phone/setting.html", {
        "student": student,
        "error": error,
        "success": success,
    })

ISBN_PARTIAL_MIN_LENGTH = 4  # ISBNの一部で探すときの最低桁数（短すぎると関係ない本まで出るため）


def book_search(request):
    books = Book.objects.filter(is_suspended=False)

    query = request.GET.get("q", "").strip()
    sort = request.GET.get("sort", "rating")

    # 「#タグ名」で始まる検索はタグだけで探す（タグのボタンを押したときもこの形）
    tag_query = ""
    if query.startswith(("#", "＃")):
        tag_query = query.lstrip("#＃").strip()

    if tag_query:
        # タグ名と完全に同じものを優先し、なければタグ名の一部で探す
        tag_books = Q(booktag__is_active=True)
        if Tag.objects.filter(name__iexact=tag_query, booktag__is_active=True).exists():
            tag_books &= Q(booktag__tag__name__iexact=tag_query)
        else:
            tag_books &= Q(booktag__tag__name__icontains=tag_query)
        books = books.filter(tag_books).distinct()

    elif query:
        condition = (
            Q(title__icontains=query)
            | Q(author__icontains=query)
            # 本に付いているタグ名でも探す（管理者が外したタグは除く）
            | Q(booktag__is_active=True, booktag__tag__name__icontains=query)
        )

        # ISBN（10桁/13桁・ハイフン可）が入力されたら ISBN でも探す
        isbn = normalize_isbn(query)
        if isbn:
            condition |= Q(isbn=isbn)

        # 数字だけ（ハイフン・空白可）なら ISBN の一部としても探す（例：末尾の数桁だけ）
        digits = re.sub(r"[-\s]", "", query)
        if digits.isdigit() and len(digits) >= ISBN_PARTIAL_MIN_LENGTH:
            condition |= Q(isbn__contains=digits)

        books = books.filter(condition).distinct()  # タグが複数一致しても同じ本を1回だけ出す

    # 選べるタグ＝貸出停止でない本に有効に付いているタグ（名前順）
    tag_choices = list(
        Tag.objects.filter(booktag__is_active=True, booktag__book__is_suspended=False)
        .distinct().order_by("name")
    )
    # タグ一覧で選んだタグ。複数選んだときは、すべてのタグが付いている本だけにする
    choice_ids = {tag.pk for tag in tag_choices}
    selected_tag_ids = [
        int(t) for t in dict.fromkeys(request.GET.getlist("tags")) if t.isdigit() and int(t) in choice_ids
    ]
    for tag_id in selected_tag_ids:
        books = books.filter(
            pk__in=BookTag.objects.filter(tag_id=tag_id, is_active=True).values("book_id")
        )

    books = list(books)

    for book in books:
        book.rating = Review.objects.filter(
            book=book,
            is_active=True
        ).aggregate(average=Avg("point"))["average"]

        rental_count = Rental.objects.filter(
            book=book,
            return_date__isnull=True,
            is_lost=False
        ).count()

        book.stock = max(0, book.total_copies - rental_count)

    if sort == "rating":
        books.sort(
            key=lambda book: book.rating if book.rating is not None else -1,
            reverse=True
        )

    elif sort == "stock":
        books.sort(
            key=lambda book: book.stock,
            reverse=True
        )

    # 並び替えのリンクに、今の検索条件（キーワード・選んだタグ）を引き継ぐ
    search_params = urlencode([("q", query)] + [("tags", t) for t in selected_tag_ids])

    return render(request, "phone/book_search.html", {
        "books": books,
        "query": query,
        "sort": sort,
        "tag_query": tag_query,
        "tag_choices": tag_choices,
        "selected_tag_ids": selected_tag_ids,
        "selected_tag_names": [t.name for t in tag_choices if t.pk in selected_tag_ids],
        "search_params": search_params,
    })

REVIEW_TAG_LIMIT = 5  # 1件の口コミに付けられるタグの上限
TAG_NAME_MAX_LENGTH = Tag._meta.get_field("name").max_length
REVIEW_DAYS_AFTER_RETURN = 7  # 生徒は返却日からこの日数後まで口コミを書ける
BOOK_TITLE_MAX_LENGTH = Book._meta.get_field("title").max_length
BOOK_AUTHOR_MAX_LENGTH = Book._meta.get_field("author").max_length
BOOK_DESCRIPTION_MAX_LENGTH = 2000  # 管理画面（manager.views.DESCRIPTION_MAX_LENGTH）と同じ


def student_can_review(student, book):
    """生徒がその本の口コミを書けるか（貸出中、または返却から7日以内。紛失扱いの貸出は対象外）。"""
    oldest_return = timezone.localdate() - timedelta(days=REVIEW_DAYS_AFTER_RETURN)
    return Rental.objects.filter(student=student, book=book, is_lost=False).filter(
        Q(return_date__isnull=True) | Q(return_date__gte=oldest_return)
    ).exists()


@login_required
def book_detail(request, isbn):
    """図書詳細。自分の口コミの投稿・編集・削除もこの画面で行う（POST）。
    貸出停止中の本も、マイページの貸出履歴などから開けるように表示する（画面に「貸出停止中」と出す）。"""
    book = get_object_or_404(Book, isbn=isbn)

    # 生徒は貸出中か返却から一定期間内のみ、管理者はいつでも口コミを書ける。それ以外（貸借PCなど）は閲覧のみ
    student = Student.objects.filter(user=request.user).first()
    is_admin = request.user.role == User.Role.ADMIN or request.user.is_superuser

    if student is not None:
        author = {"student": student}
    elif is_admin:
        author = {"admin_user": request.user}
    else:
        author = None

    # 投稿・編集できるか（自分の口コミの削除は期間外でもできる）
    can_review = is_admin or (student is not None and student_can_review(student, book))

    # 削除済み（無効化）を含めて自分の口コミを取得する（1人1冊1件の制約があるため）
    my_review = None
    if author is not None:
        my_review = Review.objects.filter(book=book, **author).first()

    error = None
    form_point = my_review.point if my_review and my_review.is_active else ""
    form_comment = my_review.comment if my_review and my_review.is_active else ""
    form_tag_ids = (
        [str(pk) for pk in my_review.tags.values_list("pk", flat=True)]
        if my_review and my_review.is_active else []
    )
    form_new_tags = ""

    # 管理者用：図書情報の編集フォームの値（エラー時は入力値を戻す）
    admin_error = None
    admin_form = {
        "title": book.title,
        "author": book.author,
        "total_copies": str(book.total_copies),
        "description": book.description,
    }
    admin_action = request.POST.get("action", "") if request.method == "POST" else ""

    if admin_action in ("admin_save", "suspend_book", "resume_book"):
        # 図書の編集・貸出停止は管理者だけ（管理画面の図書詳細と同じ処理）
        if not is_admin:
            raise PermissionDenied

        if admin_action == "suspend_book":
            book.is_suspended = True
            book.save(update_fields=["is_suspended"])
            messages.success(request, "この本を貸出停止にしました。")
            return redirect("phone:book_detail", isbn=book.isbn)

        if admin_action == "resume_book":
            book.is_suspended = False
            book.save(update_fields=["is_suspended"])
            messages.success(request, "この本の貸出を再開しました。")
            return redirect("phone:book_detail", isbn=book.isbn)

        admin_form = {
            "title": request.POST.get("title", "").strip(),
            "author": request.POST.get("author", "").strip(),
            "total_copies": request.POST.get("total_copies", "").strip(),
            "description": request.POST.get("description", "").strip(),
        }
        if not admin_form["title"]:
            admin_error = "タイトルを入力してください。"
        elif len(admin_form["title"]) > BOOK_TITLE_MAX_LENGTH or len(admin_form["author"]) > BOOK_AUTHOR_MAX_LENGTH:
            admin_error = f"タイトル・著者は{BOOK_TITLE_MAX_LENGTH}文字以内で入力してください。"
        elif not admin_form["total_copies"].isdigit():
            admin_error = "冊数は0以上の整数で入力してください。"
        elif len(admin_form["description"]) > BOOK_DESCRIPTION_MAX_LENGTH:
            admin_error = f"概要は{BOOK_DESCRIPTION_MAX_LENGTH}文字以内で入力してください。"
        else:
            book.title = admin_form["title"]
            book.author = admin_form["author"]
            book.total_copies = int(admin_form["total_copies"])
            book.description = admin_form["description"]
            book.save(update_fields=["title", "author", "total_copies", "description"])
            messages.success(request, "図書情報を保存しました。")
            return redirect("phone:book_detail", isbn=book.isbn)

    elif request.method == "POST":
        if author is None:
            error = "このアカウントでは口コミを投稿できません。"

        elif request.POST.get("action") == "delete":
            if my_review is not None and my_review.is_active:
                my_review.is_active = False
                my_review.save(update_fields=["is_active", "updated_at"])
            return redirect("phone:book_detail", isbn=book.isbn)

        elif not can_review:
            error = f"口コミを書けるのは、貸出中または返却から{REVIEW_DAYS_AFTER_RETURN}日以内の本だけです。"

        else:
            point = request.POST.get("point", "")
            comment = request.POST.get("comment", "").strip()
            form_point, form_comment = point, comment

            # タグ：既存タグはチェックボックス、新しいタグは「,」「、」や空白区切りで入力
            form_tag_ids = [t for t in request.POST.getlist("tags") if t.isdigit()]
            form_new_tags = request.POST.get("new_tags", "").strip()
            selected_tags = list(Tag.objects.filter(pk__in=form_tag_ids))
            new_tag_names = list(dict.fromkeys(
                name for name in re.split(r"[,、，\s]+", form_new_tags) if name
            ))
            tag_count = len({t.name for t in selected_tags} | set(new_tag_names))

            if not point.isdigit() or not 1 <= int(point) <= 5:
                error = "評価点を1〜5で選択してください。"
            elif len(comment) > 1000:
                error = "コメントは1000文字以内で入力してください。"
            elif any(len(name) > TAG_NAME_MAX_LENGTH for name in new_tag_names):
                error = f"タグは1つ{TAG_NAME_MAX_LENGTH}文字以内で入力してください。"
            elif tag_count > REVIEW_TAG_LIMIT:
                error = f"タグは{REVIEW_TAG_LIMIT}個まで付けられます。"
            else:
                with transaction.atomic():
                    if my_review is None:
                        my_review = Review(book=book, **author)
                    my_review.point = int(point)
                    my_review.comment = comment
                    my_review.is_active = True
                    my_review.save()

                    for name in new_tag_names:
                        tag, _ = Tag.objects.get_or_create(name=name)
                        selected_tags.append(tag)
                    my_review.tags.set(selected_tags)

                    # 口コミで多く付けられたタグを本のタグにする
                    sync_book_tags_from_reviews(book)
                return redirect("phone:book_detail", isbn=book.isbn)

    reviews = Review.objects.filter(
        book=book,
        is_active=True
    ).select_related("student__department").prefetch_related("tags").order_by("-updated_at")

    book.rating = reviews.aggregate(
        average=Avg("point")
    )["average"]

    # 自分の口コミは「その他の口コミ」に出さない
    other_reviews = reviews.exclude(**author) if author else reviews

    rental_count = Rental.objects.filter(
        book=book,
        return_date__isnull=True,
        is_lost=False
    ).count()

    book.stock = max(0, book.total_copies - rental_count)

    return render(request, 'phone/book_detail.html', {
        'book': book,
        'book_tags': active_book_tags(book),
        'can_review': can_review,
        'show_review_period': student is not None and not can_review,
        'review_days_after_return': REVIEW_DAYS_AFTER_RETURN,
        'can_report': student is not None,  # 通報は生徒のみ（Report.student が必須のため）
        # 自分が通報済みの口コミは「通報済み」と表示する
        'reported_review_ids': set(
            Report.objects.filter(student=student, review__book=book).values_list("review_id", flat=True)
        ) if student is not None else set(),
        'my_review': my_review if my_review and my_review.is_active else None,
        'reviews': other_reviews,
        'error': error,
        'form_point': str(form_point),
        'form_comment': form_comment,
        'point_choices': ["5", "4", "3", "2", "1"],
        'tag_choices': Tag.objects.order_by("name"),
        'form_tag_ids': form_tag_ids,
        'form_new_tags': form_new_tags,
        'review_tag_limit': REVIEW_TAG_LIMIT,
        'is_admin': is_admin,
        'admin_error': admin_error,
        'admin_form': admin_form,
        'description_max_length': BOOK_DESCRIPTION_MAX_LENGTH,
        'lending_count': rental_count,
    })

def student_no_matches_year(student_no, year):
    """学籍番号の前半3桁の中に、入学年の下2桁が入っているか（例: 4250001 と 2025 → 「425」に「25」がある）。
    合っていなくても登録はできる。新規登録画面の確認ポップアップ（templates/phone/signup.html）と同じ判定。"""
    return str(year)[-2:] in str(student_no)[:3]


def signup(request):
    if request.user.is_authenticated:
        return redirect("phone:login")

    errors = []
    email = ""
    student_id = ""
    student_name = ""
    selected_department = ""
    admission_year = ""
    year_confirmed = ""

    if request.method == "POST":
        email = request.POST.get("email", "").strip().lower()
        student_id = request.POST.get("student_id", "").strip()
        student_name = request.POST.get("student_name", "").strip()
        selected_department = request.POST.get("department", "")
        admission_year = request.POST.get("admission_year", "").strip()
        password1 = request.POST.get("password1", "")
        password2 = request.POST.get("password2", "")
        # 確認ポップアップで「はい」を押した「学籍番号:入学年」の組み合わせ
        year_confirmed = request.POST.get("year_confirmed", "")

        # メールアドレスは学校のドメイン（@morijyobi.ac.jp）かだけ確かめる。
        # 本人のアドレスかどうかは、下の Slack ID の取得で確かめる
        email_ok = False
        try:
            email = normalize_school_email(email)
            email_ok = True
        except ValidationError as e:
            errors.extend(e.messages)

        # メールアドレスの重複確認
        if email_ok and User.objects.filter(email__iexact=email).exists():
            errors.append("このメールアドレスは既に登録されています。")

        # 学籍番号の重複確認
        if Student.objects.filter(student_no = student_id).exists():
            errors.append("この学籍番号は既に登録されています。")

        # パスワード確認
        if password1 != password2:
            errors.append("パスワードが一致しません")

        # 学科の確認
        department = Department.objects.filter(
            id = selected_department,
            is_active = True
        ).first() if selected_department.isdigit() else None

        if department is None:
            errors.append("学科を選択してください")
       
        #入学年の確認
        try:
            year = int(admission_year)
            if not 2000 <= year <= timezone.localdate().year:
                errors.append("入学年を正しく入力してください。")
        except ValueError:
            year = None
            errors.append("入学年を入力して下さい。")

        if not student_id:
            errors.append("学籍番号を入力してください。")

        # 名前の確認
        name_error = check_student_name(student_name)
        if name_error:
            errors.append(name_error)

        # メールアドレスから Slack ID を取得（他の入力が全部OKのときだけ問い合わせる）
        slack_id = None
        if not errors and slack.is_configured():
            try:
                slack_id = slack.get_slack_id_by_email(email)
            except slack.SlackUserNotFound:
                errors.append("このメールアドレスのSlackアカウントが見つかりません。Slackに登録しているアドレスを入力してください。")
            except slack.SlackError:
                errors.append("Slackとの通信に失敗しました。時間をおいて再度お試しください。")
            else:
                if Student.objects.filter(slack_id=slack_id).exists():
                    errors.append("このSlackアカウントはすでに登録されています。")

        #登録
        if not errors:
            with transaction.atomic():
                user = User.objects.create_user(
                    email = email,
                    password=password1,
                    role = User.Role.STUDENT
                )

                student = Student.objects.create(
                    user = user,
                    student_no = student_id,
                    student_name = student_name,
                    department = department,
                    enrollment_year = year,
                    slack_id = slack_id,
                )

            # 登録できたことを Slack で知らせる（送れなくても登録はそのまま進める）
            base_url = settings.SITE_URL or request.build_absolute_uri("/").rstrip("/")
            notices.send_welcome(student, base_url)

            # 登録したらログイン画面へ（自動ではログインしない）。登録したメールアドレスとパスワードでログインしてもらう
            messages.success(request, "登録が完了しました。登録したメールアドレスとパスワードでログインしてください。")
            # 学籍番号と入学年が合っていないのに、確認ポップアップで「はい」を押していないとき
            # （JavaScript が動かなかったときなど）は、ログイン画面で知らせる（登録はそのまま）
            if not student_no_matches_year(student_id, year) and year_confirmed != f"{student_id}:{year}":
                messages.warning(
                    request,
                    f"学籍番号（{student_id}）に入学年（{year}年）の下2桁「{str(year)[-2:]}」が見つかりませんでした。"
                )
            return redirect("phone:login")

    departments = Department.objects.filter(
        is_active=True
    ).order_by("name")
    return render(request, "phone/signup.html",{
        "errors":errors,
        "email": email,
        "student_id": student_id,
        "student_name": student_name,
        "selected_department": selected_department,
        "admission_year": admission_year,
        "year_confirmed": year_confirmed,
        "departments": departments,
    })

def review_update(request, isbn):
    # 評価の投稿・編集を受け取り、図書詳細へ戻る
    return redirect("phone:book_detail", isbn=isbn)


REPORT_COMMENT_MAX_LENGTH = 500


@login_required
def review_report(request, review_id):
    """口コミの通報。生徒だけが通報でき、同じ口コミは1人1回まで（Report の一意制約）。"""
    review = get_object_or_404(
        Review.objects.select_related("book", "student").prefetch_related("tags"),
        pk=review_id,
        is_active=True,
    )

    # Report.student が必須なので、通報できるのは生徒だけ
    student = Student.objects.filter(user=request.user).first()
    if student is None:
        raise Http404("通報は生徒のみ利用できます。")

    report_classes = ReportClass.objects.order_by("id")
    already_reported = Report.objects.filter(student=student, review=review).exists()
    is_own_review = review.student_id == student.id

    error = None
    form_class_id = ""
    form_comment = ""

    if request.method == "POST" and not already_reported and not is_own_review:
        form_class_id = request.POST.get("report_class", "")
        form_comment = request.POST.get("comment", "").strip()

        report_class = (
            report_classes.filter(pk=form_class_id).first() if form_class_id.isdigit() else None
        )

        if report_class is None:
            error = "通報の理由を選択してください。"
        elif len(form_comment) > REPORT_COMMENT_MAX_LENGTH:
            error = f"詳細は{REPORT_COMMENT_MAX_LENGTH}文字以内で入力してください。"
        else:
            try:
                Report.objects.create(
                    student=student,
                    review=review,
                    report_class=report_class,
                    comment=form_comment,
                )
            except IntegrityError:
                # 二重送信などで同時に保存されたとき
                pass
            return redirect(f"{reverse('phone:review_report', args=[review.id])}?done=1")

    return render(request, "phone/review_report.html", {
        "review": review,
        "report_classes": report_classes,
        "already_reported": already_reported,
        "is_own_review": is_own_review,
        "done": request.GET.get("done") == "1" and already_reported,
        "error": error,
        "form_class_id": form_class_id,
        "form_comment": form_comment,
        "comment_max_length": REPORT_COMMENT_MAX_LENGTH,
    })


def find_book_by_isbn(raw):
    """ISBN（10桁/13桁・ハイフン可）から公開中の本を探す。(book, エラーメッセージ) を返す。"""
    isbn = normalize_isbn(raw)
    if isbn is None:
        return None, "ISBNの形式が正しくありません。"
    book = Book.objects.filter(isbn=isbn, is_suspended=False).first()
    if book is None:
        return None, f"ISBN {isbn} の本は蔵書にありません。"
    return book, None


def isbn_scan(request):
    """カメラでISBNバーコードを読む画面。読めたら ?isbn= 付きで同じURLに来るので、本があれば詳細へ。"""
    error = None
    raw = request.GET.get("isbn", "").strip()
    if raw:
        book, error = find_book_by_isbn(raw)
        if book is not None:
            return redirect("phone:book_detail", isbn=book.isbn)

    return render(request, "phone/isbn_scan.html", {"error": error})


def isbn_typing(request):
    """ISBNの手入力は図書検索の検索欄で行うので、検索画面へ戻す。"""
    return redirect(reverse("phone:book_search") + "#isbn")


# パスワード再設定URLの送信回数の制限（いたずらで大量に送られないように）
RESET_EMAIL_LIMIT = 3           # 同じアカウント（メールアドレス）へは5分に3回まで
RESET_EMAIL_WINDOW = 5 * 60     # （秒）
RESET_IP_LIMIT = 10             # 同じ端末（IPアドレス）からは1時間に10回まで
RESET_IP_WINDOW = 60 * 60


def build_password_reset_url(request, user):
    """パスワード再設定用のURLを作る（例: http://ドメイン/phone/password-reset/MQ/xxxx-xxxx/）。
    - uidb64: ユーザーIDを URL で使える形にしたもの
    - token : そのユーザー専用の使い捨て合言葉。パスワードを変えるかログインすると無効になり、
              PASSWORD_RESET_TIMEOUT（24時間）を過ぎても無効になる"""
    uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    path = reverse("phone:password_reset_confirm", kwargs={"uidb64": uidb64, "token": token})
    return request.build_absolute_uri(path)


def build_password_reset_message(student, url):
    """Slackに送る本文。"""
    return (
        f"{student.student_name} さん\n"
        "yom yom（図書管理システム）でパスワード再設定のリクエストを受け付けました。\n"
        "以下のURLを開いて、新しいパスワードを設定してください。\n\n"
        f"{url}\n\n"
        "※ URLの有効期限は24時間で、一度だけ使えます。\n"
        "※ 心当たりがない場合は、このメッセージは無視してください。パスワードは変わりません。"
    )


def send_password_reset_to_slack(slack_id, text):
    """slack_id の人に text をBotからDMで送る。送れたら True。
    失敗しても画面は同じ「送信しました」を出すので、例外は投げずにログに残すだけ。"""
    if not slack.is_configured():
        if settings.DEBUG:
            # Bot Token 未設定の開発環境用。runserver の画面にURLを表示する（本番では出さない）
            print(f"[パスワード再設定] Slack未設定のため送信しません。Slack ID: {slack_id}\n{text}")
        return False
    try:
        slack.send_dm(slack_id, text)
    except slack.SlackError:
        logger.exception("パスワード再設定URLのSlack送信に失敗しました: %s", slack_id)
        return False
    return True


class PhonePasswordResetView(PasswordResetView):
    """パスワード再設定URLを、登録されている Slack ID 宛てに送る。
    登録されていないメールアドレスや、Slack ID が未登録でも同じ「送信しました」画面を出す
    （登録の有無を外に漏らさないため）。送りすぎのときも、同じ画面を出して送信だけしない。"""
    template_name = "registration/phone_password_reset_form.html"
    success_url = reverse_lazy("phone:password_reset_done")

    def form_valid(self, form):
        email = form.cleaned_data["email"].strip().lower()
        ip = self.request.META.get("REMOTE_ADDR", "")

        # 同じ端末から短時間に何度も送ろうとしている
        ip_key = f"pw_reset_ip:{ip}"
        cache.add(ip_key, 0, RESET_IP_WINDOW)
        if cache.incr(ip_key) > RESET_IP_LIMIT:
            return redirect(self.success_url)

        # 同じメールアドレスに短時間に何度も送ろうとしている
        email_key = f"pw_reset_email:{email}"
        cache.add(email_key, 0, RESET_EMAIL_WINDOW)  # add は「まだ無いときだけ」登録する
        if cache.incr(email_key) > RESET_EMAIL_LIMIT:
            return redirect(self.success_url)

        # get_users: そのメールアドレスの有効なユーザー（パスワード設定済み）だけを返す
        for user in form.get_users(email):
            student = Student.objects.filter(user=user).first()
            if student is None or not student.slack_id:
                # 管理者や Slack ID 未登録の人には送れない
                if settings.DEBUG:
                    reason = "生徒ではない（管理者）" if student is None else "Slack ID が未登録"
                    print(f"[パスワード再設定] 送信しませんでした: {reason}")
                continue
            url = build_password_reset_url(self.request, user)
            send_password_reset_to_slack(student.slack_id, build_password_reset_message(student, url))

        return redirect(self.success_url)


class PhonePasswordResetConfirmView(PasswordResetConfirmView):
    """SlackのURLから開く、新しいパスワードの入力画面。"""
    template_name = "registration/phone_password_reset_confirm.html"
    success_url = reverse_lazy("phone:password_reset_complete")
