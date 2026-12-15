from django.urls import path

from . import views

urlpatterns = [
    path("", views.AgentChatView.as_view(), name="agent-chat"),
]
