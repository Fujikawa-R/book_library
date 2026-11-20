from django import forms

from library.models import NoticeClass, NoticeDate


class NoticeClassForm(forms.ModelForm):
    """通知種別（名前・通知文・定期通知の送り先）の編集フォーム。code はプログラムが使うので編集させない。"""

    class Meta:
        model = NoticeClass
        fields = ["name", "text", "target"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "text": forms.Textarea(attrs={"class": "form-control", "rows": 5}),
            "target": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["target"].choices = [("", "定期通知にしない")] + list(NoticeClass.Target.choices)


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
