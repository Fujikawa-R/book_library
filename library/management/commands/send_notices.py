from datetime import date

from django.core.management.base import BaseCommand, CommandError

from library import slack
from library.notices import send_notices


class Command(BaseCommand):
    help = "返却期限前・期限超過・卒業前の Slack 通知を送る（毎日1回実行する）"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="送信せず、送る件数だけ表示する")
        parser.add_argument("--date", help="この日付として実行する（YYYY-MM-DD、動作確認用）")

    def handle(self, *args, **options):
        if not options["dry_run"] and not slack.is_configured():
            raise CommandError("SLACK_BOT_TOKEN が設定されていません。.env を確認してください。")

        today = None
        if options["date"]:
            try:
                today = date.fromisoformat(options["date"])
            except ValueError:
                raise CommandError("--date は YYYY-MM-DD 形式で指定してください。")

        result = send_notices(today=today, dry_run=options["dry_run"])

        label = "送信予定" if options["dry_run"] else "送信"
        for student, notice_class, rentals, success in result.deliveries:
            titles = "、".join(f"『{r.book.title}』" for r in rentals)
            line = f"[{notice_class.name}] {student} {titles}"
            if success:
                self.stdout.write(f"{label}: {line}")
            else:
                self.stdout.write(self.style.ERROR(f"失敗: {line}"))
        self.stdout.write(self.style.SUCCESS(f"{label}: {result.sent} 件 / 失敗: {result.failed} 件"))
        for student in dict.fromkeys(result.skipped_no_slack):  # 同じ生徒は1回だけ表示
            self.stdout.write(self.style.WARNING(f"Slack ID 未登録のため送れませんでした: {student}"))
