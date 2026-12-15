from django.contrib import messages
from django.shortcuts import redirect
from django.views.generic import TemplateView

from Ledgerwise.mixins import SecureViewMixin

from . import llm, service, tools
from .models import AgentLog

QUICK_QUESTIONS = [
    "What is our projection for this month?",
    "Which clients pay late?",
    "Which invoices are overdue?",
    "How has our margin been over the last 6 months?",
    "Are there open shortfall alerts?",
]


class AgentChatView(SecureViewMixin, TemplateView):
    """Ask a question in plain English, or press one of the ready-made questions. Everyone sees only their own history."""
    template_name = "agent/chat.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        try:
            llm.configured_provider()
            notice = ""
        except llm.AgentUnavailable as exc:
            notice = str(exc)
        context.update(
            logs=AgentLog.objects.filter(company=self.request.user.company_id, user=self.request.user)[:10],
            notice=notice, has_tools=bool(tools.tools_for(self.request.user)), quick_questions=QUICK_QUESTIONS)
        return context

    def post(self, request, *args, **kwargs):
        log = service.ask(request.user, request.POST.get("question", ""))
        if log.status != "ok":
            messages.warning(request, log.answer)
        return redirect("agent-chat")
