from django.contrib.auth import get_user_model
from datetime import date, timedelta
from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, F, Q
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.contrib import messages
from accounts.models import Department, GraduationDateLog, Student, User

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render

import json
import re
import unicodedata
 
from django.contrib import messages
from django.db import transaction
from django.db.models import F
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods
 
from library import slack
from library.seeds import NOTICE_CLASSES
from library.shortcuts import DEFAULT_LENDER_LOGOUT_SHORTCUT, normalize_shortcut
from library.models import MAX_LOANS_UPPER, AdminNotice, Book, BookTag, Notice, NoticeClass, Rental, Report, Review, SiteSetting, Tag
from library.notices import _render as render_notice_text, placeholders_for
from .decorators import admin_required
from .forms import NoticeClassForm, NoticeDateFormSet, StudentForm

from accounts.forms import AdminSignUpForm, LenderSignUpForm
# このファイルのビューはすべて管理者専用（@admin_required）


PER_PAGE = 10


@admin_required
def book_list(request):
    keyword = request.GET.get("q", "").strip()
    order = request.GET.get("order", "new")  # new: 新着順 / old: 古い順

    # 貸出中の冊数（紛失扱いは除く）をまとめて数える。Book.available_copies を
    # 1冊ずつ呼ぶと一覧の件数分クエリが増えるので、ここで一括集計する。
    books = Book.objects.annotate(
        lending=Count(
            "rentals",
            filter=Q(rentals__returned_at__isnull=True, rentals__is_lost=False),
        )
    ).annotate(available=F("total_copies") - F("lending"))

    if keyword:
        books = books.filter(
            Q(title__icontains=keyword)
            | Q(author__icontains=keyword)
            | Q(isbn__icontains=keyword)
        )

    if order == "old":
        books = books.order_by("created_at", "id")
    else:
        order = "new"
        books = books.order_by("-created_at", "-id")

    page_obj = Paginator(books, PER_PAGE).get_page(request.GET.get("page"))

    context = {
        "page_obj": page_obj,
        "keyword": keyword,
        "order": order,
        # ページ送りのリンク用（検索語と並び順を引き継ぐ）
        "base_query": urlencode({"q": keyword, "order": order}),
        # 並び替えボタン用（並び順だけ反転）
        "sort_query": urlencode(
            {"q": keyword, "order": "old" if order == "new" else "new"}
        ),
    }
    return render(request, "manager/book_list.html", context)


MAX_QTY = 999
DESCRIPTION_MAX_LENGTH = 2000  # 本の概要の最大文字数
 
 
def _normalize_isbn(raw):
    """全角数字をNFKCで半角にし、ハイフンと空白を除く。"""
    return re.sub(r"[-\s]", "", unicodedata.normalize("NFKC", str(raw)))
 
 
def _is_valid_isbn13(isbn):
    """978/979始まりの13桁で、チェックディジットが合っているか。"""
    if not re.fullmatch(r"97[89]\d{10}", isbn):
        return False
    total = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(isbn[:12]))
    return (10 - total % 10) % 10 == int(isbn[12])
 
 
def _parse_books(raw_json):
    """POSTされたJSONを検証して (items, errors) を返す。同じISBNは冊数を合算する。"""
    try:
        data = json.loads(raw_json or "")
    except ValueError:
        return [], ["送信データを読み取れませんでした。"]
    if not isinstance(data, list) or not data:
        return [], ["登録する本がありません。"]
 
    title_max = Book._meta.get_field("title").max_length
    author_max = Book._meta.get_field("author").max_length
    shelf_max = Book._meta.get_field("shelf").max_length
 
    merged = {}
    errors = []
    for n, row in enumerate(data, start=1):
        label = f"{n}件目"
        if not isinstance(row, dict):
            errors.append(f"{label}: データの形式が正しくありません。")
            continue
 
        isbn = _normalize_isbn(row.get("isbn", ""))
        title = str(row.get("title", "")).strip()
        author = str(row.get("author", "")).strip()
        description = str(row.get("description", "")).strip()
        shelf = str(row.get("shelf", "")).strip()
        try:
            qty = int(row.get("qty", 1))
        except (TypeError, ValueError):
            qty = 0
 
        if not _is_valid_isbn13(isbn):
            errors.append(f"{label}: ISBNが正しくありません（{isbn or '空'}）。")
            continue
        if not title:
            errors.append(f"{label}（{isbn}）: タイトルを入力してください。")
            continue
        if title_max and len(title) > title_max:
            errors.append(f"{label}（{isbn}）: タイトルは{title_max}文字以内にしてください。")
            continue
        if author_max and len(author) > author_max:
            errors.append(f"{label}（{isbn}）: 著者は{author_max}文字以内にしてください。")
            continue
        if not 1 <= qty <= MAX_QTY:
            errors.append(f"{label}（{isbn}）: 冊数は1〜{MAX_QTY}の整数にしてください。")
            continue
        if len(description) > DESCRIPTION_MAX_LENGTH:
            errors.append(f"{label}（{isbn}）: 概要は{DESCRIPTION_MAX_LENGTH}文字以内にしてください。")
            continue
        if shelf_max and len(shelf) > shelf_max:
            errors.append(f"{label}（{isbn}）: 本棚は{shelf_max}文字以内にしてください。")
            continue
 
        if isbn in merged:
            merged[isbn]["qty"] += qty
            if shelf and not merged[isbn]["shelf"]:
                merged[isbn]["shelf"] = shelf
        else:
            merged[isbn] = {"isbn": isbn, "title": title, "author": author, "description": description,
                            "shelf": shelf, "qty": qty}
 
    return list(merged.values()), errors
 
 
def _book_add_context():
    """本追加画面用: 登録済みの本棚の一覧（入力候補に出す）。"""
    shelves = (Book.objects.exclude(shelf="").order_by("shelf")
               .values_list("shelf", flat=True).distinct())
    return {"shelves": list(shelves), "shelf_max": Book._meta.get_field("shelf").max_length}


@admin_required
@require_http_methods(["GET", "POST"])
def book_add(request):
    if request.method == "GET":
        return render(request, "manager/book_add.html", _book_add_context())
 
    items, errors = _parse_books(request.POST.get("books"))
    if errors:
        for e in errors:
            messages.error(request, e)
        return render(request, "manager/book_add.html", _book_add_context(), status=400)
 
    created = 0
    increased = 0
    total_copies = 0
    with transaction.atomic():
        for item in items:
            # 既存ならタイトル・著者は変えず、冊数だけ加算する
            updated = Book.objects.filter(isbn=item["isbn"]).update(
                total_copies=F("total_copies") + item["qty"]
            )
            if updated:
                increased += 1
                # 登録済みの本に概要がまだなければ、今回の概要を入れる（入っていれば変えない）
                if item["description"]:
                    Book.objects.filter(isbn=item["isbn"], description="").update(description=item["description"])
                # 本棚も同じく、まだ入っていなければ今回の本棚を入れる
                if item["shelf"]:
                    Book.objects.filter(isbn=item["isbn"], shelf="").update(shelf=item["shelf"])
            else:
                Book.objects.create(
                    isbn=item["isbn"],
                    title=item["title"],
                    author=item["author"],
                    description=item["description"],
                    shelf=item["shelf"],
                    total_copies=item["qty"],
                )
                created += 1
            total_copies += item["qty"]
 
    parts = []
    if created:
        parts.append(f"{created}種類を新規登録")
    if increased:
        parts.append(f"{increased}種類の冊数を追加")
    messages.success(request, f"{'、'.join(parts)}しました（合計{total_copies}冊）。")
    return redirect("manager:book_list")


def _get_tags(book):
    """この図書に付いているタグを名前順で返す。"""
    tag_ids = BookTag.objects.filter(book=book, is_active=True).values("tag_id")
    return Tag.objects.filter(pk__in=tag_ids).order_by("name")
 
 
def _attach_tag(book, name):
    """名前からタグを取得（なければ作成）して図書に付ける。"""
    name = name.strip()
    if not name:
        return
    tag, _ = Tag.objects.get_or_create(name=name)
    booktag, created = BookTag.objects.get_or_create(book=book, tag=tag)
    if not created and not booktag.is_active:
        booktag.is_active = True
        booktag.save(update_fields=["is_active"])
 
 
def _rename_tags(book, tag_ids, post):
    """この図書のタグだけを新しい名前に付け替える（他の図書のタグ名は変えない）。"""
    for tag_id in tag_ids:
        new_name = post.get(f"new_name_{tag_id}", "").strip()
        if not new_name:
            continue
        old = BookTag.objects.filter(
            book=book, tag_id=tag_id, is_active=True
        ).select_related("tag").first()
        if old is None or old.tag.name == new_name:
            continue
        old.is_active = False
        old.save(update_fields=["is_active"])
        _attach_tag(book, new_name)
 
 
def _detach_tags(book, tag_ids):
    """この図書からタグを外す（タグ自体や他の図書の紐づけは残す）。"""
    BookTag.objects.filter(book=book, tag_id__in=tag_ids).update(is_active=False)
 
 
SHELF_MAX_LENGTH = Book._meta.get_field("shelf").max_length


@admin_required
def book_detail(request, isbn):
    book = get_object_or_404(Book, isbn=isbn)
 
    if request.method == "POST":
        action = request.POST.get("action", "")
        selected = request.POST.getlist("selected_tags")
 
        with transaction.atomic():
            if action == "save":
                title = request.POST.get("title", "").strip()
                author = request.POST.get("author", "").strip()
                if title:
                    book.title = title
                if author:
                    book.author = author
                try:
                    copies = int(request.POST.get("total_copies", ""))
                except ValueError:
                    copies = None
                if copies is not None and copies >= 0:
                    book.total_copies = copies
                # 概要は空にもできる（長すぎる分は切り詰める）
                book.description = request.POST.get("description", "").strip()[:DESCRIPTION_MAX_LENGTH]
                # 本棚は空にもできる（長すぎる分は切り詰める）
                book.shelf = request.POST.get("shelf", "").strip()[:SHELF_MAX_LENGTH]
                book.save(update_fields=["title", "author", "total_copies", "description", "shelf"])
 
                # 既存タグの名前変更と、「タグを追加」で作った空行の新規タグ
                current_ids = [t.pk for t in _get_tags(book)]
                _rename_tags(book, current_ids, request.POST)
                for name in request.POST.getlist("add_tag_name"):
                    _attach_tag(book, name)
 
                # 保存したら図書一覧へ戻る
                return redirect("manager:book_list")
 
            elif action == "bulk_edit":
                _rename_tags(book, selected, request.POST)
 
            elif action == "bulk_delete":
                _detach_tags(book, selected)
 
            elif action == "suspend_book":
                # データは残して貸出だけ停止する
                book.is_suspended = True
                book.save(update_fields=["is_suspended"])
                return redirect("manager:book_list")
 
            elif action == "resume_book":
                book.is_suspended = False
                book.save(update_fields=["is_suspended"])
                return redirect("manager:book_list")
 
            elif "edit_tag" in request.POST:
                _rename_tags(book, [request.POST["edit_tag"]], request.POST)
 
            elif "delete_tag" in request.POST:
                _detach_tags(book, [request.POST["delete_tag"]])
 
        return redirect("manager:book_detail", isbn=book.isbn)
 
    # 今この本を借りている生徒（返却も紛失もしていない貸出）。返却期限が近い順
    today = timezone.localdate()
    current_rentals = list(
        book.rentals.filter(returned_at__isnull=True, is_lost=False)
        .select_related("student__department")
        .order_by("due_date", "pk")
    )
    for rental in current_rentals:
        rental.days_left = (rental.due_date - today).days
        rental.overdue_days = -rental.days_left

    return render(
        request,
        "manager/book_detail.html",
        {"book": book, "tags": _get_tags(book), "current_rentals": current_rentals},
    )


USER_PER_PAGE = 20


def _school_year(today=None):
    """今日が属する年度（4月始まり）。Student.grade と同じ計算。"""
    today = today or timezone.localdate()
    return today.year if today.month >= 4 else today.year - 1


def _int_param(request, name):
    """数字ならその文字列を、それ以外は空文字を返す（テンプレートの selected 判定用に文字列のまま）。"""
    value = request.GET.get(name, "").strip()
    return value if value.isdigit() else ""


@admin_required
def user_list(request):
    # mode: "" = 通常（有効なユーザー） / "inactive" = 無効化されたユーザー
    mode = "inactive" if request.GET.get("mode") == "inactive" else ""
    keyword = request.GET.get("q", "").strip()
    order = "asc" if request.GET.get("order") == "asc" else "desc"
    department = _int_param(request, "department")
    grade = _int_param(request, "grade") if not mode else ""
    enrollment_year = _int_param(request, "enrollment_year") if mode else ""

    school_year = _school_year()

    # モードごとの母集団。絞り込みの選択肢はここから作る
    base = Student.objects.filter(user__is_active=(mode != "inactive"))

    students = base.select_related("department", "user")

    if keyword:
        students = students.filter(
            Q(user__name__icontains=keyword) | Q(student_no__icontains=keyword)
        )
    if department:
        students = students.filter(department_id=department)
    if grade:
        # 学年は保存していないので入学年に変換して絞り込む
        students = students.filter(enrollment_year=school_year - int(grade) + 1)
    if enrollment_year:
        students = students.filter(enrollment_year=enrollment_year)

    students = students.order_by("student_no" if order == "asc" else "-student_no")

    page_obj = Paginator(students, USER_PER_PAGE).get_page(request.GET.get("page"))

    # 選択肢：今のモードに実際にいる生徒の学科・入学年だけを出す
    # （無効ユーザーは削除済みの学科に属していることもあるので is_active では絞らない）
    departments = Department.objects.filter(student__in=base).distinct().order_by("id")
    years = sorted(set(base.values_list("enrollment_year", flat=True)), reverse=True)
    grades = sorted({school_year - y + 1 for y in years if school_year - y + 1 >= 1})

    # ページ送り・並び替えで条件を引き継ぐためのクエリ（空の値は省く）
    params = {
        "mode": mode,
        "q": keyword,
        "department": department,
        "grade": grade,
        "enrollment_year": enrollment_year,
    }
    params = {k: v for k, v in params.items() if v}

    context = {
        "page_obj": page_obj,
        "mode": mode,
        "keyword": keyword,
        "order": order,
        "department": department,
        "grade": grade,
        "enrollment_year": enrollment_year,
        "departments": departments,
        "grades": grades,
        "enrollment_years": years,
        "base_query": urlencode({**params, "order": order}),
        "sort_query": urlencode({**params, "order": "desc" if order == "asc" else "asc"}),
    }
    return render(request, "manager/user_list.html", context)


def _get_student(user_id):
    return get_object_or_404(
        Student.objects.select_related("department", "user"), user_id=user_id
    )


def _render_user_detail(request, student, form):
    rentals = student.rentals.select_related("book").order_by("-checkout_at", "-id")
    graduation_logs = student.graduation_logs.select_related("changed_by")
    # 編集モーダルで学科・入学年を変えたとき、卒業日を一緒にずらすために使う
    course_years = {
        str(pk): years
        for pk, years in form.fields["department"].queryset.values_list("pk", "course_years")
    }
    return render(request, "manager/user_detail.html", {
        "student": student,
        "rentals": rentals,
        "graduation_logs": graduation_logs,
        "form": form,
        "course_years": course_years,
    })


@admin_required
def user_detail(request, user_id):
    student = _get_student(user_id)
    return _render_user_detail(request, student, StudentForm(instance=student))


@admin_required
@require_POST
def user_edit(request, user_id):
    """生徒情報（卒業日を含む）の編集。入力エラーのときは編集モーダルを開いた状態で詳細画面を出し直す。
    卒業日が変わったときは変更履歴を残す。"""
    # 検証で書き換わった値が画面に出ないよう、フォームには表示用とは別のインスタンスを渡す
    original = _get_student(user_id)
    form = StudentForm(request.POST, instance=_get_student(user_id))
    if not form.is_valid():
        return _render_user_detail(request, original, form)

    student = form.save(commit=False)
    student.graduation_on = form.cleaned_data["graduation_on"]
    # 変わった項目だけ保存する（同時に行われた無効化などを上書きしない）
    fields = {
        name for name in ("student_no", "department", "enrollment_year", "graduation_on")
        if getattr(student, name) != getattr(original, name)
    }
    # 氏名は User に保存する
    name = form.cleaned_data["name"]
    name_changed = name != original.user.name
    if not fields and not name_changed:
        messages.info(request, "変更はありません。")
        return redirect("manager:user_detail", user_id=user_id)

    with transaction.atomic():
        if fields:
            student.save(update_fields=sorted(fields))
        if name_changed:
            student.user.name = name
            student.user.save(update_fields=["name"])
        if student.graduation_date != original.graduation_date:
            GraduationDateLog.objects.create(
                student=student,
                changed_by=request.user,
                graduation_before=original.graduation_date,
                graduation_after=student.graduation_date,
            )
    messages.success(request, f"{student.user.name} さんの情報を更新しました。")
    return redirect("manager:user_detail", user_id=user_id)



DEPT_YEARS_MIN = 1
DEPT_YEARS_MAX = 6
# 在籍中の生徒＝アカウントが有効な生徒
ACTIVE_STUDENTS = Count("student", filter=Q(student__user__is_active=True))


def _parse_years(raw):
    try:
        years = int(raw)
    except (TypeError, ValueError):
        return None
    return years if DEPT_YEARS_MIN <= years <= DEPT_YEARS_MAX else None


def _save_departments(post):
    """学科の更新・削除・追加をまとめて検証する。
    エラーがなければ保存して (エラーなし, 復元した学科名) を、あれば (エラー, []) を返す。"""
    errors = []
    name_max = Department._meta.get_field("name").max_length
    delete_ids = set(post.getlist("delete_ids"))

    def check_name(name, label):
        if not name:
            errors.append(f"{label}: 学科名を入力してください。")
        elif len(name) > name_max:
            errors.append(f"{label}: 学科名は{name_max}文字以内にしてください。")

    def years_error(label):
        errors.append(f"{label}: 年数は{DEPT_YEARS_MIN}〜{DEPT_YEARS_MAX}の数字にしてください。")

    # 既存の学科
    submitted = {
        str(d.pk): d
        for d in Department.objects.filter(
            pk__in=post.getlist("department_ids"), is_active=True
        ).annotate(active_students=ACTIVE_STUDENTS)
    }
    to_delete, to_update = [], []
    for dept_id, dept in submitted.items():
        if dept_id in delete_ids:
            if dept.active_students:
                errors.append(
                    f"「{dept.name}」には在籍中の生徒が{dept.active_students}人いるため削除できません。"
                )
            to_delete.append(dept)
            continue
        name = post.get(f"name_{dept_id}", dept.name).strip()
        years = _parse_years(post.get(f"course_years_{dept_id}", dept.course_years))
        check_name(name, f"「{dept.name}」")
        if years is None:
            years_error(f"「{dept.name}」")
        to_update.append((dept, name, years))

    # 新しい学科（学科名も年数も空の行は無視する）
    to_create = []
    for n, (name, raw_years) in enumerate(
        zip(post.getlist("new_name"), post.getlist("new_course_years")), start=1
    ):
        name = name.strip()
        if not name and not raw_years:
            continue
        label = f"追加{n}行目"
        years = _parse_years(raw_years)
        check_name(name, label)
        if years is None:
            years_error(label)
        to_create.append((name, years))

    # 学科名の重複チェック
    kept_names = [name for _, name, _ in to_update] + [name for name, _ in to_create]
    for name in {n for n in kept_names if kept_names.count(n) > 1}:
        errors.append(f"「{name}」が複数あります。学科名は重複できません。")
    others = Department.objects.filter(name__in=kept_names).exclude(
        pk__in=[d.pk for d in to_delete] + [d.pk for d, _, _ in to_update]
    )
    inactive = {d.name: d for d in others if not d.is_active}
    for d in others:
        if d.is_active:
            errors.append(f"「{d.name}」はすでに登録されています。")
    for dept, name, _ in to_update:
        if name != dept.name and name in inactive:
            errors.append(
                f"「{name}」は削除済みの学科です。「無効学科」の一覧から復活できます。"
            )

    if errors:
        return errors, []

    restored = []
    with transaction.atomic():
        for dept in to_delete:
            dept.is_active = False   # 論理削除
            dept.save(update_fields=["is_active"])
        for dept, name, years in to_update:
            dept.name, dept.course_years = name, years
            dept.save(update_fields=["name", "course_years"])
        for name, years in to_create:
            old = inactive.get(name)
            if old:
                # 削除済みの同名学科があれば、新しく作らずに復元する（生徒との紐づけも戻る）
                old.is_active, old.course_years = True, years
                old.save(update_fields=["is_active", "course_years"])
                restored.append(name)
            else:
                Department.objects.create(name=name, course_years=years)
    return [], restored


@admin_required
def department_list(request):
    if request.method == "POST":
        try:
            errors, restored = _save_departments(request.POST)
        except IntegrityError:
            # 学科名の入れ替えなどで一時的に重複した場合
            errors, restored = ["学科名が重複したため保存できませんでした。"], []
        if errors:
            for e in errors:
                messages.error(request, e)
            messages.error(request, "変更は保存されていません。")
        else:
            messages.success(request, "学科を保存しました。")
            for name in restored:
                messages.info(request, f"削除済みだった「{name}」を復元しました。")
        return redirect("manager:department_list")

    # mode: "" = 通常（有効な学科） / "inactive" = 無効化された学科
    mode = "inactive" if request.GET.get("mode") == "inactive" else ""
    departments = (
        Department.objects.filter(is_active=(mode != "inactive"))
        .annotate(active_students=ACTIVE_STUDENTS)
        .order_by("id")
    )
    return render(request, "manager/department_list.html", {
        "departments": departments,
        "mode": mode,
    })


SOON_DAYS = 3  # 返却日まで何日以内を「期限間近」とするか（運用に合わせて変更）
LOAN_STATUSES = ("overdue", "soon", "ok")


@admin_required
def rental_list(request):
    order = request.GET.get("order", "desc")
    if order not in ("asc", "desc"):
        order = "desc"

    status = request.GET.get("status", "")
    if status not in LOAN_STATUSES:
        status = ""

    today = timezone.localdate()
    soon_limit = today + timedelta(days=SOON_DAYS)

    rentals = (
        Rental.objects.filter(returned_at__isnull=True, is_lost=False)  # 貸出中のみ
        .select_related("student", "book")
    )

    if status == "overdue":
        rentals = rentals.filter(due_date__lt=today)
    elif status == "soon":
        rentals = rentals.filter(due_date__gte=today, due_date__lte=soon_limit)
    elif status == "ok":
        rentals = rentals.filter(due_date__gt=soon_limit)

    if order == "asc":
        rentals = rentals.order_by("checkout_at", "id")
    else:
        rentals = rentals.order_by("-checkout_at", "-id")

    paginator = Paginator(rentals, 20)
    page_obj = paginator.get_page(request.GET.get("page"))

    # テンプレートが使う項目名（loaned_on / due_on / status）に合わせて付ける
    for r in page_obj:
        r.loaned_on = r.checkout_on
        r.due_on = r.due_date
        if r.due_date < today:
            r.status = "overdue"
        elif r.due_date <= soon_limit:
            r.status = "soon"
        else:
            r.status = "ok"

    return render(request, "manager/rental_list.html", {
        "page_obj": page_obj,
        "paginator": paginator,
        "order": order,
        "status": status,
    })



@admin_required
def _from_notice(request, rental_id):
    """通知詳細から開いたときの、その通知と通知一覧の戻り先。通知詳細へ戻るリンクに使う。
    GET（リンク）でも POST（貸出詳細のフォーム）でも受け取る。関係ない通知なら None。"""
    data = request.POST if request.method == "POST" else request.GET
    notice_id = data.get("notice", "")
    if not notice_id.isdigit():
        return None, ""
    notice = AdminNotice.objects.filter(pk=notice_id, rental_id=rental_id).first()
    if notice is None:
        return None, ""
    notice_next = data.get("notice_next", "")
    if not notice_next.startswith("/manager/notices/"):
        notice_next = ""
    return notice, notice_next


def _notice_back_query(notice, notice_next):
    """貸出詳細の URL に付ける「通知詳細から来た」印。"""
    if notice is None:
        return ""
    params = {"notice": notice.pk}
    if notice_next:
        params["notice_next"] = notice_next
    return "?" + urlencode(params)


def _back_to_rental(request, rental_id):
    """貸出詳細へ戻す。通知詳細から来ていれば、その印も付けたままにする。"""
    notice, notice_next = _from_notice(request, rental_id)
    return redirect(reverse("manager:rental_detail", args=[rental_id]) + _notice_back_query(notice, notice_next))


def rental_detail(request, rental_id):
    """貸出1件の詳細（見るだけ）。返却済み・紛失の貸出も開ける。"""
    rental = get_object_or_404(
        Rental.objects.select_related("book", "student__user", "student__department", "admin_user"),
        pk=rental_id,
    )

    # 状態（貸出状況一覧と同じ基準）
    today = timezone.localdate()
    days_left = (rental.due_date - today).days  # 返却期限まであと何日（過ぎていればマイナス）
    if rental.is_lost:
        status, status_label = "lost", "紛失"
    elif rental.returned_at:
        status, status_label = "returned", "返却済み"
    elif days_left < 0:
        status, status_label = "overdue", f"期限切れ（{-days_left}日超過）"
    elif days_left <= SOON_DAYS:
        status, status_label = "soon", "期限間近（今日まで）" if days_left == 0 else f"期限間近（あと{days_left}日）"
    else:
        status, status_label = "ok", f"貸出中（あと{days_left}日）"

    # 通知詳細から開いたときは「通知詳細に戻る」を出す
    from_notice, notice_next = _from_notice(request, rental.pk)
    notice_back_url = ""
    if from_notice:
        notice_back_url = reverse("manager:notice_detail", args=[from_notice.pk])
        if notice_next:
            notice_back_url += "?" + urlencode({"next": notice_next})

    return render(request, "manager/rental_detail.html", {
        "rental": rental,
        "from_notice": from_notice,
        "notice_next": notice_next,
        "notice_back_url": notice_back_url,
        "book": rental.book,
        "student": rental.student,
        "status": status,
        "status_label": status_label,
        "reason_max_length": RENTAL_REASON_MAX_LENGTH,
        # 通知
        "notice_presets": _notice_presets(rental, today) if rental.is_lending else [],
        "notice_max_length": NOTICE_TEXT_MAX_LENGTH,
        "notices": rental.notices.select_related("notice_class", "admin_user").order_by("-sent_at", "-id"),
        "slack_ready": slack.is_configured() and bool(rental.student.user.slack_id),
        "slack_configured": slack.is_configured(),
    })


NOTICE_TEXT_MAX_LENGTH = 1000
# 貸出詳細の通知フォームで選べる文面（通知種別のコード）。上から順に並ぶ
NOTICE_PRESET_CODES = [NoticeClass.Code.MANUAL, NoticeClass.Code.DUE_SOON, NoticeClass.Code.OVERDUE]


def _notice_presets(rental, today):
    """通知フォームの「文面のひな形」。通知種別の通知文に、この貸出の値を入れたもの。"""
    classes = {nc.code: nc for nc in NoticeClass.objects.filter(code__in=NOTICE_PRESET_CODES)}
    days_left = (rental.due_date - today).days
    presets = []
    for code in NOTICE_PRESET_CODES:
        nc = classes.get(code)
        if nc is None:
            continue
        # {days} は期限超過なら「過ぎた日数」、それ以外は「残りの日数」（自動通知と同じ）
        days = -days_left if code == NoticeClass.Code.OVERDUE else days_left
        text = render_notice_text(
            nc, name=rental.student.user.name, title=rental.book.title,
            due_date=f"{rental.due_date:%Y/%m/%d}", days=days,
        )
        presets.append({"id": nc.id, "name": nc.name, "text": text})
    return presets


@admin_required
@require_POST
def rental_send_notice(request, rental_id):
    """管理者が書いた本文を、借りている生徒に Slack の DM で送り、送信履歴（Notice）に残す。"""
    rental = get_object_or_404(Rental.objects.select_related("student", "book"), pk=rental_id)
    back = _back_to_rental(request, rental_id)

    text = request.POST.get("text", "").strip()
    if not text:
        messages.error(request, "通知の本文を入力してください。")
        return back
    if len(text) > NOTICE_TEXT_MAX_LENGTH:
        messages.error(request, f"通知の本文は{NOTICE_TEXT_MAX_LENGTH}文字以内で入力してください。")
        return back
    if not rental.is_lending:
        messages.error(request, "この貸出はすでに返却済みか紛失になっているため、通知は送れません。")
        return back
    if not slack.is_configured():
        messages.error(request, "Slack の設定（SLACK_BOT_TOKEN）がないため、通知を送れません。")
        return back
    if not rental.student.user.slack_id:
        messages.error(request, f"{rental.student.user.name} さんは Slack ID が未登録のため、通知を送れません。")
        return back

    # 選んだひな形の種別で記録する（自由入力や想定外の値なら「個別通知」）
    class_id = request.POST.get("notice_class", "")
    notice_class = None
    if class_id.isdigit():
        notice_class = NoticeClass.objects.filter(pk=class_id, code__in=NOTICE_PRESET_CODES).first()
    notice_class = notice_class or NoticeClass.objects.filter(code=NoticeClass.Code.MANUAL).first()
    if notice_class is None:
        messages.error(request, "通知種別「個別通知」がありません。python manage.py migrate を実行してください。")
        return back

    try:
        slack.send_dm(rental.student.user.slack_id, text)
        success = True
    except slack.SlackError:
        success = False

    Notice.objects.create(
        student=rental.student, notice_class=notice_class, rental=rental,
        is_success=success, text=text, admin_user=request.user,
    )
    if success:
        messages.success(request, f"{rental.student.user.name} さんに Slack で通知を送りました。")
    else:
        messages.error(request, "Slack への送信に失敗しました。時間をおいてもう一度お試しください（履歴には失敗として残ります）。")
    return back


RENTAL_REASON_MAX_LENGTH = 500


def _get_rental_reason(request, rental_id):
    """POSTされた理由を取り出す。空や長すぎるときはエラーを出して None を返す。"""
    reason = request.POST.get("reason", "").strip()
    if not reason:
        messages.error(request, "理由を入力してください。")
        return None
    if len(reason) > RENTAL_REASON_MAX_LENGTH:
        messages.error(request, f"理由は{RENTAL_REASON_MAX_LENGTH}文字以内で入力してください。")
        return None
    return reason


@admin_required
@require_POST
def rental_force_return(request, rental_id):
    """管理者による強制返却。返却日時を今にして、理由と処理した管理者を記録する。"""
    reason = _get_rental_reason(request, rental_id)
    if reason is None:
        return _back_to_rental(request, rental_id)

    with transaction.atomic():
        rental = get_object_or_404(Rental.objects.select_for_update(), pk=rental_id)
        if not rental.is_lending:
            messages.error(request, "この貸出はすでに返却済みか紛失になっています。")
            return _back_to_rental(request, rental_id)

        now = timezone.now()
        # 貸出日時より前は入れられない（日時を後から直したデータなど）ので、そのときは貸出日時にする
        rental.returned_at = max(now, rental.checkout_at)
        rental.admin_reason = reason
        rental.admin_user = request.user
        rental.admin_processed_at = now
        rental.save(update_fields=["returned_at", "admin_reason", "admin_user", "admin_processed_at"])

        # 通知一覧に、普通の「返却」とは別の「強制返却」として出す
        notice_class = NoticeClass.objects.filter(code=NoticeClass.Code.FORCE_RETURN).first()
        if notice_class:
            AdminNotice.objects.get_or_create(
                notice_class=notice_class, rental=rental, defaults={"student_id": rental.student_id}
            )

    messages.success(request, "強制返却しました。")
    return _back_to_rental(request, rental_id)


@admin_required
@require_POST
def rental_mark_lost(request, rental_id):
    """紛失にする。その本の冊数を1冊減らし、理由と処理した管理者を記録する。"""
    reason = _get_rental_reason(request, rental_id)
    if reason is None:
        return _back_to_rental(request, rental_id)

    with transaction.atomic():
        rental = get_object_or_404(Rental.objects.select_for_update(), pk=rental_id)
        if not rental.is_lending:
            messages.error(request, "この貸出はすでに返却済みか紛失になっています。")
            return _back_to_rental(request, rental_id)

        rental.is_lost = True
        rental.admin_reason = reason
        rental.admin_user = request.user
        rental.admin_processed_at = timezone.now()
        rental.save(update_fields=["is_lost", "admin_reason", "admin_user", "admin_processed_at"])

        # 紛失した1冊は蔵書から減らす（0冊より少なくはしない）
        Book.objects.filter(pk=rental.book_id, total_copies__gt=0).update(total_copies=F("total_copies") - 1)

    messages.success(request, "紛失にしました。蔵書の冊数を1冊減らしました。")
    return _back_to_rental(request, rental_id)


REPORT_FILTERS = ("unseen", "seen")


@admin_required
def report_list(request):
    """生徒からの口コミの通報一覧。未確認（is_seen=False）を上に出す。"""
    status = request.GET.get("status", "")
    if status not in REPORT_FILTERS:
        status = ""  # 想定外の値は「すべて」に戻す

    reports = Report.objects.select_related(
        "student", "review__book", "review__student", "review__admin_user", "report_class"
    )
    unseen_count = reports.filter(is_seen=False).count()

    if status == "unseen":
        reports = reports.filter(is_seen=False)
    elif status == "seen":
        reports = reports.filter(is_seen=True)

    reports = reports.order_by("is_seen", "-reported_at", "-id")

    paginator = Paginator(reports, 20)  # 1ページ20件
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(request, "manager/report_list.html", {
        "page_obj": page_obj,
        "status": status,
        "unseen_count": unseen_count,
    })


@admin_required
def report_detail(request, report_id):
    """通報の詳細。既読・未読は画面のボタンで切り替える（開いただけでは変えない）。"""
    report = get_object_or_404(
        Report.objects.select_related(
            "student__department",
            "review__book",
            "review__student__department",
            "review__admin_user",
            "report_class",
        ),
        pk=report_id,
    )

    return render(request, "manager/report_detail.html", {
        "report": report,
        "review": report.review,
        "star_range": range(1, 6),
    })


@admin_required
@require_POST
def report_set_seen(request, report_id):
    """通報の既読・未読を切り替える（seen=1 で既読、seen=0 で未読）。"""
    report = get_object_or_404(Report, pk=report_id)
    report.is_seen = request.POST.get("seen") == "1"
    report.save(update_fields=["is_seen"])

    messages.success(request, "既読にしました。" if report.is_seen else "未読に戻しました。")
    return redirect("manager:report_detail", report_id=report_id)


@admin_required
def notice_list(request):
    qs = AdminNotice.objects.select_related("notice_class", "student", "rental__book", "admin_user")

    # 絞り込み条件を取り出す
    only_rental = request.GET.get("filter") == "rental"
    only_return = request.GET.get("filter") == "return"
    only_unread = request.GET.get("unread") == "1"
    date_from = request.GET.get("from", "").strip()
    date_to = request.GET.get("to", "").strip()

    if only_rental:
        # 以前は名前に「貸出」を含む種別で絞っていた（貸出・4か月貸出中）。名前を変えても同じになるようコードで絞る
        qs = qs.filter(notice_class__code__in=[NoticeClass.Code.LEND, NoticeClass.Code.LONG_LOAN])
    if only_return:
            qs = qs.filter(notice_class__code__in=[NoticeClass.Code.RETURN, NoticeClass.Code.FORCE_RETURN])
    if only_unread:
        qs = qs.filter(is_seen=False)
    
    # 日付は YYYY-MM-DD の形だけ受け付ける（不正な値は無視）
    if date_from:
        try:
            qs = qs.filter(created_at__date__gte=date.fromisoformat(date_from))
        except ValueError:
            date_from = ""
    if date_to:
        try:
            qs = qs.filter(created_at__date__lte=date.fromisoformat(date_to))
        except ValueError:
            date_to = ""

    # 並び替え（新着順 / 古い順）
    order = request.GET.get("order", "new")
    if order != "old":
        order = "new"
    qs = qs.order_by("created_at" if order == "old" else "-created_at")

    page_obj = Paginator(qs, PER_PAGE).get_page(request.GET.get("page"))

    # ページ送りで引き継ぐ条件（order と page 以外）
    params = {}
    if only_rental:
        params["filter"] = "rental"
    elif only_return:
        params["filter"] = "return"
    if only_unread:
        params["unread"] = "1"
    if date_from:
        params["from"] = date_from
    if date_to:
        params["to"] = date_to

    def query(**changes):
        p = {**params, "order": order, **changes}
        p = {k: v for k, v in p.items() if v is not None}
        return urlencode(p)
    
    overdue_rentals = (
    Rental.objects.filter(
        returned_at__isnull=True, is_lost=False,
        due_date__lt=timezone.localdate(),
    )
    .select_related("student", "book")
    .order_by("due_date")
)

    return render(request, "manager/notice_list.html", {
        "page_obj": page_obj,
        "overdue_rentals": overdue_rentals,
        "only_rental": only_rental,
        "only_return": only_return,
        "only_unread": only_unread,
        "date_from": date_from,
        "date_to": date_to,
        "order": order,
        "q_refresh": query(page=page_obj.number),
        "q_prev": query(page=page_obj.previous_page_number()) if page_obj.has_previous() else "",
        "q_next": query(page=page_obj.next_page_number()) if page_obj.has_next() else "",
        "q_unread": query(unread=None if only_unread else "1"),
        "q_rental": query(filter=None if only_rental else "rental"),
        "q_return": query(filter=None if only_return else "return"),
        "q_order": query(order="new" if order == "old" else "old"),
    })

@admin_required
def notice_detail(request, notice_id):
    """通知の詳細。強制返却なら理由と処理した管理者もここで見せる（一覧には出さない）。開いたら既読にする。"""
    notice = get_object_or_404(
        AdminNotice.objects.select_related(
            "notice_class", "student__department", "rental__book", "rental__admin_user"
        ),
        pk=notice_id,
    )
    if not notice.is_seen:
        notice.is_seen = True
        notice.save(update_fields=["is_seen"])

    # 「一覧に戻る」で、絞り込みやページをそのまま戻す
    back_url = request.GET.get("next", "")
    if not back_url.startswith("/manager/notices/"):
        back_url = reverse("manager:notice_list")

    return render(request, "manager/notice_detail.html", {
        "notice": notice,
        "rental": notice.rental,
        "is_force_return": notice.notice_class.code == NoticeClass.Code.FORCE_RETURN,
        "back_url": back_url,
    })


@admin_required
@require_POST
def notice_mark_seen(request, notice_id):
    AdminNotice.objects.filter(pk=notice_id).update(is_seen=True)
    next_url = request.POST.get("next", "")
    if not next_url.startswith("/manager/notices/"):
        next_url = "/manager/notices/"
    return redirect(next_url)


def _format_notice_date(d):
    """NoticeDate を「2/1〜3/31 1日ごと」のような表示用の文字列にする。"""
    start = f"{d.notice_month}/{d.notice_day}"
    if d.interval_days is None:
        return start
    return f"{start}〜{d.end_month}/{d.end_day} {d.interval_days}日ごと"


@admin_required
def regular_notice_list(request):
    """通知種別（NoticeClass）の一覧。日付で送る定期通知と、それ以外の通知に分けて表示する。"""
    notice_classes = NoticeClass.objects.for_students().prefetch_related("dates").order_by("pk")

    # 送り先（target）が入っているものは NoticeDate の日に送る定期通知（卒業前の返却など）。
    # 空のものは返却期限前・貸出PCでの返却直後など、日付ではなく出来事をきっかけに送る通知
    scheduled_rows, event_rows = [], []
    for nc in notice_classes:
        dates = sorted(nc.dates.all(), key=lambda d: (d.notice_month, d.notice_day))
        row = {
            "notice_class": nc,
            "dates": [_format_notice_date(d) for d in dates],
        }
        (scheduled_rows if nc.target else event_rows).append(row)

    return render(request, "manager/regular_notice_list.html", {
        "rows": scheduled_rows + event_rows,
        "sections": [
            {
                "key": "scheduled", "title": "日付が決まっている通知", "icon": "bi-calendar3",
                "description": "設定した通知日に、送り先の生徒へまとめて送る定期通知です。",
                "empty": "日付が決まっている通知はありません。",
                "rows": scheduled_rows,
            },
            {
                "key": "event", "title": "日付が決まっていない通知", "icon": "bi-lightning-charge",
                "description": "返却期限が近づいたときや本を返却したときなど、出来事をきっかけに送る通知です。",
                "empty": "日付が決まっていない通知はありません。",
                "rows": event_rows,
            },
        ],
    })


@admin_required
def regular_notice_add(request):
    """通知種別を新しく作る。編集画面（regular_notice_detail.html）を作成用に使い回す。"""
    notice_class = NoticeClass()

    if request.method == "POST":
        form = NoticeClassForm(request.POST, instance=notice_class)
        # form.is_valid() で notice_class.target が入ってから、通知日のチェックをする
        form_valid = form.is_valid()
        formset = NoticeDateFormSet(request.POST, instance=notice_class, prefix="dates")
        if form_valid and formset.is_valid():
            try:
                with transaction.atomic():
                    form.save()
                    formset.instance = notice_class
                    formset.save()
            except IntegrityError:
                notice_class.pk = None  # ロールバックしたので未保存に戻す
                messages.error(request, "同じ開始日の通知日が重複しています。通知種別は作成されていません。")
            else:
                messages.success(request, f"通知種別「{notice_class.name}」を作成しました。")
                return redirect("manager:regular_notice_detail", class_id=notice_class.pk)
        else:
            messages.error(request, "入力内容にエラーがあります。通知種別は作成されていません。")
    else:
        form = NoticeClassForm(instance=notice_class)
        formset = NoticeDateFormSet(instance=notice_class, prefix="dates")

    return render(request, "manager/regular_notice_detail.html", {
        "notice_class": notice_class,
        "placeholders": placeholders_for(notice_class),
        "form": form,
        "formset": formset,
        "is_new": True,
    })


@admin_required
def regular_notice_detail(request, class_id):
    """通知種別（NoticeClass）と、その通知日（NoticeDate）をまとめて編集する。"""
    notice_class = get_object_or_404(NoticeClass.objects.for_students(), pk=class_id)
    date_qs = notice_class.dates.order_by("notice_month", "notice_day")

    if request.method == "POST":
        form = NoticeClassForm(request.POST, instance=notice_class)
        # form.is_valid() で notice_class.target が新しい値になってから、通知日のチェックをする
        form_valid = form.is_valid()
        formset = NoticeDateFormSet(request.POST, instance=notice_class, queryset=date_qs, prefix="dates")
        if form_valid and formset.is_valid():
            try:
                with transaction.atomic():
                    form.save()
                    formset.save()
            except IntegrityError:
                messages.error(request, "同じ開始日の通知日が重複しています。変更は保存されていません。")
            else:
                messages.success(request, f"「{notice_class.name}」を保存しました。")
                return redirect("manager:regular_notice_detail", class_id=notice_class.pk)
        else:
            messages.error(request, "入力内容にエラーがあります。変更は保存されていません。")
    else:
        form = NoticeClassForm(instance=notice_class)
        formset = NoticeDateFormSet(instance=notice_class, queryset=date_qs, prefix="dates")

    return render(request, "manager/regular_notice_detail.html", {
        "notice_class": notice_class,
        "placeholders": placeholders_for(notice_class),
        "form": form,
        "formset": formset,
        # 削除ボタンを出すかの判定用（削除できるのは code が空で、送信履歴もない種別だけ）
        "has_history": notice_class.notices.exists() or notice_class.admin_notices.exists(),
    })


@admin_required
@require_POST
def regular_notice_toggle(request, class_id):
    """一覧のスイッチから、日付が決まっている通知（送り先あり）の ON・OFF を切り替える。"""
    notice_class = get_object_or_404(NoticeClass.objects.for_students(), pk=class_id)
    if not notice_class.target:
        messages.error(request, f"「{notice_class.name}」は日付が決まっていない通知のため、ON・OFF は切り替えられません。")
        return redirect("manager:regular_notice_list")

    # 画面の表示と DB がずれていても意図どおりになるよう、反転ではなく送られてきた値にする
    notice_class.is_enabled = request.POST.get("is_enabled") == "1"
    notice_class.save(update_fields=["is_enabled"])
    if notice_class.is_enabled:
        messages.success(request, f"「{notice_class.name}」を ON にしました。次の通知日から送ります。")
    else:
        messages.success(request, f"「{notice_class.name}」を OFF にしました。ON に戻すまで送りません。")
    return redirect("manager:regular_notice_list")


@admin_required
@require_POST
def regular_notice_delete(request, class_id):
    """管理者が画面から追加した通知種別（code が空）だけを削除する。通知日も一緒に消える。"""
    notice_class = get_object_or_404(NoticeClass.objects.for_students(), pk=class_id)
    detail_url = redirect("manager:regular_notice_detail", class_id=notice_class.pk)

    if notice_class.code:
        messages.error(request, f"「{notice_class.name}」はシステムが使う通知種別のため削除できません。")
        return detail_url
    # 送信履歴（Notice / AdminNotice）は PROTECT なので、履歴が残っている種別は消せない
    if notice_class.notices.exists() or notice_class.admin_notices.exists():
        messages.error(
            request,
            f"「{notice_class.name}」は送信履歴があるため削除できません。"
            "定期通知の送信を止めたい場合は、OFF にしてください。",
        )
        return detail_url

    name = notice_class.name
    notice_class.delete()
    messages.success(request, f"通知種別「{name}」を削除しました。")
    return redirect("manager:regular_notice_list")


@admin_required
@require_POST
def user_deactivate(request, user_id):
    """手動の無効化。User.is_active を False にする（論理削除）。"""
    student = get_object_or_404(Student.objects.select_related("user"), user_id=user_id)
    user = student.user

    if not user.is_active:
        messages.info(request, f"{student.user.name} さんはすでに無効化されています。")
        return redirect("manager:user_detail", user_id=user_id)

    user.is_active = False
    user.save(update_fields=["is_active"])

    lending = student.rentals.filter(returned_at__isnull=True, is_lost=False).count()
    if lending:
        messages.warning(
            request,
            f"{student.user.name} さんを無効化しました。未返却の本が {lending} 冊あります。",
        )
    else:
        messages.success(request, f"{student.user.name} さんを無効化しました。")
    return redirect("manager:user_detail", user_id=user_id)


@admin_required
@require_POST
def user_reactivate(request, user_id):
    """無効化の取り消し。User.is_active を True に戻す。"""
    student = get_object_or_404(
        Student.objects.select_related("user", "department"), user_id=user_id
    )
    user = student.user

    if user.is_active:
        messages.info(request, f"{student.user.name} さんは無効化されていません。")
        return redirect("manager:user_detail", user_id=user_id)

    user.is_active = True
    user.save(update_fields=["is_active"])

    # 卒業日を過ぎていても戻せるようにする（有効に戻さないと卒業日を変更できないため）
    if student.graduation_date < timezone.localdate():
        messages.warning(
            request,
            f"{student.user.name} さんの無効化を取り消しました。"
            f"卒業日（{student.graduation_date:%Y/%m/%d}）を過ぎているため、卒業日を変更しないと次回の自動処理で再び無効化されます。",
        )
    else:
        messages.success(request, f"{student.user.name} さんの無効化を取り消しました。")
    return redirect("manager:user_detail", user_id=user_id)


@admin_required
@require_POST
def department_reactivate(request, department_id):
    """無効化された学科の復活。Department.is_active を True に戻す。"""
    dept = get_object_or_404(Department, pk=department_id)

    if dept.is_active:
        messages.info(request, f"「{dept.name}」は無効化されていません。")
    else:
        dept.is_active = True
        dept.save(update_fields=["is_active"])
        messages.success(request, f"「{dept.name}」を復活しました。")
    # 続けて復活できるように、無効学科の一覧へ戻る
    return redirect(f"{reverse('manager:department_list')}?mode=inactive")


@admin_required
@require_POST
def report_delete_review(request, report_id):
    """通報された口コミを削除する（Review は消さずに無効化）。同じ口コミへの通報はすべて既読にする。"""
    report = get_object_or_404(Report.objects.select_related("review"), pk=report_id)
    review = report.review

    with transaction.atomic():
        if review.is_active:
            review.is_active = False
            review.save(update_fields=["is_active", "updated_at"])
        Report.objects.filter(review=review, is_seen=False).update(is_seen=True)

    messages.success(request, "口コミを削除しました。")
    return redirect("manager:report_detail", report_id=report_id)

MAX_LOANS_RANGE = (1, MAX_LOANS_UPPER)  # 同時に借りられる冊数として設定できる範囲
DUE_SOON_DAYS_RANGE = (1, 30)   # 返却期限の何日前に通知するかとして設定できる範囲

@admin_required
def site_setting(request):
    """システム設定（同時に借りられる冊数、本のタグにする口コミ件数、貸借PCのログアウトのショートカットキー）。
    設定ごとに別のフォームにしていて、送られてきた section の設定だけを保存する。"""
    setting = SiteSetting.load()
    field = SiteSetting._meta.get_field("book_tag_review_threshold")
    min_value, max_value = 1, 100
    loans_min, loans_max = MAX_LOANS_RANGE
    due_soon_min, due_soon_max = DUE_SOON_DAYS_RANGE

    if request.method == "POST" and request.POST.get("section") == "loan":
        raw = request.POST.get("max_loans", "").strip()
        value = int(raw) if raw.isdigit() else None
        if value is None or not loans_min <= value <= loans_max:
            messages.error(request, f"同時に借りられる冊数は{loans_min}〜{loans_max}の整数で入力してください。")
        else:
            setting.max_loans = value
            setting.save()
            messages.success(request, f"同時に借りられる冊数を{value}冊にしました。")
        return redirect("manager:site_setting")

    if request.method == "POST" and request.POST.get("section") == "lender_shortcut":
        if "reset" in request.POST:
            raw = DEFAULT_LENDER_LOGOUT_SHORTCUT
        else:
            raw = request.POST.get("lender_logout_shortcut", "")
        try:
            value = normalize_shortcut(raw)
        except ValidationError as e:
            messages.error(request, e.messages[0])
        else:
            old_value = setting.lender_logout_shortcut
            if value == old_value:
                messages.info(request, f"貸借PCのログアウトのショートカットキーは {value} のままです。")
                return redirect("manager:site_setting")
            with transaction.atomic():
                setting.lender_logout_shortcut = value
                setting.save()
                # 管理者全員が気づけるよう、通知一覧に出す（貸借PCからログアウトできなくなるのを防ぐ）
                # 種別は library/seeds.py が migrate のたびに用意する（消されていたときだけここで作る）
                notice_class, _ = NoticeClass.objects.get_or_create(
                    code=NoticeClass.Code.SHORTCUT_CHANGE,
                    defaults=next(d for d in NOTICE_CLASSES if d["code"] == NoticeClass.Code.SHORTCUT_CHANGE),
                )
                AdminNotice.objects.create(
                    notice_class=notice_class,
                    detail=f"{old_value} → {value}",
                    admin_user=request.user,
                )
            messages.success(request, f"貸借PCのログアウトのショートカットキーを {value} にしました。")
        return redirect("manager:site_setting")

    if request.method == "POST" and request.POST.get("section") == "due_soon":
        raw = request.POST.get("due_soon_days", "").strip()
        value = int(raw) if raw.isdecimal() else None
        if value is None or not due_soon_min <= value <= due_soon_max:
            messages.error(request, f"通知の送信日は{due_soon_min}〜{due_soon_max}の整数で入力してください。")
        else:
            setting.due_soon_days = value
            setting.save()
            messages.success(request, f"返却期限の{value}日前に通知するようにしました。")
        return redirect("manager:site_setting")

    if request.method == "POST":
        raw = request.POST.get("book_tag_review_threshold", "").strip()
        try:
            value = int(raw)
        except ValueError:
            value = None
        if value is None or not min_value <= value <= max_value:
            messages.error(request, f"口コミ件数は{min_value}〜{max_value}の整数で入力してください。")
        else:
            setting.book_tag_review_threshold = value
            setting.save()
            messages.success(request, "設定を保存しました。")
        return redirect("manager:site_setting")

    return render(request, "manager/site_setting.html", {
        "setting": setting,
        "help_text": field.help_text,
        "min_value": min_value,
        "max_value": max_value,
        "loans_min": loans_min,
        "loans_max": loans_max,
        "loans_help_text": SiteSetting._meta.get_field("max_loans").help_text,
        "due_soon_min": due_soon_min,
        "due_soon_max": due_soon_max,
        "due_soon_help_text": SiteSetting._meta.get_field("due_soon_days").help_text,
        "default_shortcut": DEFAULT_LENDER_LOGOUT_SHORTCUT,
        "shortcut_help_text": SiteSetting._meta.get_field("lender_logout_shortcut").help_text,
    })

@admin_required
def admin_list(request):
    """管理者アカウントの一覧。有効・無効の切り替えと、メールアドレスでの検索ができる。"""
    User = get_user_model()

    # mode: "" = 通常（有効な管理者） / "inactive" = 無効化された管理者
    mode = "inactive" if request.GET.get("mode") == "inactive" else ""
    keyword = request.GET.get("q", "").strip()

    # 管理者だけを出す（生徒・貸借PCは含めない）
    accounts = User.objects.filter(role=User.Role.ADMIN, is_active=(mode != "inactive"))
    if keyword:
        accounts = accounts.filter(Q(email__icontains=keyword) | Q(name__icontains=keyword))
    accounts = accounts.order_by("-created_at", "-id")

    page_obj = Paginator(accounts, USER_PER_PAGE).get_page(request.GET.get("page"))

    # ページ送りで条件を引き継ぐためのクエリ（空の値は省く）
    params = {"mode": mode, "q": keyword}
    params = {k: v for k, v in params.items() if v}

    return render(request, "manager/admin_list.html", {
        "page_obj": page_obj,
        "mode": mode,
        "keyword": keyword,
        "base_query": urlencode(params),
    })


def _get_admin_account(user_id):
    """管理者アカウント（生徒・貸借PCは除く）。無効化されたものも含む。"""
    return get_object_or_404(User, pk=user_id, role=User.Role.ADMIN)


@admin_required
def admin_detail(request, user_id):
    """管理者アカウントの詳細。ここから無効化・無効化の取り消しができる。"""
    account = _get_admin_account(user_id)
    return render(request, "manager/admin_detail.html", {
        "account": account,
        "is_self": account.pk == request.user.pk,
    })


@admin_required
@require_POST
def admin_deactivate(request, user_id):
    """管理者の無効化。User.is_active を False にする（論理削除）。
    無効化されたアカウントは、次の操作からログインしていない扱いになる。"""
    account = _get_admin_account(user_id)
    label = account.name or account.email

    if account.pk == request.user.pk:
        # 自分を無効化すると、その場で操作できなくなるため（これで有効な管理者が0人になることもない）
        messages.error(request, "自分のアカウントは無効化できません。")
    elif not account.is_active:
        messages.info(request, f"{label} さんはすでに無効化されています。")
    else:
        account.is_active = False
        account.save(update_fields=["is_active"])
        messages.success(request, f"{label} さんを無効化しました。")
    return redirect("manager:admin_detail", user_id=account.pk)


@admin_required
@require_POST
def admin_reactivate(request, user_id):
    """管理者の無効化の取り消し。User.is_active を True に戻す。"""
    account = _get_admin_account(user_id)
    label = account.name or account.email

    if account.is_active:
        messages.info(request, f"{label} さんは無効化されていません。")
    else:
        account.is_active = True
        account.save(update_fields=["is_active"])
        messages.success(request, f"{label} さんの無効化を取り消しました。")
    return redirect("manager:admin_detail", user_id=account.pk)


def _lender_sessions(user):
    """その貸借PCアカウントでログイン中のセッション（期限切れを除く）。"""
    from django.contrib.sessions.models import Session

    user_id = str(user.pk)
    return [
        session for session in Session.objects.filter(expire_date__gt=timezone.now())
        if session.get_decoded().get("_auth_user_id") == user_id
    ]


@admin_required
@require_http_methods(["GET", "POST"])
def admin_signup(request):
    """管理者 / 貸借用PC のアカウント作成。1ページに2つのフォームを置き、送られた種別のほうだけ処理する。
    貸借用PCのアカウントがすでにあるときは、作成フォームの代わりにそのアカウントの情報を出す。"""
    account_type = request.POST.get("account_type") if request.method == "POST" else request.GET.get("type", "admin")
    if account_type not in ("admin", "lender"):
        account_type = "admin"

    lenders = list(User.objects.filter(role=User.Role.LENDER).order_by("pk"))
    for lender in lenders:
        lender.is_logged_in = bool(_lender_sessions(lender))

    is_post = request.method == "POST"
    if is_post and account_type == "lender" and lenders:
        messages.error(request, "貸借用PCのアカウントはすでに作成されています。")
        return redirect(f"{reverse('manager:admin_signup')}?type=lender")

    admin_form = AdminSignUpForm(request.POST if is_post and account_type == "admin" else None, prefix="admin")
    lender_form = LenderSignUpForm(request.POST if is_post and account_type == "lender" else None, prefix="lender")
    form = admin_form if account_type == "admin" else lender_form

    if is_post and form.is_valid():
        try:
            with transaction.atomic():
                user = form.save()
        except IntegrityError:
            # チェック後に同じアカウントが作られた場合など
            messages.error(request, "アカウントを作成できませんでした。すでに登録されている可能性があります。")
        else:
            messages.success(request, f"アカウントを作成しました（{user.email}）。")
            if account_type == "lender":
                return redirect(f"{reverse('manager:admin_signup')}?type=lender")
            return redirect("manager:admin_signup")

    return render(request, "manager/admin_signup.html", {
        "admin_form": admin_form,
        "lender_form": lender_form,
        "account_type": account_type,
        "lenders": lenders,
    }, status=400 if is_post else 200)


@admin_required
@require_POST
def lender_force_logout(request, user_id):
    """管理者画面から貸借PCアカウントをログアウトさせる（そのアカウントのセッションをすべて消す）。"""
    from django.core.cache import cache

    lender = get_object_or_404(User, pk=user_id, role=User.Role.LENDER)
    sessions = _lender_sessions(lender)
    for session in sessions:
        session.delete()
    # 貸借PC側の隠しログアウトでパスワードを間違え続けたロックも解除する
    cache.delete(f"lender_logout_fail:{lender.pk}")

    if sessions:
        messages.success(request, f"貸借用PC（{lender.email}）をログアウトさせました。")
    else:
        messages.info(request, f"貸借用PC（{lender.email}）はログインしていません。")
    return redirect(f"{reverse('manager:admin_signup')}?type=lender")
