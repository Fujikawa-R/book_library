import json
import logging
import threading

from django.conf import settings
from django.db import connections,transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from django.contrib.auth.backends import AllowAllUsersModelBackend
from django.db.models import Count
from django.utils import timezone
from django.core.cache import cache

from accounts.models import Student, TransactionQR 
from library.models import MAX_LOANS_UPPER, AdminNotice, Book, NoticeClass, Rental, SiteSetting
from django.urls import reverse
from library import notices
from .decorators import lender_required

# 貸借PCの流れ: standby → isbn_scan → qr_scan(QR/手動) → finish
# ※ await は Python の予約語なので、await.html の view 名は standby にしている

SCAN_TITLES = {
    "loan": "借りたい本のバーコードを読み取ってください",
    "return": "返却する本のバーコードを読み取ってください",
}

MAX_FAILS = 5
LOCK_SECONDS = 5 * 60

logger = logging.getLogger(__name__)

LOGOUT_MAX_FAILS = 5          # 隠しログアウトのパスワード間違いは5回まで
LOGOUT_LOCK_SECONDS = 5 * 60  # 超えたら5分間ログアウトできない


@lender_required
@require_POST
def lender_logout(request):
    """隠しログアウト。この貸借PCアカウントのパスワードが合っているときだけログアウトする。
    画面を移動せずに結果を返す（JSON）。間違いが続くと一定時間ロックする。"""
    from django.contrib.auth import logout

    key = f"lender_logout_fail:{request.user.pk}"
    fails = cache.get(key, 0)
    if fails >= LOGOUT_MAX_FAILS:
        return JsonResponse(
            {"ok": False, "error": "パスワードを続けて間違えたため、しばらくログアウトできません。5分ほど待ってください。"},
            status=429,
        )

    password = request.POST.get("password", "")
    if not password or not request.user.check_password(password):
        cache.set(key, fails + 1, LOGOUT_LOCK_SECONDS)
        return JsonResponse({"ok": False, "error": "パスワードが違います。"}, status=400)

    cache.delete(key)
    logout(request)
    return JsonResponse({"ok": True, "redirect": reverse("phone:login")})

@lender_required
def standby(request):
    clear_selection(request)
    return render(request, "lender/await.html")

def _max_books(mode):
    """1回の操作で選べる本の数。
    貸出はシステム設定の「同時に借りられる冊数」。返却は、上限を下げる前に多く借りていた生徒も
    まとめて返せるよう、設定できる最大値まで選べるようにする。"""
    return SiteSetting.load().max_loans if mode == "loan" else MAX_LOANS_UPPER


@lender_required
def isbn_scan(request, mode):
    clear_selection(request)
    return render(request, "lender/isbn_scan.html", {
        "mode": mode,
        "page_title": SCAN_TITLES[mode],
        "max_books": _max_books(mode),
    })

@lender_required
def qr_scan(request, mode):
    return render(request, "lender/qr_scan.html", {"mode": mode})

@lender_required
def finish(request):
    return render(request, "lender/finish.html", {"mode": request.GET.get("mode")})

def clear_selection(request):
    for mode in ("loan", "return"):
        request.session.pop(f"selected_books_{mode}", None)


def _isbn13_ok(isbn13):
    """ISBN-13の末尾のチェックデジットが正しいか"""
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(isbn13[:12]))
    return isbn13[12] == str((10 - total % 10) % 10)


def isbn10_to_13(isbn10):
    core = "978" + isbn10[:9]
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(core))
    return core + str((10 - total % 10) % 10)


def normalize_isbn(raw):
    """ハイフンや空白を除き、ISBN-13に統一する。不正なら None"""
    s = raw.replace("-", "").replace(" ", "").upper()
    if len(s) == 10 and s[:9].isdigit() and (s[9].isdigit() or s[9] == "X"):
        return isbn10_to_13(s)
    if len(s) == 13 and s.isdigit() and s[:3] in ("978", "979") and _isbn13_ok(s):
        return s
    return None

@lender_required
def book_info(request, isbn):
    isbn = normalize_isbn(isbn)
    if not isbn:
        return JsonResponse({"error": "この番号は読み取れませんでした。本の裏表紙の、上の段のバーコード（978で始まる番号）を読み取ってください。"}, status=400)

    book = Book.objects.filter(isbn=isbn).first()
    if book is None:
        return JsonResponse({"error": "この本は蔵書に登録されていません"}, status=404)

    if request.GET.get("mode") == "loan":
        if book.is_suspended or book.total_copies == 0:
            return JsonResponse({"error": "この本は貸出停止中です"}, status=409)
        lent = Rental.objects.filter(book=book, returned_at__isnull=True, is_lost=False).count()
        if lent >= book.total_copies:
            return JsonResponse({"error": "この本は現在貸出中です"}, status=409)
    
    return JsonResponse({
        "isbn": book.isbn,
        "title": book.title,
        "author": book.author,
    })

@require_POST
@lender_required
def save_selected_books(request, mode):
    try:
        books = json.loads(request.body)["books"]
        isbns = [normalize_isbn(str(item["isbn"])) for item in books]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"error": "送信データが正しくありません"}, status=400)

    max_books = _max_books(mode)
    if not 1 <= len(isbns) <= max_books:
        return JsonResponse({"error": f"本は1～{max_books}冊選択してください"}, status=400)
    if None in isbns or len(set(isbns)) != len(isbns):
        return JsonResponse({"error": "本の番号が正しくありません。もう一度、読み取ってください。"}, status=400)
    if Book.objects.filter(isbn__in=isbns).count() != len(isbns):
        return JsonResponse({"error": "蔵書に登録されていない本があります"}, status=404)

    request.session[f"selected_books_{mode}"] = isbns
    return JsonResponse({"success": True, "message": "ISBNを保存しました", "count": len(isbns)})

class AuthLocked(Exception):
    pass

def _auth_by_password(request):
    student_no = request.POST.get("student_id", "").strip()
    key = f"auth_fail:{student_no[:50]}"

    fails = cache.get(key, 0)
    if fails >= MAX_FAILS:
        raise AuthLocked

    password = request.POST.get("password", "")
    student = Student.objects.select_related("user").filter(student_no=student_no).first()
    user = None
    if student:
        # 無効化されたユーザーも返却できるよう、is_active を問わず認証するバックエンドを直接使う
        user = AllowAllUsersModelBackend().authenticate(
            request, username=student.user.get_username(), password=password
        )

    if user is None:
        # 存在しない学籍番号でも数えて、登録の有無を推測されないようにする
        cache.set(key, fails + 1, LOCK_SECONDS)
        return None

    cache.delete(key)
    return student

def _auth_by_qr(raw):
    """'20261113:トークン' を検証して Student を返す。不正なら None"""
    # リーダーとPCのキー配列が違うと ':' が '+' になることがあるため、'+' も区切りとして扱う
    date_part, _, token = raw.strip().replace("+", ":").replace("=", "_").partition(":")
    if not token:
        return None
    qr = TransactionQR.objects.select_related("student__user").filter(token=token).first()
    if qr is None or not qr.is_valid():
        return None
    if date_part != qr.created_on.strftime("%Y%m%d"):
        return None
    return qr.student

def _register_loans(student, isbns):
    if not student.user.is_active:
        raise ValueError("このアカウントは無効化されているため、貸出できません")

    # 同時操作で在庫が食い違わないよう、対象の本をロックして取得する
    books = list(Book.objects.select_for_update().filter(isbn__in=isbns))
    if len(books) != len(isbns):
        raise ValueError("蔵書に登録されていない本があります")

    # 貸出中 = 返却日がなく、紛失でもない貸出（紛失にした貸出は数えない）
    lent = dict(
        Rental.objects.filter(book__in=books, returned_at__isnull=True, is_lost=False)
        .values_list("book_id")
        .annotate(n=Count("id"))
    )
    borrowed_ids = set(
        Rental.objects.filter(student=student, returned_at__isnull=True, is_lost=False)
        .values_list("book_id", flat=True)
    )

    for book in books:
        if book.is_suspended:
            raise ValueError(f"「{book.title}」は貸出停止中です")
        if book.id in borrowed_ids:
            raise ValueError(f"「{book.title}」はすでに借りています")
        if lent.get(book.id, 0) >= book.total_copies:
            raise ValueError(f"「{book.title}」は貸出可能な冊数がありません")

    # 上のループで借用済みの本は除外済みなので、単純な合計で数えられる
    # 冊数の上限は manager のシステム設定で変更できる
    max_loans = SiteSetting.load().max_loans
    if len(borrowed_ids) + len(books) > max_loans:
        raise ValueError(f"同時に借りられるのは{max_loans}冊までです（現在{len(borrowed_ids)}冊借りています）")

    notice_class = NoticeClass.objects.filter(code=NoticeClass.Code.LEND).first()
    for book in books:
        rental = Rental.objects.create(student=student, book=book)
        if notice_class:
            AdminNotice.objects.get_or_create(
                notice_class=notice_class, student=student, rental=rental
            )

def _register_returns(student, isbns):
    rows = list(
        Rental.objects.filter(student=student, book__isbn__in=isbns, returned_at__isnull=True, is_lost=False)
        .values_list("pk", "book__isbn")
    )
    borrowed = {isbn for _, isbn in rows}
    not_borrowed = [isbn for isbn in isbns if isbn not in borrowed]
    if not_borrowed:
        titles = Book.objects.filter(isbn__in=not_borrowed).values_list("title", flat=True)
        raise ValueError("借りていない本が含まれています：" + "、".join(titles))

    rental_ids = [pk for pk, _ in rows]
    Rental.objects.filter(pk__in=rental_ids).update(returned_at=timezone.now())

    notice_class = NoticeClass.objects.filter(code=NoticeClass.Code.RETURN).first()
    if notice_class:
        for rental in Rental.objects.filter(pk__in=rental_ids):
            AdminNotice.objects.get_or_create(
                notice_class=notice_class, student=student, rental=rental
            )
    return rental_ids


def _send_review_requests_later(request, rental_ids):
    """返却した本の「評価のお願い」を Slack で送る。
    Slack の返事を待つと貸借PCの画面が止まるので、別スレッドで送って、画面はすぐ完了画面へ進める。"""
    # リンクは生徒のスマホから開くので、SITE_URL があればそれを使う
    base_url = settings.SITE_URL or request.build_absolute_uri("/").rstrip("/")

    def run():
        try:
            notices.send_review_requests(rental_ids, base_url)
        except Exception:
            logger.exception("評価のお願いの送信に失敗しました")
        finally:
            connections.close_all()  # このスレッドで開いたDB接続を閉じる

    threading.Thread(target=run, daemon=True).start()

@require_POST
@lender_required
def auth_submit(request, mode):
    qr_raw = request.POST.get("qr_token")
    tab = "qr" if qr_raw is not None else "manual"

    def fail(message, status=400):
        return render(request, "lender/qr_scan.html",
                    {"mode": mode, "error": message, "tab": tab}, status=status)

    # 1. 認証
    if qr_raw is not None:
        student = _auth_by_qr(qr_raw)
        error = "このQRコードは期限が切れています。スマホのマイページを開き直して、新しいQRコードを読み取ってください"
    else:
        try:
            student = _auth_by_password(request)
        except AuthLocked:
            return fail(f"認証に失敗した回数が多いため、{LOCK_SECONDS // 60}分後にもう一度お試しください", 429)
        error = "学籍番号またはパスワードが正しくありません"
    if student is None:
        return fail(error)

    # 2. 選択済みの本
    isbns = request.session.get(f"selected_books_{mode}")
    if not isbns:
        return fail("本が選択されていません。最初からやり直してください")

    try:
        with transaction.atomic():
            if mode == "loan":
                _register_loans(student, isbns)
            else:
                returned_ids = _register_returns(student, isbns)
    except ValueError as e:
        return fail(str(e))

    # 返却が確定したら（DBに保存した後で）、評価を書いてもらうよう Slack で知らせる
    if mode == "return":
        _send_review_requests_later(request, returned_ids)

    del request.session[f"selected_books_{mode}"]
    return redirect(f"{reverse('lender:finish')}?mode={mode}")