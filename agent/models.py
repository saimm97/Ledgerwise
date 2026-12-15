import uuid

from django.conf import settings
from django.db import models


class AgentStatus(models.TextChoices):
    OK = "ok", "Answered"
    BLOCKED = "blocked", "Not allowed or limited"
    ERROR = "error", "Failed"


class AgentLog(models.Model):
    """One question to the agent: who asked, which tools ran, what came back. Kept as an audit trail."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey("operations.Company", on_delete=models.CASCADE, related_name="agent_logs")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="agent_logs")
    question = models.TextField(max_length=1000)
    answer = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=AgentStatus.choices, default=AgentStatus.OK)
    tool_calls = models.JSONField(default=list, blank=True, help_text="Each tool the agent used: name, arguments, whether it worked.")
    provider = models.CharField(max_length=20, blank=True)
    model = models.CharField(max_length=80, blank=True)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    duration_ms = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["company", "created_at"])]

    @property
    def sources(self):
        return sorted({c["name"] for c in self.tool_calls if c.get("ok")})

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.question[:40]}"
