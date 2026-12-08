"""テスト用のヘルパー（tests.py から使う）。"""
from datetime import datetime, time

from django.utils import timezone

from .models import Student, User


def make_student(user, name="", slack_id=None, **kwargs):
    """テスト用の生徒を作る。氏名・Slack ID は User に入れる。"""
    User.objects.filter(pk=user.pk).update(name=name, slack_id=slack_id)
    user.name, user.slack_id = name, slack_id
    return Student.objects.create(user=user, **kwargs)


def at(day, hour=12):
    """日付を、その日の hour 時（日本時間）の日時にする。貸出日時・返却日時のテスト用。"""
    return timezone.make_aware(datetime.combine(day, time(hour)))
