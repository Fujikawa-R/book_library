from django.db.models import Count

from .models import BookTag, SiteSetting, Tag


def sync_book_tags_from_reviews(book, threshold=None):
    """口コミで多く付けられたタグを図書のタグに追加する。追加したタグのリストを返す。

    - threshold を省略すると、管理画面の「設定」で決めた件数（SiteSetting）を使う
    - 管理者が外したタグ（BookTag.is_active=False）は戻さない
    - 口コミが減っても自動では外さない（外すのは管理者の操作だけ）
    """
    if threshold is None:
        threshold = SiteSetting.load().book_tag_review_threshold

    popular_tags = Tag.objects.filter(
        reviews__book=book, reviews__is_active=True
    ).annotate(
        review_count=Count("reviews", distinct=True)
    ).filter(review_count__gte=threshold)

    # 一度でも紐づいたことのあるタグ（有効・無効どちらも）は触らない
    existing_ids = set(BookTag.objects.filter(book=book).values_list("tag_id", flat=True))

    added = [tag for tag in popular_tags if tag.pk not in existing_ids]
    BookTag.objects.bulk_create(
        [BookTag(book=book, tag=tag) for tag in added],
        ignore_conflicts=True,
    )
    return added


def active_book_tags(book):
    """図書に付いている有効なタグ（名前順）。"""
    return Tag.objects.filter(booktag__book=book, booktag__is_active=True).order_by("name")
