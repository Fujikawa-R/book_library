from django.urls import path, register_converter

from . import views

app_name = "lender"


class ModeConverter:
    """貸出(loan)と返却(return)だけを URL として通す。"""
    regex = "loan|return"

    def to_python(self, value):
        return value

    def to_url(self, value):
        return value


register_converter(ModeConverter, "mode")

urlpatterns = [
    path("", views.standby, name="standby"),
    # 貸借PCのログアウト（画面には出さず、隠し操作から開くダイアログでパスワードを入れて POST する）
    path("logout/", views.lender_logout, name="logout"),
    path("scan/isbn/<mode:mode>/", views.isbn_scan, name="isbn_scan"),
    path("scan/qr/<mode:mode>/", views.qr_scan, name="qr_scan"),
    path("auth/submit/<mode:mode>/", views.auth_submit, name="auth_submit"), 
    path("finish/", views.finish, name="finish"),
    path("cancel/", views.cancel, name="cancel"),
    path("book/<str:isbn>/", views.book_info, name="book_info"),
    path("selected/<mode:mode>/", views.save_selected_books, name="save_selected_books"),
]