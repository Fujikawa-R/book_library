"""マスタの初期データ（通知種別・通報種別）を入れる。

通知種別のうち code 付きの行（due_soon / overdue / graduation）は、
migrate 後に post_migrate（library/seeds.py）で作る。
"""

from django.db import migrations

# 通知の種別（貸出・返却時の通知）
NOTICE_CLASSES = [
    ("貸出", "本が貸し出されました。"),
    ("返却", "本が返却されました。"),
]

# 通報の種別（通報画面の選択肢）。並び順もこの順にする
REPORT_CLASS_NAMES = [
    "誹謗中傷・攻撃的な内容",
    "不適切な表現",
    "ネタバレ",
    "宣伝・スパム",
    "本と関係のない内容",
    "その他",
]


def add_master_data(apps, schema_editor):
    NoticeClass = apps.get_model("library", "NoticeClass")
    for name, text in NOTICE_CLASSES:
        if not NoticeClass.objects.filter(name=name).exists():
            NoticeClass.objects.create(name=name, text=text)

    ReportClass = apps.get_model("library", "ReportClass")
    for name in REPORT_CLASS_NAMES:
        ReportClass.objects.get_or_create(name=name)


def remove_master_data(apps, schema_editor):
    NoticeClass = apps.get_model("library", "NoticeClass")
    # 通知で使われている種別は消さない（PROTECT のため）
    NoticeClass.objects.filter(
        name__in=[n for n, _ in NOTICE_CLASSES],
        notices__isnull=True,
        admin_notices__isnull=True,
    ).delete()

    ReportClass = apps.get_model("library", "ReportClass")
    # 通報で使われている種別は消さない（PROTECT のため）
    ReportClass.objects.filter(name__in=REPORT_CLASS_NAMES, reports__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("library", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(add_master_data, remove_master_data),
    ]
