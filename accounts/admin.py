from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import Department, GraduationDateLog, Student, TransactionQR, User


class StudentInline(admin.StackedInline):
    model = Student
    can_delete = False


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    ordering = ("email",)
    list_display = ("email", "name", "role", "is_active", "is_staff")
    list_filter = ("role", "is_active", "is_staff")
    search_fields = ("email", "name")
    inlines = [StudentInline]
    fieldsets = (
        (None, {"fields": ("email", "password", "role", "name", "slack_id")}),
        ("権限", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("日時", {"fields": ("last_login", "created_at")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("email", "role", "password1", "password2")}),
    )


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ("student_no", "user__name", "department", "enrollment_year")
    search_fields = ("student_no", "user__name")


admin.site.register(Department)
admin.site.register(TransactionQR)
admin.site.register(GraduationDateLog)
