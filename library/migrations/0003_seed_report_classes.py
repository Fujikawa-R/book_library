from django.db import migrations

# 通報の種別（通報画面の選択肢）。並び順もこの順にする
REPORT_CLASS_NAMES = [
    "誹謗中傷・攻撃的な内容",
    "不適切な表現",
    "ネタバレ",
    "宣伝・スパム",
    "本と関係のない内容",
    "その他",
]


def add_report_classes(apps, schema_editor):
    ReportClass = apps.get_model("library", "ReportClass")
    for name in REPORT_CLASS_NAMES:
        ReportClass.objects.get_or_create(name=name)


def remove_report_classes(apps, schema_editor):
    ReportClass = apps.get_model("library", "ReportClass")
    # 通報で使われている種別は消さない（PROTECT のため）
    ReportClass.objects.filter(name__in=REPORT_CLASS_NAMES, reports__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("library", "0002_review_admin_user"),
    ]

    operations = [
        migrations.RunPython(add_report_classes, remove_report_classes),
    ]
