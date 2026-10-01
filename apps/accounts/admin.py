from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import (
    Customer,
    Role,
    RolePermission,
    StaffInvitation,
    StaffUser,
    TwoFactorBackupCode,
    VerificationCode,
)


class RolePermissionInline(admin.TabularInline):
    model = RolePermission
    extra = 0


@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ("name", "is_system", "description")
    inlines = [RolePermissionInline]


@admin.register(StaffUser)
class StaffUserAdmin(BaseUserAdmin):
    ordering = ("email",)
    list_display = ("email", "full_name", "role", "is_staff", "is_active")
    list_filter = ("role", "is_staff", "is_active", "is_superuser")
    search_fields = ("email", "full_name")
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Profile", {"fields": ("full_name", "role", "phone_2fa", "two_factor_enabled")}),
        ("Permissions", {"fields": ("is_active", "is_staff", "is_superuser",
                                     "groups", "user_permissions")}),
        ("Dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",),
                "fields": ("email", "full_name", "role", "password1", "password2",
                           "is_staff", "is_superuser")}),
    )


@admin.register(StaffInvitation)
class StaffInvitationAdmin(admin.ModelAdmin):
    list_display = ("email", "role", "status", "expires_at", "invited_by")
    list_filter = ("status",)
    search_fields = ("email",)


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("phone", "full_name", "phone_verified", "is_suspended", "referral_code")
    list_filter = ("phone_verified", "is_suspended", "preferred_channel", "language")
    search_fields = ("phone", "full_name", "email", "referral_code")
    readonly_fields = ("password",)


@admin.register(VerificationCode)
class VerificationCodeAdmin(admin.ModelAdmin):
    list_display = ("subject", "purpose", "attempts", "expires_at", "consumed_at")
    list_filter = ("purpose",)
    search_fields = ("subject",)


admin.site.register(TwoFactorBackupCode)
