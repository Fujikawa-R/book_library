from django.apps import AppConfig
from django.db.models.signals import post_migrate


def create_notice_classes(sender, app_config, using, apps=None, **kwargs):
    """migrate（と flush）の後に、通知の種別（NoticeClass）が足りなければ作る。"""
    from library.seeds import ensure_notice_classes

    if apps is None:  # flush から呼ばれたときは apps が渡されない
        from django.apps import apps
    ensure_notice_classes(apps, using=using)


class LibraryConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'library'

    def ready(self):
        # sender=self で、library アプリの migrate 後に1回だけ呼ばれるようにする
        post_migrate.connect(create_notice_classes, sender=self)
