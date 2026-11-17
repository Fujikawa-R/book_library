from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from library import notices, slack
from library.models import NoticeClass


class Command(BaseCommand):
    help = "指定したメールアドレスの Slack ユーザーに、通知文のサンプルをテスト送信する（送信履歴は残さない）"

    def add_arguments(self, parser):
        parser.add_argument("email", help="送信先の Slack アカウントのメールアドレス")
        parser.add_argument(
            "--code", choices=NoticeClass.Code.values,
            help="この種別だけ送る（省略すると全種別を1通ずつ送る）",
        )

    def handle(self, *args, **options):
        if not slack.is_configured():
            raise CommandError("SLACK_BOT_TOKEN が設定されていません。.env を確認してください。")

        try:
            slack_id = slack.get_slack_id_by_email(options["email"])
        except slack.SlackUserNotFound:
            raise CommandError(f"Slack にユーザーが見つかりません: {options['email']}")
        except slack.SlackError as e:
            raise CommandError(f"Slack ID の取得に失敗しました: {e}")

        today = timezone.localdate()
        due = today + timedelta(days=notices.DUE_SOON_DAYS)
        samples = {
            notices.DUE_SOON: {"title": "（テスト）Django入門", "due_date": f"{due:%Y/%m/%d}",
                               "days": notices.DUE_SOON_DAYS},
            notices.OVERDUE: {"title": "（テスト）Django入門", "due_date": f"{today - timedelta(days=8):%Y/%m/%d}",
                              "days": 8},
            notices.GRADUATION: {"title": "・『（テスト）Django入門』\n・『（テスト）Python入門』",
                                 "due_date": f"{today.year}/03/31", "days": 30},
        }
        codes = [options["code"]] if options["code"] else list(samples)

        for code in codes:
            notice_class = notices.get_notice_class(code)
            text = "【テスト送信】\n" + notices._render(notice_class, name="テスト", **samples[code])
            try:
                slack.send_dm(slack_id, text)
            except slack.SlackError as e:
                raise CommandError(f"{notice_class.name} の送信に失敗しました: {e}")
            self.stdout.write(self.style.SUCCESS(f"送信しました: {notice_class.name} → {slack_id}"))
