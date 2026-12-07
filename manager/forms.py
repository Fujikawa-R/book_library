from django import forms
from django.db.models import Q
from django.utils import timezone

from accounts.models import Department, Student
from library.models import NoticeClass, NoticeDate


class StudentForm(forms.ModelForm):
    """生徒情報（学籍番号・氏名・学科・入学年）の編集フォーム。"""

    ENROLLMENT_YEAR_MIN = 2000  # 新規登録（phone.views）と同じ

    class Meta:
        model = Student
        fields = ["student_no", "student_name", "department", "enrollment_year"]
        widgets = {
            "student_no": forms.TextInput(attrs={"class": "form-control", "autocomplete": "off"}),
            "student_name": forms.TextInput(attrs={"class": "form-control", "autocomplete": "off"}),
            "department": forms.Select(attrs={"class": "form-select"}),
            "enrollment_year": forms.NumberInput(attrs={"class": "form-control"}),
        }
        error_messages = {
            "student_no": {"unique": "この学籍番号はすでに登録されています。"},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 有効な学科と、今の学科（無効化された学科に属していることもある）から選ぶ
        self.fields["department"].queryset = Department.objects.filter(
            Q(is_active=True) | Q(pk=self.instance.department_id)
        ).order_by("name")
        self.fields["department"].empty_label = None
        self.fields["enrollment_year"].widget.attrs.update({
            "min": self.ENROLLMENT_YEAR_MIN, "max": timezone.localdate().year,
        })

    def full_clean(self):
        super().full_clean()
        # エラーのある欄を赤枠にする
        for name in self.errors:
            if name in self.fields:
                self.fields[name].widget.attrs["class"] += " is-invalid"

    def clean_enrollment_year(self):
        year = self.cleaned_data["enrollment_year"]
        this_year = timezone.localdate().year
        if not self.ENROLLMENT_YEAR_MIN <= year <= this_year:
            raise forms.ValidationError(
                f"入学年は{self.ENROLLMENT_YEAR_MIN}〜{this_year}年で入力してください。"
            )
        return year

    def clean(self):
        cleaned = super().clean()
        department = cleaned.get("department")
        year = cleaned.get("enrollment_year")
        changed = {"department", "enrollment_year"} & set(self.changed_data)
        # 有効な生徒の卒業日が過去になる変更は止める（次の自動処理で無効化されてしまうため）
        if department and year and changed and self.instance.user.is_active:
            graduation = Student(
                department=department, enrollment_year=year,
                graduation_extension=self.instance.graduation_extension,
            ).graduation_date
            if graduation < timezone.localdate():
                self.add_error(
                    "enrollment_year",
                    f"この学科と入学年では卒業日（{graduation:%Y/%m/%d}）が過ぎてしまいます。",
                )
        return cleaned


class NoticeClassForm(forms.ModelForm):
    """通知種別（名前・通知文・定期通知の送り先）の編集フォーム。code はプログラムが使うので編集させない。"""

    class Meta:
        model = NoticeClass
        fields = ["name", "text", "target", "is_enabled"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "text": forms.Textarea(attrs={"class": "form-control", "rows": 5}),
            "target": forms.Select(attrs={"class": "form-select"}),
            "is_enabled": forms.CheckboxInput(attrs={"class": "form-check-input", "role": "switch"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["target"].choices = [("", "定期通知にしない")] + list(NoticeClass.Target.choices)
        # 日付が決まっていない通知（保存済みで送り先が空）は、送り先を変えさせないので項目ごと外す。
        # フォームに項目がなければ、POST で値を送られても DB の値（空）のままになる
        self.target_locked = bool(self.instance.pk) and not self.instance.target
        if self.target_locked:
            del self.fields["target"]
            del self.fields["is_enabled"]  # ON・OFF は日付が決まっている通知だけ
        # 日付が決まっている通知（保存済みで送り先あり）は、「定期通知にしない」を選ばせない。
        # 選べると日付が決まっていない通知になり、上のとおり二度と送り先を戻せなくなるため。
        # 送信を止めたいときは「定期通知を送る」を OFF にする
        elif self.instance.pk:
            self.fields["target"].choices = list(NoticeClass.Target.choices)
            self.fields["target"].required = True


def _small_number(placeholder, max_value):
    return forms.NumberInput(attrs={
        "class": "form-control form-control-sm", "min": 1, "max": max_value, "placeholder": placeholder,
    })


class NoticeDateForm(forms.ModelForm):
    class Meta:
        model = NoticeDate
        fields = ["notice_month", "notice_day", "interval_days", "end_month", "end_day"]
        widgets = {
            "notice_month": _small_number("月", 12),
            "notice_day": _small_number("日", 31),
            "interval_days": _small_number("日", 365),
            "end_month": _small_number("月", 12),
            "end_day": _small_number("日", 31),
        }

    def _post_clean(self):
        super()._post_clean()
        # 「送り先が空なら通知日は不可」のエラーは BaseNoticeDateFormSet.clean で1つにまとめて出す
        self._errors.pop("notice_class", None)


class BaseNoticeDateFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        # 送り先が空なら通知日は持てない。行ごとのエラーにすると同じ文が並ぶので、ここで1つにまとめる
        if self.instance.target:
            return
        remaining = [
            f for f in self.forms
            if f.has_changed() or f.instance.pk
            if not (self.can_delete and self._should_delete_form(f))
        ]
        if remaining:
            raise forms.ValidationError(
                "定期通知の送り先が「定期通知にしない」のときは通知日を設定できません。"
                "通知日をすべて削除するか、送り先を選んでください。"
            )


NoticeDateFormSet = forms.inlineformset_factory(
    NoticeClass, NoticeDate, form=NoticeDateForm, formset=BaseNoticeDateFormSet,
    extra=0, can_delete=True,
)
