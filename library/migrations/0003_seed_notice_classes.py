from django.db import migrations

NOTICE_CLASSES = [
    ("貸出", "本が貸し出されました。"),
    ("返却", "本が返却されました。"),
]


def create_notice_classes(apps, schema_editor):
    NoticeClass = apps.get_model("library", "NoticeClass")
    for name, text in NOTICE_CLASSES:
        if not NoticeClass.objects.filter(name=name).exists():
            NoticeClass.objects.create(name=name, text=text)


class Migration(migrations.Migration):

    dependencies = [
        ("library", "0002_review_admin_user"),
    ]

    operations = [
        migrations.RunPython(create_notice_classes, migrations.RunPython.noop),
    ]