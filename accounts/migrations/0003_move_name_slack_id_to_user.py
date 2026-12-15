from django.db import migrations, models


def copy_to_user(apps, schema_editor):
    Student = apps.get_model("accounts", "Student")
    for student in Student.objects.select_related("user"):
        user = student.user
        user.name = student.student_name
        user.slack_id = student.slack_id
        user.save(update_fields=["name", "slack_id"])


def copy_to_student(apps, schema_editor):
    Student = apps.get_model("accounts", "Student")
    for student in Student.objects.select_related("user"):
        student.student_name = student.user.name
        student.slack_id = student.user.slack_id
        student.save(update_fields=["student_name", "slack_id"])


class Migration(migrations.Migration):
    """生徒の氏名・Slack ID を Student から User へ移す（管理者も持てるようにするため）。"""

    dependencies = [
        ("accounts", "0002_student_graduation_on_graduationdatelog"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="name",
            field=models.CharField(blank=True, max_length=50, verbose_name="氏名"),
        ),
        migrations.AddField(
            model_name="user",
            name="slack_id",
            field=models.CharField(blank=True, max_length=20, null=True, unique=True, verbose_name="Slack ID"),
        ),
        # 戻すときに student_name を空の値で作り直せるよう、消す前に既定値を付けておく
        migrations.AlterField(
            model_name="student",
            name="student_name",
            field=models.CharField(default="", max_length=50, verbose_name="氏名"),
        ),
        migrations.RunPython(copy_to_user, copy_to_student),
        migrations.RemoveField(model_name="student", name="slack_id"),
        migrations.RemoveField(model_name="student", name="student_name"),
    ]
