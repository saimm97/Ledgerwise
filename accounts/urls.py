from django.urls import path
from .views import ProfileView, avatar_view, settings_view, landing_view, login_view, dashboard_view, logout_view

urlpatterns = [
    path("", landing_view, name="home"),
    path("login/", login_view, name="login"),
    path("logout/", logout_view, name="logout"),
    path("dashboard/", dashboard_view, name="dashboard"),
    path("settings/", settings_view, name="settings"),
    path("avatar/<uuid:pk>/", avatar_view, name="avatar"),
    path('profile/', ProfileView.as_view(), name='profile'),
]

