from django.urls import path
from django.views.generic import TemplateView
from .password_reset import ResetConfirmView, ResetRequestView
from .views import ProfileView, avatar_view, settings_view, landing_view, login_view, dashboard_view, logout_view

urlpatterns = [
    path("", landing_view, name="home"),
    path("login/", login_view, name="login"),
    path("logout/", logout_view, name="logout"),
    path("dashboard/", dashboard_view, name="dashboard"),
    path("settings/", settings_view, name="settings"),
    path("avatar/<uuid:pk>/", avatar_view, name="avatar"),
    path("password-reset/", ResetRequestView.as_view(), name="password_reset"),
    path("password-reset/sent/", TemplateView.as_view(template_name="auth/password_reset_done.html"), name="password_reset_done"),
    path("password-reset/<uidb64>/<token>/", ResetConfirmView.as_view(), name="password_reset_confirm"),
    path("password-reset/complete/", TemplateView.as_view(template_name="auth/password_reset_complete.html"), name="password_reset_complete"),
    path('profile/', ProfileView.as_view(), name='profile'),
]

