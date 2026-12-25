from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.utils.translation import gettext_lazy as _

from apps.journal import services as journal

from .forms import UserChangeAdminForm, UserCreationAdminForm
from .models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    form = UserChangeAdminForm
    add_form = UserCreationAdminForm
    ordering = ["-date_joined"]
    list_display = ["phone", "first_name", "last_name", "role", "is_active", "date_joined"]
    list_filter = ["role", "is_active", "is_staff"]
    search_fields = ["phone", "first_name", "last_name", "email"]

    fieldsets = (
        (None, {"fields": ("phone", "password")}),
        (_("Identité"), {"fields": ("first_name", "last_name", "email", "preferred_language")}),
        (
            _("Rôle et accès"),
            {
                "fields": ("role", "is_active", "is_staff", "is_superuser", "groups", "user_permissions"),
            },
        ),
        (_("Dates"), {"fields": ("last_login", "date_joined")}),
    )

    # is_staff et is_superuser découlent du rôle (User.save) : affichés, jamais saisis.
    readonly_fields = ["is_staff", "is_superuser"]

    def save_model(self, request, obj, form, change):
        tracked = ("role", "is_active", "is_staff", "is_superuser")
        before = {}
        if change:
            old = User.objects.get(pk=obj.pk)
            before = {name: getattr(old, name) for name in tracked}
        super().save_model(request, obj, form, change)
        after = {name: getattr(obj, name) for name in tracked}
        changes = journal.diff(before, after)
        if changes:
            journal.record(
                journal.Action.USER_RIGHTS, actor=request.user, obj=obj, changes=changes, request=request
            )

    def save_related(self, request, form, formsets, change):
        before = set(form.instance.groups.values_list("name", flat=True)) if change else set()
        super().save_related(request, form, formsets, change)
        after = set(form.instance.groups.values_list("name", flat=True))
        if before != after:
            journal.record(
                journal.Action.USER_RIGHTS,
                actor=request.user,
                obj=form.instance,
                changes={"groups": [sorted(before), sorted(after)]},
                request=request,
            )

    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("phone", "email", "role", "usable_password", "password1", "password2"),
            },
        ),
    )
