# yom yom（図書貸出管理システム）

学校の図書室向けの貸出管理システムです。Django 5.2 で作られています。
生徒はスマホから本を探したり評価を書いたりでき、貸出・返却は図書室に置いた「貸借PC」で ISBN バーコードと生徒の QR コードを読み取って行います。返却期限などのお知らせは Slack の DM で届きます。

## 主な機能

### 生徒向け（スマホ画面 `/phone/`）
- 新規登録・ログイン・パスワード再設定（再設定 URL は Slack で届く）
- マイページ：借りている本と返却期限、貸出用の QR コード
- 図書検索（タイトル・著者・タグ）、ISBN のカメラ読み取り・手入力での検索
- 本の詳細・評価（点数・コメント・タグ）の投稿、不適切な評価の通報

### 貸借PC（`/lender/`）
- 貸出・返却：本の ISBN バーコードを読み取り → 生徒の QR コード（またはパスワード）で本人確認
- 返却後、評価のお願いを Slack で送信
- ログアウトは隠し操作（システム設定のショートカット）＋パスワードで行う

### 管理者（`/manager/`）
- 図書の登録・編集・貸出停止
- 利用者・学科の管理（卒業日の変更、無効化・再有効化）
- 貸出状況の確認、強制返却・紛失処理、個別の通知送信
- 評価の通報の確認・評価の削除
- 管理者向け通知、定期通知（Slack）の設定
- システム設定（貸出上限冊数、期限間近とみなす日数など）
- 管理者・貸借PC アカウントの作成

## 技術構成

| 項目 | 内容 |
|---|---|
| 言語 | Python 3.11.9 |
| フレームワーク | Django 5.2 |
| DB | 開発：SQLite / 本番：PostgreSQL（`DATABASE_URL`） |
| フロント | Bootstrap 5.3.8、Bootstrap Icons、html5-qrcode（`static/vendor/` に同梱。CDN 不要） |
| 外部連携 | Slack API（`users.lookupByEmail`、`chat.postMessage`） |
| 本番 | Render（gunicorn + whitenoise） |

## ディレクトリ構成

```
book_library/
├── config/     # 設定・URL・エラー画面
├── accounts/   # ユーザー・生徒・学科・卒業処理
├── library/    # 図書・貸出・評価・通報・通知のモデル、Slack 連携
├── phone/      # 生徒向けスマホ画面
├── lender/     # 貸借PC 画面
├── manager/    # 管理者画面
├── templates/  # テンプレート
└── static/     # CSS・JS・外部ライブラリ
```

## セットアップ（開発環境）

1. 仮想環境を作ってライブラリを入れる

   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. `.env.example` をコピーして `.env` を作り、値を書き換える（下の「環境変数」を参照）

   ```powershell
   Copy-Item .env.example .env
   ```

3. データベースを作る（通知の種別などの初期データは `migrate` のときに自動で作られます）

   ```powershell
   python manage.py migrate
   ```

4. 最初の管理者を作る

   ```powershell
   python manage.py createsuperuser
   ```

   Slack を使う場合は、続けて管理者の Slack ID をメールアドレスから取得します。

   ```powershell
   python manage.py sync_admin_slack_ids
   ```

5. 起動して http://127.0.0.1:8000/ を開く

   ```powershell
   python manage.py runserver
   ```

   `DEBUG=False` で試すときは、静的ファイルを配るために `--insecure` を付けてください。

> スマホのカメラで読み取りを試すには https が必要です。cloudflared などで公開する場合は、そのホスト名を `CSRF_TRUSTED_ORIGINS` に追加してください。

## 環境変数（`.env`）

| 名前 | 説明 |
|---|---|
| `SECRET_KEY` | Django の秘密鍵。空なら開発用の固定値（本番では必須） |
| `DEBUG` | `True` で Django のデバッグ画面。本番は `False` |
| `SITE_URL` | Slack 通知に載せるリンクの先頭（例：`https://yomyom.example.com`）。生徒のスマホから開けるアドレスにする |
| `SLACK_BOT_TOKEN` | Slack Bot のトークン。未設定なら Slack 連携をスキップ |
| `CSRF_TRUSTED_ORIGINS` | フォームを送れる https のアドレス（カンマ区切り） |
| `DATABASE_URL` | 使う DB。未設定なら `db.sqlite3` |

Slack Bot に必要なスコープ：`users:read`、`users:read.email`、`chat:write`

生徒・管理者のメールアドレスは `morijyobi.ac.jp` ドメインのみ登録できます（`config/settings.py` の `ALLOWED_EMAIL_DOMAINS`）。

## 定期実行するコマンド

毎日 1 回実行することを想定しています（cron や Render の Cron Job などで設定）。

| コマンド | 内容 |
|---|---|
| `python manage.py send_notices` | 返却期限前・期限超過・卒業前の Slack 通知を送る |
| `python manage.py create_admin_notices` | 長期貸出・卒業間近・期限間近・期限切れの管理者通知を作る |
| `python manage.py deactivate_graduates` | 卒業日を過ぎた生徒のアカウントを無効化する |

`send_notices` と `deactivate_graduates` は `--dry-run`（実際には実行せず対象だけ表示）と `--date YYYY-MM-DD`（その日付として実行）で動作確認できます。

そのほかの便利なコマンド：

```powershell
python manage.py send_test_notice <メールアドレス>
```

指定した Slack ユーザーに通知文のサンプルを送ります（`--code` で種別を指定可能。送信履歴は残りません）。

## テスト

```powershell
python manage.py test
```

## デプロイ（Render）

- Render 上では環境変数 `RENDER=true` が自動で入り、`DEBUG` は既定で `False`、https へのリダイレクトなどが有効になります。
- Render の Environment に `SECRET_KEY`（未設定だと起動しません）、`DATABASE_URL`、`SLACK_BOT_TOKEN` を設定してください。
- ビルド時に `pip install -r requirements.txt`、`python manage.py collectstatic --noinput`、`python manage.py migrate`、`python manage.py sync_admin_slack_ids` を実行し、`gunicorn config.wsgi` で起動します。
