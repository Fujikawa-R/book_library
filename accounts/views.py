from django.contrib import messages
from django.shortcuts import redirect, render

from .forms import SignUpForm


def signup(request):
    if request.method == "POST":
        form = SignUpForm(request.POST)
        if form.is_valid():
            form.save()
            # 登録したらログイン画面へ（自動ではログインしない）
            messages.success(request, "登録が完了しました。登録したメールアドレスとパスワードでログインしてください。")
            return redirect("phone:login")
    else:
        form = SignUpForm()
    return render(request, "accounts/signup.html", {"form": form})