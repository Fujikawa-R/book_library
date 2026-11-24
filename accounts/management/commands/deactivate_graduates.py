from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from accounts.graduation import deactivate_graduates


class Command(BaseCommand):
    help = "卒業日を過ぎた生徒のアカウントを無効化する（毎日1回実行する）"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="無効化せず、対象の生徒だけ表示する")
        parser.add_argument("--date", help="この日付として実行する（YYYY-MM-DD、動作確認用。未来日は --dry-run のみ）")

    def handle(self, *args, **options):
        today = timezone.localdate()
        dry_run = options["dry_run"]
        if options["date"]:
            try:
                today = date.fromisoformat(options["date"])
            except ValueError:
                raise CommandError("--date は YYYY-MM-DD 形式で指定してください。")
            # 在学中の生徒を誤って無効化しないようにする
            if today > timezone.localdate() and not dry_run:
                raise CommandError("未来の日付は --dry-run と一緒に指定してください。")

        graduates = deactivate_graduates(today=today, dry_run=dry_run)

        label = "無効化予定" if dry_run else "無効化"
        for student in graduates:
            line = f"{label}: {student} 卒業日 {student.graduation_date:%Y/%m/%d}"
            if student.unreturned:
                self.stdout.write(self.style.WARNING(f"{line}（未返却 {student.unreturned} 冊）"))
            else:
                self.stdout.write(line)
        self.stdout.write(self.style.SUCCESS(f"{label}: {len(graduates)} 件"))
