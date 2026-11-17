from django.urls import path
from django.contrib.auth import views as auth_views

from . import views

app_name = "phone"

urlpatterns = [
    path("login/", auth_views.LoginView.as_view(template_name="registration/login.html"), name="login"),
    path("logout/",auth_views.LogoutView.as_view(template_name="registration/logged_out.html"),name="logout"),
    path("mypage/", views.mypage, name="mypage"),
    path("setting/", views.setting, name="setting"),
    path("books/", views.book_search, name="book_search"),
    path("books/<str:isbn>/", views.book_detail, name="book_detail"),
    path("reviews/<int:review_id>/report/", views.review_report, name="review_report"),
    path("isbn/scan/", views.isbn_scan, name="isbn_scan"),
    path("isbn/typing/", views.isbn_typing, name="isbn_typing"),
    path("signup/", views.signup, name="signup"),
    # パスワード再設定（メール送信 → 送信完了 → メールのURLから新しいパスワード入力 → 完了）
    path("password-reset/", views.PhonePasswordResetView.as_view(), name="password_reset"),
    path("password-reset/sent/", auth_views.PasswordResetDoneView.as_view(
        template_name="registration/phone_password_reset_done.html"), name="password_reset_done"),
    path("password-reset/<uidb64>/<token>/", views.PhonePasswordResetConfirmView.as_view(), name="password_reset_confirm"),
    path("password-reset/complete/", auth_views.PasswordResetCompleteView.as_view(
        template_name="registration/phone_password_reset_complete.html"), name="password_reset_complete"),
]