from django.db import migrations

NOTICE_CLASSES = [
    ("4か月貸出中", "本が4か月間借りられています。"),
    ("卒業間近", "卒業が近い生徒が本を借りています。"),
]


def create_notice_classes(apps, schema_editor):
    NoticeClass = apps.get_model("library", "NoticeClass")
    for name, text in NOTICE_CLASSES:
        if not NoticeClass.objects.filter(name=name).exists():
            NoticeClass.objects.create(name=name, text=text)


class Migration(migrations.Migration):

    dependencies = [
        ("library", "0005_merge_0003_sitesetting_0004_notice_manual"),
    ]

    operations = [
        migrations.RunPython(create_notice_classes, migrations.RunPython.noop),
    ]