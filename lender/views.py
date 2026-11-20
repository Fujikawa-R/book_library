from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from django.contrib.auth import authenticate
from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from accounts.models import Student, TransactionQR 
from library.models import AdminNotice, Book, NoticeClass, Rental
from django.urls import reverse
from .decorators import lender_required

import json

# 貸借PCの流れ: standby → isbn_scan → qr_scan(QR/手動) → finish
# ※ await は Python の予約語なので、await.html の view 名は standby にしている

SCAN_TITLES = {
    "loan": "借りたい本のISBNを読み込んでください",
    "return": "返却する本のISBNを読み込んでください",
}

@lender_required
def standby(request):
    return render(request, "lender/await.html")

@lender_required
def isbn_scan(request, mode):
    return render(request, "lender/isbn_scan.html", {
        "mode": mode,
        "page_title": SCAN_TITLES[mode],
    })

@lender_required
def qr_scan(request, mode):
    return render(request, "lender/qr_scan.html", {"mode": mode})

@lender_required
def finish(request):
    mode = request.GET.get("mode")
    if mode not in ("loan", "return"):
        mode = "loan"
    return render(request, "lender/finish.html", {"mode": mode})


@require_POST
def cancel(request):
    # TODO: セッションの取引情報を破棄する
    return redirect("lender:standby")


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


def book_info(request, isbn):
    isbn = normalize_isbn(isbn)
    if not isbn:
        return JsonResponse({"error": "ISBNの形式が正しくありません"}, status=400)

    book = Book.objects.filter(isbn=isbn).first()
    if book is None:
        return JsonResponse({"error": "この本は蔵書に登録されていません"}, status=404)

    return JsonResponse({
        "isbn": book.isbn,
        "title": book.title,
        "author": book.author,
    })

@require_POST
def save_selected_books(request, mode):
    print("===== ISBN受信テスト =====")
    print("処理モード:", mode)

    if mode not in ("loan", "return"):
        return JsonResponse(
            {"error": "処理方法が正しくありません"},
            status=400
        )

    try:
        data = json.loads(request.body)
        books = data.get("books", [])

        print("受信したデータ:", data)
        print("受信したISBN一覧:", [
            item.get("isbn") for item in books
        ])

        if not isinstance(books, list) or not 1 <= len(books) <= 2:
            return JsonResponse(
                {"error": "本は1～2種類選択してください"},
                status=400
            )

        isbns = []

        for item in books:
            if not isinstance(item, dict):
                return JsonResponse(
                    {"error": "送信データが正しくありません"},
                    status=400
                )

            isbn = normalize_isbn(str(item.get("isbn", "")))

            if not isbn or isbn in isbns:
                return JsonResponse(
                    {"error": "ISBNが正しくありません"},
                    status=400
                )

            isbns.append(isbn)

        # 蔵書に登録されているISBNか確認
        registered = set(
            Book.objects.filter(isbn__in=isbns)
            .values_list("isbn", flat=True)
        )

        if set(isbns) != registered:
            return JsonResponse(
                {"error": "蔵書に登録されていない本があります"},
                status=404
            )

        # Djangoのセッションに保存
        request.session[f"selected_books_{mode}"] = isbns

        return JsonResponse({
            "success": True,
            "message": "ISBNを保存しました",
            "count": len(isbns)
        })

    except (json.JSONDecodeError, TypeError, AttributeError):
        return JsonResponse(
            {"error": "送信データが正しくありません"},
            status=400
        )

def _auth_by_password(request):
    student_no = request.POST.get("student_id", "").strip()
    password = request.POST.get("password", "")
    student = Student.objects.select_related("user").filter(student_no=student_no).first()
    if student is None:
        return None
    user = authenticate(request, username=student.user.get_username(), password=password)
    return student if user else None

def _auth_by_qr(raw):
    """'20261113+トークン' を検証して Student を返す。不正なら None"""
    date_part, sep, token = raw.strip().partition("+")
    if not sep or not token:
        return None
    qr = TransactionQR.objects.select_related("student__user").filter(token=token).first()
    if qr is None or not qr.is_valid():
        return None
    if date_part != qr.created_on.strftime("%Y%m%d"):
        return None
    return qr.student

def _register_loans(student, isbns):
    # 貸出中 = 返却日がなく、紛失でもない貸出（紛失にした貸出は数えない）
    # 同時操作で在庫が食い違わないよう、対象の本をロックして取得する
    books = list(Book.objects.select_for_update().filter(isbn__in=isbns))
    if len(books) != len(isbns):
        raise ValueError("蔵書に登録されていない本があります")

    lent = dict(
        Rental.objects.filter(book__in=books, return_date__isnull=True, is_lost=False)
        .values_list("book_id")
        .annotate(n=Count("id"))
    )
    already = set(
        Rental.objects.filter(student=student, book__in=books, return_date__isnull=True, is_lost=False)
        .values_list("book_id", flat=True)
    )

    for book in books:
        if book.is_suspended:
            raise ValueError(f"「{book.title}」は貸出停止中です")
        if book.id in already:
            raise ValueError(f"「{book.title}」はすでに借りています")
        if lent.get(book.id, 0) >= book.total_copies:
            raise ValueError(f"「{book.title}」は貸出可能な冊数がありません")

    notice_class = NoticeClass.objects.filter(name="貸出").first()
    for book in books:
        rental = Rental.objects.create(student=student, book=book)
        if notice_class:
            AdminNotice.objects.get_or_create(
                notice_class=notice_class, student=student, rental=rental
            )

def _register_returns(student, isbns):
    rows = list(
        Rental.objects.filter(student=student, book__isbn__in=isbns, return_date__isnull=True, is_lost=False)
        .values_list("pk", "book__isbn")
    )
    borrowed = {isbn for _, isbn in rows}
    not_borrowed = [isbn for isbn in isbns if isbn not in borrowed]
    if not_borrowed:
        titles = Book.objects.filter(isbn__in=not_borrowed).values_list("title", flat=True)
        raise ValueError("借りていない本が含まれています：" + "、".join(titles))

    rental_ids = [pk for pk, _ in rows]
    Rental.objects.filter(pk__in=rental_ids).update(return_date=timezone.localdate())

    notice_class = NoticeClass.objects.filter(name="返却").first()
    if notice_class:
        for rental in Rental.objects.filter(pk__in=rental_ids):
            AdminNotice.objects.get_or_create(
                notice_class=notice_class, student=student, rental=rental
            )

@require_POST
def auth_submit(request, mode):
    qr_raw = request.POST.get("qr_token")
    tab = "qr" if qr_raw is not None else "manual"

    def fail(message, status=400):
        return render(request, "lender/qr_scan.html",
                    {"mode": mode, "error": message, "tab": tab}, status=status)

    # 1. 認証
    if qr_raw is not None:
        student = _auth_by_qr(qr_raw)
        error = "QRコードを認識できませんでした（有効なのは当日分のみです）"
    else:
        student = _auth_by_password(request)
        error = "学籍番号またはパスワードが正しくありません"
    if student is None or student.is_deleted:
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
                _register_returns(student, isbns)
    except ValueError as e:
        return fail(str(e))

    del request.session[f"selected_books_{mode}"]
    return redirect(f"{reverse('lender:finish')}?mode={mode}")