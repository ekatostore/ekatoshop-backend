from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views_auth as v
from . import views_customer as vc
from .views_roles import RoleViewSet

app_name = "accounts"

urlpatterns = [
    # staff
    path("staff/login/", v.StaffLoginView.as_view(), name="staff-login"),
    path("staff/login/2fa/", v.StaffTwoFactorView.as_view(), name="staff-2fa"),
    path("staff/login/2fa/resend/", v.StaffTwoFactorResendView.as_view(),
         name="staff-2fa-resend"),
    path("staff/logout/", v.StaffLogoutView.as_view(), name="staff-logout"),
    path("staff/sessions/", v.StaffSessionsView.as_view(), name="staff-sessions"),
    path("staff/sessions/<uuid:session_id>/", v.StaffSessionDetailView.as_view(),
         name="staff-session-detail"),
    path("staff/sessions/revoke-others/", v.StaffRevokeOthersView.as_view(),
         name="staff-revoke-others"),
    path("staff/password-reset/", v.StaffPasswordResetRequestView.as_view(),
         name="staff-reset"),
    path("staff/password-reset/confirm/", v.StaffPasswordResetConfirmView.as_view(),
         name="staff-reset-confirm"),
    path("staff/invite/", v.StaffInviteCreateView.as_view(), name="staff-invite"),
    path("staff/invite/accept/", v.StaffInviteAcceptView.as_view(), name="staff-invite-accept"),
    path("staff/invite/<str:token>/", v.StaffInvitePreviewView.as_view(),
         name="staff-invite-preview"),
    path("staff/2fa/enable/", v.StaffTwoFAEnableView.as_view(), name="staff-2fa-enable"),
    path("staff/me/", v.StaffMeView.as_view(), name="staff-me"),
    # customer
    path("customer/signup/", vc.CustomerSignupView.as_view(), name="customer-signup"),
    path("customer/start/", vc.CustomerStartView.as_view(), name="customer-start"),
    path("customer/verify-phone/", vc.CustomerVerifyPhoneView.as_view(),
         name="customer-verify-phone"),
    path("customer/verify-phone/resend/", vc.CustomerVerifyResendView.as_view(),
         name="customer-verify-resend"),
    path("customer/me/", vc.CustomerMeView.as_view(), name="customer-me"),
    path("customer/login/", vc.CustomerPasswordLoginView.as_view(), name="customer-login"),
    path("customer/otp/request/", vc.CustomerOtpRequestView.as_view(), name="customer-otp-request"),
    path("customer/otp/verify/", vc.CustomerOtpVerifyView.as_view(), name="customer-otp-verify"),
    path("customer/password-reset/", vc.CustomerPasswordResetRequestView.as_view(),
         name="customer-reset"),
    path("customer/password-reset/options/", vc.CustomerResetOptionsView.as_view(),
         name="customer-reset-options"),
    path("customer/password-reset/verify/", vc.CustomerPasswordResetVerifyView.as_view(),
         name="customer-reset-verify"),
    path("customer/password-reset/confirm/", vc.CustomerPasswordResetConfirmView.as_view(),
         name="customer-reset-confirm"),
    path("customer/email/verify/", vc.CustomerEmailVerifyView.as_view(),
         name="customer-email-verify"),
    path("customer/email/send-verification/", vc.CustomerEmailSendVerificationView.as_view(),
         name="customer-email-send-verification"),
    path("customer/change-phone/", vc.ChangePhoneView.as_view(), name="customer-change-phone"),
    path("customer/change-phone/verify/", vc.ChangePhoneVerifyView.as_view(),
         name="customer-change-phone-verify"),
    path("customer/password-policy/", vc.PasswordPolicyView.as_view(),
         name="customer-password-policy"),
    path("customer/google/", vc.GoogleSignInView.as_view(), name="customer-google"),
    path("customer/google/send-code/", vc.GoogleSendCodeView.as_view(),
         name="customer-google-send-code"),
    path("customer/google/complete/", vc.GoogleCompleteView.as_view(),
         name="customer-google-complete"),
    path("customer/logout/", v.CustomerLogoutView.as_view(), name="customer-logout"),
    path("customer/sessions/", v.CustomerSessionsView.as_view(), name="customer-sessions"),
    path("customer/sessions/revoke-others/", v.CustomerRevokeOthersView.as_view(),
         name="customer-revoke-others"),
    path("customer/sessions/<uuid:session_id>/", v.CustomerSessionDetailView.as_view(),
         name="customer-session-detail"),
]

from . import views_staff as vs  # noqa: E402

urlpatterns += [
    path("staff/users/", vs.StaffUsersView.as_view(), name="staff-users"),
    path("staff/users/<uuid:staff_id>/role/", vs.StaffUserRoleView.as_view(),
         name="staff-user-role"),
    path("staff/users/<uuid:staff_id>/suspend/",
         vs.StaffUserStatusView.as_view(action_name="suspend"), name="staff-user-suspend"),
    path("staff/users/<uuid:staff_id>/reactivate/",
         vs.StaffUserStatusView.as_view(action_name="reactivate"),
         name="staff-user-reactivate"),
    path("staff/users/<uuid:staff_id>/sessions/", vs.StaffUserSessionsView.as_view(),
         name="staff-user-sessions"),
    path("staff/users/<uuid:staff_id>/sessions/revoke-all/", vs.StaffUserSessionsView.as_view(),
         name="staff-user-sessions-revoke-all"),
    path("staff/users/<uuid:staff_id>/sessions/<uuid:session_id>/",
         vs.StaffUserSessionDetailView.as_view(), name="staff-user-session-detail"),
    path("staff/invites/<uuid:invite_id>/resend/", vs.InviteResendView.as_view(),
         name="staff-invite-resend"),
    path("staff/invites/<uuid:invite_id>/", vs.InviteResendView.as_view(),
         name="staff-invite-cancel"),
]

router = DefaultRouter()
router.register("staff/roles", RoleViewSet, basename="staff-role")
urlpatterns += router.urls
