# 外部ライブラリ（ネットにつながらなくても動くように、CDN から取り込んだもの）

| ライブラリ | バージョン | 取得元 |
|---|---|---|
| Bootstrap | 5.3.8 | https://cdn.jsdelivr.net/npm/bootstrap@5.3.8/dist/ |
| Bootstrap Icons | 1.11.3 | https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/font/ |
| html5-qrcode | 2.3.8 | https://unpkg.com/html5-qrcode@2.3.8/ |

- 中身は書き換えない（ソースマップのコメント行だけ削除）。ライセンスは各フォルダの LICENSE を参照。
- Bootstrap は config/settings.py の BOOTSTRAP5（django-bootstrap5 の {% bootstrap_css %} など）と manager_base.html の両方からここを読む。
- バージョンを上げるときは、フォルダ名・settings.py・テンプレートの参照先をまとめて変える。
