"""開発中（DEBUG = True）でも自作の 404 画面を出すためのミドルウェア。

DEBUG = True の間、Django は 404 のときに handler404 を使わず、URL の一覧が出るデバッグ画面を返す。
それだと自作の画面（templates/404.html）を確かめられないので、HTML の 404 だけ自作の画面に差し替える。
（貸借PCが使う JSON の 404 などはそのまま返す）
"""
from django.conf import settings

from .views import page_not_found


class ErrorPageMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if (
            settings.DEBUG
            and response.status_code == 404
            and response.get("Content-Type", "").startswith("text/html")
            and not getattr(response, "is_error_page", False)
        ):
            return page_not_found(request, None)
        return response
