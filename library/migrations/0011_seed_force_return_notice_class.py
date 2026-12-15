from django.db import migrations

# 管理者が強制返却したときの管理者通知（manager の通知一覧に出す。Slack では送らない）
FORCE_RETURN_NAME = "強制返却"
FORCE_RETURN_TEXT = "管理者が本を強制返却しました。"


def create_notice_class(apps, schema_editor):
    NoticeClass = apps.get_model("library", "NoticeClass")
    if not NoticeClass.objects.filter(name=FORCE_RETURN_NAME).exists():
        NoticeClass.objects.create(name=FORCE_RETURN_NAME, text=FORCE_RETURN_TEXT)


class Migration(migrations.Migration):

    dependencies = [
        ("library", "0010_sitesetting_max_loans"),
    ]

    operations = [
        migrations.RunPython(create_notice_class, migrations.RunPython.noop),
    ]
