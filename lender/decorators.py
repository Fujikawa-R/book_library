from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from accounts.models import User


def is_lender(user):
    """「ロール：貸借PC」なら True。"""
    return user.is_authenticated and (
        user.role == User.Role.LENDER
    )


def lender_required(view_func):
    """貸借PC専用ビュー用。
    未ログインならログイン画面へリダイレクトし、
    ログイン済みでも「ロール：貸借PC」でなければ 403 を返す。"""

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not is_lender(request.user):
            raise PermissionDenied
        return view_func(request, *args, **kwargs)

    return login_required(_wrapped)