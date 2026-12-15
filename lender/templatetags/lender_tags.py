from django import template

from library.models import SiteSetting

register = template.Library()


@register.simple_tag
def lender_logout_shortcut():
    """隠しログアウトを開くショートカットキー（manager のシステム設定で変更できる）。例: Ctrl+Shift+Alt+L"""
    return SiteSetting.load().lender_logout_shortcut
