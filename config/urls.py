"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    path("admin/", admin.site.urls),  # Django標準の管理サイト
    path("accounts/", include("accounts.urls")),  # signup など
    path("accounts/", include("django.contrib.auth.urls")),  # login / logout
    path("phone/", include("phone.urls")),
    path("lender/", include("lender.urls")),
    path("manager/", include("manager.urls")),
    path("", RedirectView.as_view(pattern_name="phone:login"), name="index"),
]

# ページが見つからないとき（DEBUG = True の間は config/middleware.py が同じ画面を出す）
handler404 = "config.views.page_not_found"
# 権限がないとき（DEBUG に関係なく使われる）
handler403 = "config.views.permission_denied"
