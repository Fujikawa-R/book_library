from django.core.management.base import BaseCommand

from accounts.models import User
from library import slack


class Command(BaseCommand):
    help = (
        "Slack ID が空の管理者について、メールアドレスから Slack ID を取得して保存する。"
        "createsuperuser で作った最初の管理者用。何度実行してもよい（デプロイのたびに実行する）"
    )

    def handle(self, *args, **options):
        if not slack.is_configured():
            self.stdout.write(self.style.WARNING("SLACK_BOT_TOKEN が未設定のため、Slack ID の取得をスキップします。"))
            return

        admins = User.objects.filter(role=User.Role.ADMIN, is_active=True, slack_id__isnull=True)
        updated = 0
        for user in admins:
            # デプロイを止めないよう、失敗しても警告だけ出して次へ進む
            try:
                slack_id = slack.get_slack_id_by_email(user.email)
            except slack.SlackUserNotFound:
                self.stdout.write(self.style.WARNING(f"Slack アカウントが見つかりません: {user.email}"))
                continue
            except slack.SlackError as e:
                self.stdout.write(self.style.WARNING(f"Slack との通信に失敗しました: {user.email}（{e}）"))
                continue

            if User.objects.filter(slack_id=slack_id).exists():
                self.stdout.write(self.style.WARNING(f"この Slack アカウントは他のユーザーで登録済みです: {user.email}"))
                continue

            user.slack_id = slack_id
            user.save(update_fields=["slack_id"])
            updated += 1
            self.stdout.write(f"Slack ID を登録しました: {user.email} → {slack_id}")

        self.stdout.write(self.style.SUCCESS(f"Slack ID を登録した管理者: {updated} 件"))
