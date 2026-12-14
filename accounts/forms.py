from django import forms
from django.contrib.auth.forms import BaseUserCreationForm

from library import slack

from .models import User


class AdminSignUpForm(BaseUserCreationForm):
    """管理者アカウントの作成。パスワードの確認・検証は BaseUserCreationForm が行う。
    Slack ID は生徒の新規登録と同じく、メールアドレスから Slack に問い合わせて取る。"""

    class Meta:
        model = User
        fields = ("name", "email")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["name"].required = True
        self.slack_id = None

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("このメールアドレスはすでに登録されています。")
        return email

    def clean(self):
        cleaned = super().clean()
        email = cleaned.get("email")
        # 他の入力が全部OKのときだけ Slack に問い合わせる
        if email and not self.errors and slack.is_configured():
            try:
                self.slack_id = slack.get_slack_id_by_email(email)
            except slack.SlackUserNotFound:
                self.add_error("email", "このメールアドレスのSlackアカウントが見つかりません。Slackに登録しているアドレスを入力してください。")
            except slack.SlackError:
                raise forms.ValidationError("Slackとの通信に失敗しました。時間をおいて再度お試しください。")
            else:
                if User.objects.filter(slack_id=self.slack_id).exists():
                    self.add_error("email", "このSlackアカウントはすでに登録されています。")
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        user.slack_id = self.slack_id
        user.role = User.Role.ADMIN
        user.is_staff = True
        user.is_superuser = True  # UserManager.create_superuser と同じ
        user.save()
        return user


class LenderSignUpForm(BaseUserCreationForm):
    """貸借用PCアカウントの作成。メールアドレスは PC番号から自動で決める。"""

    number = forms.IntegerField(label="PC番号", min_value=1)

    field_order = ["number", "password1", "password2"]

    class Meta:
        model = User
        fields = ()

    @staticmethod
    def lender_email(number):
        # UserManager.create_lender と同じ規則（.invalid は実在しない予約ドメイン）
        return f"lender{number}@lender.invalid"

    def clean_number(self):
        number = self.cleaned_data["number"]
        if User.objects.filter(email=self.lender_email(number)).exists():
            raise forms.ValidationError("このPC番号はすでに登録されています。")
        return number

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.lender_email(self.cleaned_data["number"])
        user.role = User.Role.LENDER
        user.save()
        return user
