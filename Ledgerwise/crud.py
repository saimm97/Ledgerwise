"""Edit and delete screens for people who administer records.

Rules every screen here follows, so a mistake cannot quietly damage the books:

* the person needs the matching Django permission (``change_<model>`` / ``delete_<model>``), which a Role grants;
* the record must belong to the person's company (another company's record answers 404);
* a record that money or payslips already depend on is *locked*: it says why and what to do instead;
* delete is a two-step action (confirmation page, then POST) and shows what else will be removed with it;
* the change runs in one transaction, re-checking the lock rules after the row is locked.
"""
from django.contrib import messages
from django.db import transaction
from django.db.models import ProtectedError
from django.http import HttpResponseRedirect
from django.shortcuts import redirect
from django.views.generic import DeleteView, UpdateView

from .mixins import CompanyScopedMixin


class PermissionByActionMixin:
    """The permission is ``<app>.<action>_<model>``, taken from the view's model."""
    action = "change"

    @property
    def required_perm(self):
        meta = self.model._meta
        return f"{meta.app_label}.{self.action}_{meta.model_name}"


class AdminActionMixin(PermissionByActionMixin, CompanyScopedMixin):
    cancel_url_name = None          # where Cancel and a refused action go

    def get_cancel_url(self):
        obj = getattr(self, "object", None)
        return self.cancel_url_name and self.reverse_cancel(obj)

    def reverse_cancel(self, obj):
        from django.urls import reverse
        return reverse(self.cancel_url_name)


class CompanyUpdateView(AdminActionMixin, UpdateView):
    action = "change"
    template_name = "crud/form.html"
    heading = "Edit"

    def locked_reason(self, obj):
        """Return a sentence explaining why this record cannot be edited, or None."""
        return None

    def _guard(self, request):
        self.object = self.get_object()
        reason = self.locked_reason(self.object)
        if reason:
            messages.error(request, reason)
            return redirect(self.get_cancel_url() or "dashboard")
        return None

    def get(self, request, *args, **kwargs):
        return self._guard(request) or super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        return self._guard(request) or super().post(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(heading=self.heading, cancel_url=self.get_cancel_url(), subtitle=str(self.object))
        return context

    def form_valid(self, form):
        with transaction.atomic():
            response = super().form_valid(form)
        messages.success(self.request, "Saved.")
        return response

    def get_success_url(self):
        return self.get_cancel_url() or "/"


class CompanyDeleteView(AdminActionMixin, DeleteView):
    action = "delete"
    template_name = "crud/confirm_delete.html"
    heading = "Delete"

    def blocked_reason(self, obj):
        """Return a sentence explaining why this record cannot be deleted, or None."""
        return None

    def impact(self, obj):
        """Sentences listing what else is removed together with this record."""
        return []

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        obj = self.object
        context.update(heading=self.heading, subtitle=str(obj), blocked=self.blocked_reason(obj),
                       impact=self.impact(obj), cancel_url=self.get_cancel_url())
        return context

    def form_valid(self, form):
        with transaction.atomic():
            obj = self.get_queryset().select_for_update().get(pk=self.object.pk)
            reason = self.blocked_reason(obj)
            if reason:
                messages.error(self.request, reason)
                return HttpResponseRedirect(self.get_cancel_url() or "/")
            try:
                self.before_delete(obj)
                obj.delete()
            except ProtectedError:
                messages.error(self.request, "Other records still depend on this one, so it cannot be deleted.")
                return HttpResponseRedirect(self.get_cancel_url() or "/")
            self.after_delete(obj)
        messages.success(self.request, "Deleted.")
        return HttpResponseRedirect(self.get_success_url())

    def before_delete(self, obj):
        pass

    def after_delete(self, obj):
        pass

    def get_success_url(self):
        return self.get_cancel_url() or "/"


def plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"
