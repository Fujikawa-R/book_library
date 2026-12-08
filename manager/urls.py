from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = "manager"

urlpatterns = [
    # ログアウト（ログイン画面へ戻す）
    path("logout/", auth_views.LogoutView.as_view(next_page="phone:login"), name="logout"),
    # 図書
    path("books/", views.book_list, name="book_list"),
    path("books/add/", views.book_add, name="book_add"),
    path("books/<str:isbn>/", views.book_detail, name="book_detail"),
    # 利用者
    path("users/", views.user_list, name="user_list"),
    path("users/<int:user_id>/", views.user_detail, name="user_detail"),
    path("users/<int:user_id>/edit/", views.user_edit, name="user_edit"),
    path("users/<int:user_id>/deactivate/", views.user_deactivate, name="user_deactivate"),
    path("users/<int:user_id>/reactivate/", views.user_reactivate, name="user_reactivate"),
    # 学科
    path("departments/", views.department_list, name="department_list"),
    path("departments/<int:department_id>/reactivate/", views.department_reactivate, name="department_reactivate"),
    # 貸出状況
    path("rentals/", views.rental_list, name="rental_list"),
    path("rentals/<int:rental_id>/", views.rental_detail, name="rental_detail"),
    path("rentals/<int:rental_id>/force-return/", views.rental_force_return, name="rental_force_return"),
    path("rentals/<int:rental_id>/lost/", views.rental_mark_lost, name="rental_mark_lost"),
    path("rentals/<int:rental_id>/notice/", views.rental_send_notice, name="rental_send_notice"),
    # 評価の通報
    path("reports/", views.report_list, name="report_list"),
    path("reports/<int:report_id>/", views.report_detail, name="report_detail"),
    path("reports/<int:report_id>/delete-review/", views.report_delete_review, name="report_delete_review"),
    path("reports/<int:report_id>/seen/", views.report_set_seen, name="report_set_seen"),
    # 通知
    path("notices/", views.notice_list, name="notice_list"),
    path("notices/<int:notice_id>/", views.notice_detail, name="notice_detail"),
    path("notices/<int:notice_id>/seen/", views.notice_mark_seen, name="notice_mark_seen"),
    path("regular-notices/", views.regular_notice_list, name="regular_notice_list"),
    path("regular-notices/add/", views.regular_notice_add, name="regular_notice_add"),
    path("regular-notices/<int:class_id>/", views.regular_notice_detail, name="regular_notice_detail"),
    path("regular-notices/<int:class_id>/delete/", views.regular_notice_delete, name="regular_notice_delete"),
    path("regular-notices/<int:class_id>/toggle/", views.regular_notice_toggle, name="regular_notice_toggle"),
    # システム設定
    path("settings/", views.site_setting, name="site_setting"),
    # 管理者・貸借用PCのアカウント作成
    path("admins/", views.admin_list, name="admin_list"),
    path("admins/<int:user_id>/", views.admin_detail, name="admin_detail"),
    path("admins/<int:user_id>/deactivate/", views.admin_deactivate, name="admin_deactivate"),
    path("admins/<int:user_id>/reactivate/", views.admin_reactivate, name="admin_reactivate"),
    path("admin-signup/", views.admin_signup, name="admin_signup"),
    path("admin-signup/lender/<int:user_id>/logout/", views.lender_force_logout, name="lender_force_logout"),
]