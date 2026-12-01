"""サイト全体で使うエラー画面。"""
from django.shortcuts import render
from django.urls import reverse

from accounts.models import User
from manager.decorators import is_admin


def _home_for(request):
    """「トップへ戻る」の行き先と、その名前。開いていた画面とログイン中のアカウントに合わせる。"""
    user = request.user
    if not user.is_authenticated:
        return reverse("phone:login"), "ログイン画面へ"
    if user.role == User.Role.LENDER:
        return reverse("lender:standby"), "貸借画面へ戻る"
    if is_admin(user) and request.path.startswith("/manager/"):
        return reverse("manager:rental_list"), "管理画面へ戻る"
    return reverse("phone:mypage"), "マイページへ戻る"


def page_not_found(request, exception):
    """404（ページが見つからない）。DEBUG = False のときに使われる（DEBUG = True の間は Django のデバッグ画面）。"""
    home_url, home_label = _home_for(request)
    return render(request, "404.html", {
        "home_url": home_url,
        "home_label": home_label,
    }, status=404)


def permission_denied(request, exception):
    """403（権限がない）。生徒が管理画面の URL を開いたときなど。DEBUG に関係なく使われる。"""
    home_url, home_label = _home_for(request)
    return render(request, "403.html", {
        "home_url": home_url,
        "home_label": home_label,
    }, status=403)
