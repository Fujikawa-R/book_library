"""プログラムが前提にしているマスタデータ（生徒向け Slack 通知・管理者向け通知の種別）を用意する。

`python manage.py migrate` のたびに post_migrate シグナル（library/apps.py）から呼ばれ、
足りない種別だけを作る。すでにある行は変更しないので、管理画面で編集した通知文は上書きされない。
マイグレーションファイルを作り直したときや、flush の後に migrate したときも自動でそろう。
"""

# 使える置き換え文字は library/notices.py の PLACEHOLDERS を参照: {name} {title} {due_date} {days}
# （評価のお願いは {name} {title} {url}、アカウント登録は {name} {url}）
NOTICE_CLASSES = [
    {
        "code": "due_soon",
        "name": "返却期限前",
        "text": (
            "{name}さん、図書室からのお知らせです。\n"
            "借りている『{title}』の返却期限は {due_date} です（あと{days}日）。期限までに返却をお願いします。"
        ),
    },
    {
        "code": "overdue",
        "name": "返却期限超過",
        "text": (
            "{name}さん、図書室からのお知らせです。\n"
            "借りている『{title}』の返却期限（{due_date}）を{days}日過ぎています。至急返却してください。"
        ),
    },
    {
        "code": "graduation",
        "name": "卒業前の返却",
        "target": "graduating",  # 定期通知の送り先（NoticeDate の日に送る）
        "text": (
            "{name}さん、図書室からのお知らせです。\n"
            "卒業前に、借りている本の返却をお願いします。\n{title}"
        ),
    },
    {
        # 管理者が貸出詳細から送る通知。本文は送るたびに管理者が書くので、この文は自由入力欄の下書きに使う
        "code": "manual",
        "name": "個別通知",
        "text": "{name}さん、図書室からのお知らせです。\n借りている『{title}』について、",
    },
    {
        # 貸借PCで返却した直後に送る。{url} はその本の詳細ページ（評価を書ける画面）
        "code": "review_request",
        "name": "評価のお願い",
        "text": (
            "{name}さん、『{title}』の返却ありがとうございました。\n"
            "よければ、この本の評価を書いてください。次に読む人の参考になります。\n{url}"
        ),
    },
    {
        # 生徒がアカウントを作った直後に送る。{url} はマイページ
        "code": "welcome",
        "name": "アカウント登録",
        "text": (
            "{name}さん、図書室のアカウント登録が完了しました。\n"
            "返却期限のお知らせなどは、このSlackに届きます。\n{url}"
        ),
    },
    # ここから下は管理者向けのアプリ内通知（AdminNotice）の種別。
    # マイグレーション 0002 / 0006 で code なしで作られた行には、同じ名前ならコードを付ける
    {"code": "lend", "name": "貸出", "text": "本が貸し出されました。"},
    {"code": "return", "name": "返却", "text": "本が返却されました。"},
    {"code": "long_loan", "name": "4か月貸出中", "text": "本が4か月間借りられています。"},
    {"code": "graduating_soon", "name": "卒業間近", "text": "卒業が近い生徒が本を借りています。"},
    {"code": "due_soon_admin", "name": "返却期限間近", "text": "生徒が借りている本の返却期限が近づいています。"},
    {"code": "overdue_admin", "name": "返却期限切れ", "text": "生徒が借りている本の返却期限が過ぎました。"},
    # マイグレーション 0011_seed_force_return_notice_class で code なしで作られた行にもコードを付ける
    {"code": "force_return", "name": "強制返却", "text": "管理者が本を強制返却しました。"},
    # システム設定で貸借PCのログアウトのショートカットキーを変えたとき（student・rental のない通知）
    {
        "code": "shortcut_change",
        "name": "ログアウトキー変更",
        "text": "貸借PCのログアウトのショートカットキーが変更されました。",
    },
]

# 種別ごとの初期の通知期間（NoticeDate）。卒業前通知は 2/1 から 3/31 まで毎日
NOTICE_DATES = {
    "graduation": [
        {"notice_month": 2, "notice_day": 1, "interval_days": 1, "end_month": 3, "end_day": 31},
    ],
}


def ensure_notice_classes(apps, using="default"):
    """足りない通知種別を作る。作った件数を返す。

    apps はマイグレーションの状態を表すアプリレジストリ（post_migrate から渡されるもの）。
    """
    NoticeClass = apps.get_model("library", "NoticeClass")
    NoticeDate = apps.get_model("library", "NoticeDate")

    # migrate library 0003 のように必要な列ができる前まで戻した場合は何もしない
    if not {"code", "target"} <= {f.name for f in NoticeClass._meta.get_fields()}:
        return 0

    created = 0
    for data in NOTICE_CLASSES:
        existing = NoticeClass.objects.using(using).filter(code=data["code"]).first()
        if existing:
            # target 列を追加する前に作られた行には送り先を入れる（入っていれば変えない）
            if data.get("target") and existing.target is None:
                existing.target = data["target"]
                existing.save(using=using, update_fields=["target"])
            continue
        # code 導入前に同じ名前で作られた行があれば、新しく作らずにコードを付ける
        notice_class = NoticeClass.objects.using(using).filter(name=data["name"], code__isnull=True).first()
        if notice_class:
            notice_class.code = data["code"]
            notice_class.target = notice_class.target or data.get("target")
            notice_class.save(using=using, update_fields=["code", "target"])
        else:
            notice_class = NoticeClass.objects.using(using).create(**data)
            created += 1

        if not NoticeDate.objects.using(using).filter(notice_class=notice_class).exists():
            for date_data in NOTICE_DATES.get(data["code"], []):
                NoticeDate.objects.using(using).create(notice_class=notice_class, **date_data)
    return created
