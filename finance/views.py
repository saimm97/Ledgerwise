from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q, Sum
from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, ListView, TemplateView, UpdateView
from weasyprint import HTML

from Ledgerwise.mixins import (
    FINANCE_MANAGER_PERM,
    SecureViewMixin,
    get_profile,
    secure_view,
)
from operations.models import Project

from .forms import (
    CompanyExpenseForm,
    ExpenseForm,
    MonthlyTargetForm,
    OverheadForm,
    PaymentAccountForm,
    ShortfallAlertForm,
    PaymentForm,
    ProjectPaymentInvoiceForm,
)
from .models import (
    Expense,
    ExpenseStatus,
    Invoice,
    InvoiceItem,
    InvoiceStatus,
    Payment,
    MonthlyTarget,
    Overhead,
    OverheadCategory,
    PaymentAccount,
    ShortfallAlert,
    ShortfallStatus,
    PaymentMethod,
    PaymentMode,
    PaymentStatus,
    ProjectPaymentInvoice,
)
from .currencies import CURRENCY_CHOICES
from .filters import (
    EXPENSE_SORTS,
    INVOICE_SORTS,
    PAYMENT_SORTS,
    currency_totals,
    filter_company_invoices,
    filter_expenses,
    filter_invoices,
    filter_overheads,
    filter_payment_accounts,
    filter_payments,
)
from .models import ExpenseCategory
from .tasks import send_invoice_email, send_payment_invoice_email
from Ledgerwise.exports import FORMATS, ExportMixin, col, export_response, serial_col, requested_format
from Ledgerwise.filtering import active_count, filter_bar, query_string
from workforce.models import EmployeeProfile

# --------------------------------------------------------------------------- helpers

def _visible_expenses(user, queryset):
    """Finance managers see every expense of their company; everyone else sees only their own
    expenses and the ones on projects they manage."""
    if user.has_perm(FINANCE_MANAGER_PERM):
        return queryset
    profile = get_profile(user)
    if profile is None:
        return queryset.none()
    return queryset.filter(Q(employee=profile) | Q(project__project_manager=profile))


def _person(user):
    return (user.get_full_name() or user.email) if user else ""


class ExpenseFilterMixin(ExportMixin):
    """Filter bar and CSV/Excel/PDF export for the expense lists. Subclasses say whether the project filter applies."""
    with_project = True
    paginate_by = 25
    export_title = "Expenses"
    export_name = "expenses"

    def get_export_columns(self):
        columns = [
            serial_col(), col("Date", "expense_date", "date"),
            col("Employee", lambda e: _person(e.employee.user)), col("Designation", "employee.job_title"),
        ]
        if self.with_project:
            columns.append(col("Project", "project.name"))
        return columns + [
            col("Category", "category.name"), col("Description", "description"), col("Amount", "amount", "money"),
            col("Currency", "currency"), col("Status", "get_status_display"), col("Approved by", lambda e: _person(e.approved_by)),
            col("Approved on", "approved_at", "date"), col("Invoice no", "invoice.invoice_no"),
        ]

    def get_export_rows(self):
        return self.get_queryset().select_related("approved_by")

    def base_queryset(self):
        raise NotImplementedError

    def get_queryset(self):
        queryset, self.filters = filter_expenses(self.base_queryset(), self.request.GET, with_project=self.with_project)
        for problem in self.filters.errors:
            messages.warning(self.request, problem)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        company_id = self.request.user.company_id
        user = self.request.user
        context.update(
            filter_values={k: self.request.GET.get(k, "") for k in (
                "q", "status", "category", "employee", "project", "currency", "date_from", "date_to",
                "amount_min", "amount_max", "designation", "approver", "invoiced", "approved_from", "approved_to", "sort")} | {"sort": self.request.GET.get("sort") or "newest"},
            filters_active=active_count(self.request.GET),
            query_string=query_string(self.request.GET),
            result_count=context["paginator"].count if context.get("paginator") else len(context["expenses"]),
            approvers=get_user_model().objects.filter(company_id=company_id, approved_expenses__isnull=False).distinct().order_by("email"),
            statuses=ExpenseStatus.choices,
            sorts=[(k, v[0]) for k, v in EXPENSE_SORTS.items()],
            categories=ExpenseCategory.objects.filter(company_id=company_id),
            show_project_filter=self.with_project,
            show_status=getattr(self, "show_status", True),
            can_filter_employee=user.has_perm(FINANCE_MANAGER_PERM),
            currencies=sorted({c for c in self.base_queryset().values_list("currency", flat=True) if c}),
            page_total=sum((e.amount for e in context["expenses"]), 0),
        )
        if self.with_project:
            context["projects"] = Project.objects.filter(company_id=company_id).order_by("name")
        if context["can_filter_employee"]:
            context["employees"] = EmployeeProfile.objects.filter(company_id=company_id).select_related("user").order_by("user__first_name", "user__email")
        return context


def _approvable_expenses(user, *, with_project):
    """Submitted expenses this user may decide on: never their own, and never another company's.

    Project expenses: the project's manager, or a finance manager.
    Company expenses (no project): finance managers only (the view enforces the permission).
    """
    queryset = (
        Expense.objects.filter(
            company=user.company_id,
            status=ExpenseStatus.SUBMITTED,
            project__isnull=not with_project,
        )
        .exclude(employee__user=user)
        .select_related("employee__user", "project", "category")
    )
    if with_project and not user.has_perm(FINANCE_MANAGER_PERM):
        profile = get_profile(user)
        return queryset.filter(project__project_manager=profile) if profile else queryset.none()
    return queryset


def _create_expense_invoice(expense, prefix, user, *, label, **extra):
    today = timezone.now().date()
    invoice = Invoice.objects.create(
        company=expense.company,
        expense=expense,
        invoice_no=f"{prefix}-{timezone.now().timestamp()}",
        issue_date=today,
        due_date=today + timedelta(days=5),
        subtotal=expense.amount,
        created_by=user,
        **extra,
    )
    InvoiceItem.objects.create(
        invoice=invoice,
        description=expense.description or label,
        category=expense.category.name if expense.category else "",
        quantity=1,
        unit_price=expense.amount,
    )
    return invoice


# --------------------------------------------------------------------------- expenses

class ExpenseCreateView(SecureViewMixin, CreateView):
    model = Expense
    form_class = ExpenseForm
    template_name = "finance/expense_form.html"
    success_url = reverse_lazy("expense-list")
    require_profile = True

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        expense = form.save(commit=False)
        expense.company = self.company
        expense.employee = self.profile
        expense.currency = self.company.currency
        expense.save()
        self.object = expense  # get_success_url() reads it
        messages.success(self.request, "Expense submitted successfully.")
        return HttpResponseRedirect(self.get_success_url())


class ExpenseListView(ExpenseFilterMixin, SecureViewMixin, ListView):
    model = Expense
    template_name = "finance/expense_list.html"
    context_object_name = "expenses"
    with_project = True

    def base_queryset(self):
        queryset = Expense.objects.filter(company=self.request.user.company_id, project__isnull=False)
        return _visible_expenses(self.request.user, queryset).select_related("employee__user", "project", "category")


class ExpenseApprovalListView(ExpenseFilterMixin, SecureViewMixin, ListView):
    model = Expense
    template_name = "finance/expense_approval_list.html"
    context_object_name = "expenses"
    with_project = True
    show_status = False         # every row here is waiting for a decision

    def base_queryset(self):
        return _approvable_expenses(self.request.user, with_project=True)


class ExpenseReviewMixin(SecureViewMixin):
    """Approve or reject one submitted expense, exactly once.

    The decision is made under a row lock and only while the expense is still "submitted",
    so a double click or a second reviewer cannot create a second invoice or flip a decision.
    """
    model = Expense
    fields = ("status",)
    with_project = True

    def get_queryset(self):
        return _approvable_expenses(self.request.user, with_project=self.with_project)

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields["status"].choices = [
            (ExpenseStatus.APPROVED.value, ExpenseStatus.APPROVED.label),
            (ExpenseStatus.REJECTED.value, ExpenseStatus.REJECTED.label),
        ]
        return form

    def on_approved(self, expense):
        """Hook: runs inside the transaction once an expense is approved."""

    def form_valid(self, form):
        with transaction.atomic():
            expense = (
                Expense.objects.select_for_update(of=("self",))
                .select_related("company", "project__client", "category")
                .get(pk=self.object.pk)
            )
            if expense.status != ExpenseStatus.SUBMITTED:
                messages.error(self.request, "This expense has already been reviewed.")
                return HttpResponseRedirect(self.get_success_url())
            expense.status = form.cleaned_data["status"]
            expense.approved_by = self.request.user
            expense.approved_at = timezone.now()
            expense.save()
            if expense.status == ExpenseStatus.APPROVED:
                self.on_approved(expense)
        messages.success(self.request, f"Expense {expense.status} successfully.")
        return HttpResponseRedirect(self.get_success_url())


class ExpenseApprovalUpdateView(ExpenseReviewMixin, UpdateView):
    template_name = "finance/expense_approval_update.html"
    success_url = reverse_lazy("expense_approval_list")

    def on_approved(self, expense):
        client = expense.project.client
        if not (client and client.email):
            return
        invoice = _create_expense_invoice(
            expense, "INV", self.request.user, label="Project Expense",
            client=client, project=expense.project, status=InvoiceStatus.SENT,
        )
        # Only queue the email once the invoice is safely committed.
        transaction.on_commit(lambda: send_invoice_email.delay(str(invoice.id)))


# --------------------------------------------------------------------------- company expenses

class CompanyExpenseCreateView(SecureViewMixin, CreateView):
    model = Expense
    form_class = CompanyExpenseForm
    template_name = "finance/company_expense_form.html"
    success_url = reverse_lazy("company-expense-list")
    require_profile = True

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        expense = form.save(commit=False)
        expense.company = self.company
        expense.employee = self.profile
        expense.currency = self.company.currency
        expense.save()
        self.object = expense  # get_success_url() reads it
        messages.success(self.request, "Company expense submitted successfully.")
        return HttpResponseRedirect(self.get_success_url())


class CompanyExpenseListView(ExpenseFilterMixin, SecureViewMixin, ListView):
    model = Expense
    template_name = "finance/company_expense_list.html"
    context_object_name = "expenses"
    with_project = False

    def base_queryset(self):
        queryset = Expense.objects.filter(company=self.request.user.company_id, project__isnull=True)
        return _visible_expenses(self.request.user, queryset).select_related("employee__user", "category")


class CompanyExpenseApprovalListView(ExpenseFilterMixin, SecureViewMixin, ListView):
    model = Expense
    template_name = "finance/company_expense_approval_list.html"
    context_object_name = "expenses"
    required_perm = FINANCE_MANAGER_PERM
    with_project = False
    show_status = False

    def base_queryset(self):
        return _approvable_expenses(self.request.user, with_project=False)


class CompanyExpenseApprovalUpdateView(ExpenseReviewMixin, UpdateView):
    template_name = "finance/company_expense_approval_update.html"
    success_url = reverse_lazy("company-expense-approval-list")
    required_perm = FINANCE_MANAGER_PERM
    with_project = False

    def on_approved(self, expense):
        _create_expense_invoice(expense, "COMP", self.request.user, label="Company Expense", client=None, project=None)


class CompanyExpenseAccountantListView(ExpenseFilterMixin, SecureViewMixin, ListView):
    model = Expense
    template_name = "finance/company_expense_accountant_list.html"
    context_object_name = "expenses"
    required_perm = FINANCE_MANAGER_PERM
    with_project = True
    show_status = False         # only approved expenses are listed

    def base_queryset(self):
        return (
            Expense.objects.filter(company=self.request.user.company_id, status=ExpenseStatus.APPROVED)
            .select_related("employee__user", "category", "project", "invoice")
        )


class ExpenseInvoiceView(SecureViewMixin, View):
    required_perm = FINANCE_MANAGER_PERM

    def get(self, request, expense_id):
        expense = get_object_or_404(Expense, id=expense_id, company=request.user.company_id)
        invoice = Invoice.objects.filter(expense=expense).first()
        if not invoice:
            raise Http404("No invoice found for this expense.")
        html = render_to_string("finance/invoice_detail.html", {"expense": expense, "invoice": invoice})
        return HttpResponse(html)


class ExpenseInvoiceDownloadView(SecureViewMixin, View):
    required_perm = FINANCE_MANAGER_PERM

    def get(self, request, expense_id):
        expense = get_object_or_404(Expense, id=expense_id, company=request.user.company_id)
        invoice = getattr(expense, "invoice", None)
        if not invoice:
            raise Http404("No invoice found for this expense.")

        html_string = render_to_string("finance/invoice_detail_download.html", {"expense": expense, "invoice": invoice})
        response = HttpResponse(HTML(string=html_string).write_pdf(), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="Invoice-{invoice.invoice_no}.pdf"'
        return response


# --------------------------------------------------------------------------- reports

class ReportView(SecureViewMixin, TemplateView):
    """Company-wide figures: finance managers only, and only their own company's data.

    Revenue is money actually received (confirmed client payments); expenses and project
    spend count only approved expenses.
    """
    template_name = "finance/report.html"
    required_perm = FINANCE_MANAGER_PERM

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        company = self.company
        client_invoices = ProjectPaymentInvoice.objects.filter(company=company)
        approved = Expense.objects.filter(company=company, status=ExpenseStatus.APPROVED)

        projects_budget = []
        for project in Project.objects.filter(company=company).annotate(
            spent=Sum("expenses__amount", filter=Q(expenses__status=ExpenseStatus.APPROVED))
        ):
            spent = project.spent or 0
            budget = project.budget or 0
            projects_budget.append({
                "name": project.name,
                "spent": spent,
                "budget": budget,
                "spent_pct": int((spent / budget) * 100) if budget > 0 else 0,
            })

        context.update(
            total_revenue=Payment.objects.filter(
                company=company, status=PaymentStatus.CONFIRMED
            ).aggregate(total=Sum("amount"))["total"] or 0,
            total_expenses=approved.aggregate(total=Sum("amount"))["total"] or 0,
            paid_invoices_count=sum(1 for inv in client_invoices if inv.effective_status == InvoiceStatus.PAID),
            overdue_count=sum(1 for inv in client_invoices if inv.effective_status == InvoiceStatus.OVERDUE),
            projects_budget=projects_budget,
            recent_invoices=[
                {
                    "number": inv.invoice_no,
                    "client_name": inv.project.client.name if inv.project.client else "-",
                    "amount": inv.total_amount,
                    "status": inv.effective_status_display,
                    "issue_date": inv.issue_date,
                }
                for inv in client_invoices.select_related("project__client").order_by("-issue_date")[:5]
            ],
        )
        return context


report_view = ReportView.as_view()


# --------------------------------------------------------------------------- invoices per company

def _own_company_or_404(request, company_id):
    """The URL carries a company id; it must be the signed-in user's own company."""
    if company_id != request.user.company_id:
        raise Http404("Company not found.")
    return request.user.company


@secure_view(perm=FINANCE_MANAGER_PERM)
def company_invoices_view(request, company_id):
    company = _own_company_or_404(request, company_id)
    invoices, filters = filter_company_invoices(Invoice.objects.filter(company=company).select_related("project", "client"), request.GET)
    for problem in filters.errors:
        messages.warning(request, problem)
    fmt = requested_format(request)
    if fmt:
        return export_response(fmt, title="Invoices", name="invoices", params=request.GET, rows=invoices, columns=[
            serial_col(), col("Invoice no", "invoice_no"), col("Project", "project.name"), col("Client", "client.name"),
            col("Issued", "issue_date", "date"), col("Due", "due_date", "date"), col("Subtotal", "subtotal", "money"),
            col("Tax", "tax_amount", "money"), col("Discount", "discount_amount", "money"), col("Total", "total_amount", "money"),
            col("Status", "get_status_display")])
    projects = company.projects.all()
    context = {
        "export_formats": FORMATS,
        "company": company,
        "projects": projects,
        "invoices": invoices,
        "selected_project_id": request.GET.get("project", ""),
        "filter_bar": filter_bar(request.GET, [
            {"name": "q", "label": "Search", "kind": "search", "placeholder": "Invoice no, project, client, notes", "wide": True},
            {"name": "project", "label": "Project", "kind": "select", "empty": "All projects", "options": [(p.pk, p.name) for p in projects]},
            {"name": "status", "label": "Status", "kind": "select", "empty": "Any status", "options": InvoiceStatus.choices},
            {"name": "issued_from", "label": "Issued from", "kind": "date", "advanced": True},
            {"name": "issued_to", "label": "Issued to", "kind": "date", "advanced": True},
            {"name": "due_from", "label": "Due from", "kind": "date", "advanced": True},
            {"name": "due_to", "label": "Due to", "kind": "date", "advanced": True},
            {"name": "amount_min", "label": "Amount from", "kind": "number", "advanced": True},
            {"name": "amount_max", "label": "Amount to", "kind": "number", "advanced": True},
        ]),
    }
    return render(request, "finance/project_invoices.html", context)


@secure_view(perm=FINANCE_MANAGER_PERM)
def select_project_invoices(request, company_id):
    company = _own_company_or_404(request, company_id)
    return render(request, "finance/select_project.html", {"company": company, "projects": company.projects.all()})


# --------------------------------------------------------------------------- client billing

class ProjectPaymentInvoiceListView(ExportMixin, SecureViewMixin, ListView):
    model = ProjectPaymentInvoice
    template_name = "finance/project_payment_invoice_list.html"
    context_object_name = "invoices"
    required_perm = FINANCE_MANAGER_PERM
    export_title = "Client billing"
    export_name = "client-billing"
    export_columns = [
        serial_col(), col("Invoice no", "invoice_no"), col("Project", "project.name"), col("Client", "project.client.name"),
        col("Issued", "issue_date", "date"), col("Due", "due_date", "date"), col("Currency", "currency"),
        col("Amount", "total_amount", "money"), col("Paid", "paid", "money"), col("Balance due", "balance", "money"),
        col("Pay to", "payment_account.name"),
        col("Status", "state"), col("Sent to client", "invoice_sent", "bool"), col("Description", "description"),
    ]

    paginate_by = 25

    def get_queryset(self):
        base = (
            ProjectPaymentInvoice.objects.filter(company=self.request.user.company_id)
            .select_related("project__client", "payment_account")
        )
        queryset, self.filters = filter_invoices(base, self.request.GET)
        self.filtered = queryset
        for problem in self.filters.errors:
            messages.warning(self.request, problem)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        company_id = self.request.user.company_id
        from operations.models import Client
        keys = ("q", "project", "client", "status", "currency", "issued_from", "issued_to", "due_from", "due_to",
                "amount_min", "amount_max", "outstanding", "sent", "sort")
        context.update(
            filter_values={k: self.request.GET.get(k, "") for k in keys} | {"sort": self.request.GET.get("sort") or "newest"},
            filters_active=active_count(self.request.GET),
            query_string=query_string(self.request.GET),
            result_count=context["paginator"].count,
            projects=Project.objects.filter(company_id=company_id).order_by("name"),
            clients=Client.objects.filter(company_id=company_id).order_by("name"),
            statuses=InvoiceStatus.choices,
            sorts=[(k, v[0]) for k, v in INVOICE_SORTS.items()],
            currency_choices=CURRENCY_CHOICES,
            totals=currency_totals(self.filtered),
        )
        return context


class ProjectPaymentInvoiceCreateView(SecureViewMixin, CreateView):
    model = ProjectPaymentInvoice
    form_class = ProjectPaymentInvoiceForm
    template_name = "finance/project_payment_invoice_form.html"
    required_perm = FINANCE_MANAGER_PERM

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        invoice = form.save(commit=False)
        invoice.company = self.company
        invoice.created_by = self.request.user
        invoice.invoice_no = f"INV-{timezone.now().timestamp()}"
        invoice.issue_date = timezone.now().date()
        invoice.save()
        transaction.on_commit(lambda: send_payment_invoice_email.delay(str(invoice.id)))
        messages.success(self.request, "Project Payment Invoice created and emailed.")
        return redirect("project-payment-invoice-list")


class PaymentCreateView(SecureViewMixin, View):
    template_name = "finance/payment_form.html"
    required_perm = FINANCE_MANAGER_PERM

    def get_invoice(self, pk):
        return get_object_or_404(ProjectPaymentInvoice, id=pk, company=self.request.user.company_id)

    def get(self, request, pk):
        invoice = self.get_invoice(pk)
        return render(request, self.template_name, {"form": PaymentForm(invoice=invoice), "invoice": invoice})

    def post(self, request, pk):
        with transaction.atomic():
            # Lock the invoice, so two payments recorded at the same moment cannot both fit.
            invoice = get_object_or_404(
                ProjectPaymentInvoice.objects.select_for_update(), id=pk, company=request.user.company_id
            )
            form = PaymentForm(request.POST, invoice=invoice)

            if form.is_valid():
                payment = form.save(commit=False)
                payment.created_by = request.user
                payment.received_by = request.user
                if payment.status == PaymentStatus.CONFIRMED and not payment.paid_at:
                    payment.paid_at = timezone.now()
                payment.save()
                messages.success(request, "Payment recorded successfully.")
                return redirect("project-payment-invoice-list")

        return render(request, self.template_name, {"form": form, "invoice": invoice})


@secure_view(perm=FINANCE_MANAGER_PERM)
def project_invoice_payments(request, invoice_id):
    invoice = get_object_or_404(ProjectPaymentInvoice, id=invoice_id, company=request.user.company_id)
    payments, filters = filter_payments(invoice.payments.select_related("payment_account", "received_by"), request.GET)
    for problem in filters.errors:
        messages.warning(request, problem)
    fmt = requested_format(request)
    if fmt:
        return export_response(fmt, title=f"Payments for invoice {invoice.invoice_no}", name=f"payments-{invoice.invoice_no}", params=request.GET,
                               rows=payments.select_related("received_by"), columns=[
            serial_col(), col("Paid on", "paid_at", "date"), col("Amount", "amount", "money"), col("Currency", "currency"),
            col("Status", "get_status_display"), col("Method", "get_payment_method_display"), col("Reference", "transaction_ref"),
            col("Received by", lambda p: _person(p.received_by))])
    bar = filter_bar(request.GET, [
        {"name": "q", "label": "Reference", "kind": "search", "placeholder": "Transaction reference", "wide": True},
        {"name": "status", "label": "Status", "kind": "select", "empty": "Any status", "options": PaymentStatus.choices},
        {"name": "method", "label": "Method", "kind": "select", "empty": "Any method", "options": PaymentMethod.choices},
        {"name": "date_from", "label": "Paid from", "kind": "date", "advanced": True},
        {"name": "date_to", "label": "Paid to", "kind": "date", "advanced": True},
        {"name": "amount_min", "label": "Amount from", "kind": "number", "advanced": True},
        {"name": "amount_max", "label": "Amount to", "kind": "number", "advanced": True},
        {"name": "sort", "label": "Sort by", "kind": "select", "empty": "Newest first", "options": [(k, v[0]) for k, v in PAYMENT_SORTS.items() if k != "newest"], "advanced": True},
    ])
    return render(request, "finance/project_invoice_payments.html", {"invoice": invoice, "payments": payments, "filter_bar": bar, "export_formats": FORMATS})


# --------------------------------------------------------------------------- payment accounts

class PaymentAccountListView(ExportMixin, SecureViewMixin, ListView):
    """Where the company gets paid. Account numbers are masked here; only people who may edit accounts see them in full."""
    model = PaymentAccount
    template_name = "finance/payment_account_list.html"
    context_object_name = "accounts"
    required_perm = FINANCE_MANAGER_PERM
    paginate_by = 25
    export_title = "Payment accounts"
    export_name = "payment-accounts"
    export_columns = [
        serial_col(), col("Name", "name"), col("Mode", "get_mode_display"), col("Currency", "currency"),
        col("Bank", "bank_name"), col("Account title", "account_title"), col("Account number", "masked_number"),
        col("Active", "is_active", "bool"), col("Invoices", "invoice_count", "number"),
    ]

    def get_queryset(self):
        from django.db.models import Count
        base = PaymentAccount.objects.filter(company=self.request.user.company_id).annotate(invoice_count=Count("invoices", distinct=True))
        queryset, self.filters = filter_payment_accounts(base, self.request.GET)
        for problem in self.filters.errors:
            messages.warning(self.request, problem)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["filter_bar"] = filter_bar(self.request.GET, [
            {"name": "q", "label": "Search", "kind": "search", "placeholder": "Name, bank or account title", "wide": True},
            {"name": "mode", "label": "Mode", "kind": "select", "empty": "Any mode", "options": PaymentMode.choices},
            {"name": "currency", "label": "Currency", "kind": "select", "empty": "Any currency", "options": CURRENCY_CHOICES},
            {"name": "active", "label": "Status", "kind": "select", "empty": "Any", "options": [("yes", "Active"), ("no", "Inactive")]},
        ])
        context.update(result_count=context["paginator"].count, filters_active=active_count(self.request.GET),
                       query_string=query_string(self.request.GET))
        return context


class PaymentAccountCreateView(SecureViewMixin, CreateView):
    model = PaymentAccount
    form_class = PaymentAccountForm
    template_name = "crud/form.html"
    required_perm = FINANCE_MANAGER_PERM

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["company_id"] = self.request.user.company_id
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(heading="Add payment account", subtitle="Where a client should pay, and where the money lands.",
                       cancel_url=reverse_lazy("payment-account-list"))
        return context

    def form_valid(self, form):
        form.instance.company = self.company
        response = super().form_valid(form)
        messages.success(self.request, "Payment account added.")
        return response

    def get_success_url(self):
        return reverse_lazy("payment-account-list")


# --------------------------------------------------------------------------- edit and delete (administrators)
# Permissions come from the Role: ``change_*`` / ``delete_*`` on the model. See Ledgerwise/crud.py for the rules.

from Ledgerwise.crud import CompanyDeleteView, CompanyUpdateView, plural  # noqa: E402


class ExpenseUpdateView(CompanyUpdateView):
    model = Expense
    heading = "Edit expense"

    def get_form_class(self):
        return ExpenseForm if self.object.project_id else CompanyExpenseForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.object.employee.user      # the form limits projects and categories to the submitter's
        return kwargs

    def get_cancel_url(self):
        obj = getattr(self, "object", None)
        return reverse_lazy("expense-list" if obj and obj.project_id else "company-expense-list")

    def locked_reason(self, expense):
        if hasattr(expense, "invoice"):
            return ("This expense was approved and an invoice was issued for it, so it is locked. "
                    "Raise a new expense to correct it.")
        return None


class ExpenseDeleteView(CompanyDeleteView):
    model = Expense
    heading = "Delete expense"

    def get_cancel_url(self):
        obj = getattr(self, "object", None)
        return reverse_lazy("expense-list" if obj and obj.project_id else "company-expense-list")

    def blocked_reason(self, expense):
        if hasattr(expense, "invoice"):
            return ("This expense has an invoice, so deleting it would erase a financial record. "
                    "Raise a new expense to correct it.")
        return None


class ProjectPaymentInvoiceUpdateView(CompanyUpdateView):
    """Fix a client invoice. Once payments exist only the due date and description may change,
    because the amount and currency are what those payments were measured against."""
    model = ProjectPaymentInvoice
    form_class = ProjectPaymentInvoiceForm
    heading = "Edit client invoice"
    cancel_url_name = "project-payment-invoice-list"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        if self.object.payments.exists():
            for name in list(form.fields):
                if name not in ("due_date", "description"):
                    form.fields[name].disabled = True
        return form

    def form_valid(self, form):
        response = super().form_valid(form)
        self.object.update_payment_status()
        return response


class ProjectPaymentInvoiceDeleteView(CompanyDeleteView):
    model = ProjectPaymentInvoice
    heading = "Delete client invoice"
    cancel_url_name = "project-payment-invoice-list"

    def blocked_reason(self, invoice):
        if invoice.payments.exists():
            return "Payments were recorded against this invoice. Delete those payments first if they were entered by mistake."
        return None


class PaymentUpdateView(CompanyUpdateView):
    model = Payment
    heading = "Edit payment"

    def get_form(self, form_class=None):
        return PaymentForm(**self.get_form_kwargs())

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["invoice"] = self.object.invoice
        return kwargs

    def get_cancel_url(self):
        obj = getattr(self, "object", None)
        return reverse_lazy("project-invoice-payments", args=[obj.invoice_id]) if obj and obj.invoice_id else reverse_lazy("project-payment-invoice-list")

    def post(self, request, *args, **kwargs):
        # Lock the invoice first, so an edit and a new payment cannot both squeeze under the total.
        with transaction.atomic():
            payment = get_object_or_404(Payment, pk=kwargs["pk"], company=request.user.company_id)
            if payment.invoice_id:
                ProjectPaymentInvoice.objects.select_for_update().get(pk=payment.invoice_id)
            return super().post(request, *args, **kwargs)


class PaymentDeleteView(CompanyDeleteView):
    model = Payment
    heading = "Delete payment"

    def get_cancel_url(self):
        obj = getattr(self, "object", None)
        return reverse_lazy("project-invoice-payments", args=[obj.invoice_id]) if obj and obj.invoice_id else reverse_lazy("project-payment-invoice-list")

    def before_delete(self, payment):
        self._invoice = payment.invoice

    def after_delete(self, payment):
        if self._invoice:
            self._invoice.update_payment_status()


class PaymentAccountUpdateView(CompanyUpdateView):
    model = PaymentAccount
    form_class = PaymentAccountForm
    heading = "Edit payment account"
    cancel_url_name = "payment-account-list"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["company_id"] = self.request.user.company_id
        return kwargs


class PaymentAccountDeleteView(CompanyDeleteView):
    model = PaymentAccount
    heading = "Delete payment account"
    cancel_url_name = "payment-account-list"

    def blocked_reason(self, account):
        if account.invoices.exists() or account.payments.exists():
            return ("Invoices or payments use this account, so deleting it would erase part of the record. "
                    "Untick Active instead to stop offering it on new invoices.")
        return None


# --------------------------------------------------------------------------- targets and shortfall alerts

class MonthlyTargetListView(ExportMixin, SecureViewMixin, ListView):
    """Monthly landed targets next to what was actually invoiced and received."""
    model = MonthlyTarget
    template_name = "finance/target_list.html"
    context_object_name = "targets"
    required_perm = FINANCE_MANAGER_PERM
    paginate_by = 25
    export_title = "Monthly targets"
    export_name = "monthly-targets"
    export_columns = [
        serial_col(), col("Month", lambda t: t.month.strftime("%B %Y")), col("Currency", "currency"),
        col("Target", "amount", "number"), col("Invoiced", "invoiced", "number"), col("Landed", "landed", "number"),
        col("Gap (landed minus target)", "gap", "number"),
    ]

    def get_queryset(self):
        queryset = MonthlyTarget.objects.filter(company=self.request.user.company_id)
        year = self.request.GET.get("year", "").strip()
        if year.isdigit():
            queryset = queryset.filter(month__year=int(year))
        elif year:
            messages.warning(self.request, "The year must be a number.")
        return queryset

    def decorate(self, rows):
        """Add invoiced, landed, gap and the alert (if any) to each target, using one query per currency."""
        from Ledgerwise import analytics
        rows = list(rows)
        company = self.request.user.company
        by_currency = {}
        for target in rows:
            by_currency.setdefault(target.currency, []).append(target.month)
        totals = {cur: analytics.monthly_totals(company, months, cur) for cur, months in by_currency.items()}
        alerts = {a.month: a for a in ShortfallAlert.objects.filter(company=company)}
        for target in rows:
            got = totals[target.currency][target.month]
            target.invoiced, target.landed = got["invoiced"], got["landed"]
            target.gap = round(target.landed - float(target.amount), 2)
            target.alert = alerts.get(target.month)
            target.closed = analytics.month_is_closed(target.month)
        return rows

    def get_export_rows(self):
        return self.decorate(self.get_queryset())

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["targets"] = self.decorate(context["targets"])
        context["filter_bar"] = filter_bar(self.request.GET, [
            {"name": "year", "label": "Year", "kind": "search", "placeholder": "e.g. 2026"},
        ])
        context.update(result_count=context["paginator"].count, filters_active=active_count(self.request.GET),
                       query_string=query_string(self.request.GET))
        return context


class MonthlyTargetCreateView(SecureViewMixin, CreateView):
    model = MonthlyTarget
    form_class = MonthlyTargetForm
    template_name = "crud/form.html"
    required_perm = FINANCE_MANAGER_PERM
    success_url = reverse_lazy("target-list")

    def get_initial(self):
        return {"month": timezone.localdate().replace(day=1)}

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["company_id"] = self.request.user.company_id
        return kwargs

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        messages.success(self.request, "Target saved.")
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(heading="Add monthly target", cancel_url=reverse_lazy("target-list"),
                       subtitle="How much money you want to have landed (received) in the month, in your company currency.")
        return context


class MonthlyTargetUpdateView(SecureViewMixin, UpdateView):
    model = MonthlyTarget
    form_class = MonthlyTargetForm
    template_name = "crud/form.html"
    required_perm = FINANCE_MANAGER_PERM
    success_url = reverse_lazy("target-list")

    def get_queryset(self):
        return MonthlyTarget.objects.filter(company=self.request.user.company_id)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["company_id"] = self.request.user.company_id
        return kwargs

    def form_valid(self, form):
        messages.success(self.request, "Target saved.")
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(heading="Edit monthly target", cancel_url=reverse_lazy("target-list"), subtitle=str(self.object))
        return context


class MonthlyTargetDeleteView(CompanyDeleteView):
    model = MonthlyTarget
    heading = "Delete monthly target"
    cancel_url_name = "target-list"

    def blocked_reason(self, target):
        if target.alerts.exists():
            return "A shortfall alert was raised from this target, so it is part of the record. Edit the amount instead."
        return None


class ShortfallAlertListView(ExportMixin, SecureViewMixin, ListView):
    model = ShortfallAlert
    template_name = "finance/shortfall_alert_list.html"
    context_object_name = "alerts"
    required_perm = FINANCE_MANAGER_PERM
    paginate_by = 25
    export_title = "Shortfall alerts"
    export_name = "shortfall-alerts"
    export_columns = [
        serial_col(), col("Month", lambda a: a.month.strftime("%B %Y")), col("Currency", "currency"),
        col("Target", "target_amount", "number"), col("Landed", "landed_amount", "number"),
        col("Invoiced", "invoiced_amount", "number"), col("Shortfall", "shortfall", "number"),
        col("Status", "get_status_display"), col("Note", "note"),
    ]

    def get_queryset(self):
        queryset = ShortfallAlert.objects.filter(company=self.request.user.company_id)
        status = self.request.GET.get("status", "").strip()
        if status in ShortfallStatus.values:
            queryset = queryset.filter(status=status)
        elif status:
            messages.warning(self.request, "That status is not recognised, so it was ignored.")
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["filter_bar"] = filter_bar(self.request.GET, [
            {"name": "status", "label": "Status", "kind": "select", "empty": "Any status", "options": ShortfallStatus.choices},
        ])
        context.update(result_count=context["paginator"].count, filters_active=active_count(self.request.GET),
                       query_string=query_string(self.request.GET))
        return context


class ShortfallAlertUpdateView(SecureViewMixin, UpdateView):
    """Explain why a month fell short and track it to resolved."""
    model = ShortfallAlert
    form_class = ShortfallAlertForm
    template_name = "crud/form.html"
    required_perm = FINANCE_MANAGER_PERM
    success_url = reverse_lazy("shortfall-alert-list")

    def get_queryset(self):
        return ShortfallAlert.objects.filter(company=self.request.user.company_id)

    def form_valid(self, form):
        form.instance.updated_by = self.request.user
        messages.success(self.request, "Alert updated.")
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        alert = self.object
        context.update(heading="Shortfall alert", cancel_url=reverse_lazy("shortfall-alert-list"),
                       subtitle=f"{alert.month:%B %Y}: {alert.landed_amount} landed against a target of {alert.target_amount} {alert.currency}")
        return context


# --------------------------------------------------------------------------- company overheads (rent, software, tax ...)

class OverheadListView(ExportMixin, SecureViewMixin, ListView):
    model = Overhead
    template_name = "finance/overhead_list.html"
    context_object_name = "overheads"
    required_perm = FINANCE_MANAGER_PERM
    paginate_by = 25
    export_title = "Company overheads"
    export_name = "overheads"
    export_columns = [
        serial_col(), col("Title", "title"), col("Category", "get_category_display"), col("Amount", "amount", "number"),
        col("Currency", "currency"), col("Due date", "due_date", "date"), col("Status", lambda o: o.effective_status.title()),
        col("Paid on", "paid_date", "date"), col("Repeats", "get_recurrence_display"), col("Notes", "notes"),
    ]

    def get_queryset(self):
        base = Overhead.objects.filter(company=self.request.user.company_id)
        queryset, self.filters = filter_overheads(base, self.request.GET)
        for problem in self.filters.errors:
            messages.warning(self.request, problem)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        mine = Overhead.objects.filter(company=self.request.user.company_id, status="due")
        today = timezone.localdate()
        context["summary"] = {
            "unpaid": mine.aggregate(t=Sum("amount"))["t"] or 0,
            "overdue": mine.filter(due_date__lt=today).aggregate(t=Sum("amount"))["t"] or 0,
            "tax_unpaid": mine.filter(category="tax").aggregate(t=Sum("amount"))["t"] or 0,
            "currency": self.request.user.company.currency,
        }
        context["filter_bar"] = filter_bar(self.request.GET, [
            {"name": "q", "label": "Search", "kind": "search", "placeholder": "Title or notes", "wide": True},
            {"name": "category", "label": "Category", "kind": "select", "empty": "Any category", "options": OverheadCategory.choices},
            {"name": "status", "label": "Status", "kind": "select", "empty": "Any status",
             "options": [("due", "Due"), ("overdue", "Overdue"), ("paid", "Paid")]},
            {"name": "due_from", "label": "Due from", "kind": "date", "advanced": True},
            {"name": "due_to", "label": "Due to", "kind": "date", "advanced": True},
        ])
        context.update(result_count=context["paginator"].count, filters_active=active_count(self.request.GET),
                       query_string=query_string(self.request.GET))
        return context


class OverheadCreateView(SecureViewMixin, CreateView):
    model = Overhead
    form_class = OverheadForm
    template_name = "crud/form.html"
    required_perm = FINANCE_MANAGER_PERM
    success_url = reverse_lazy("overhead-list")

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["company_id"] = self.request.user.company_id
        return kwargs

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        messages.success(self.request, "Overhead saved.")
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(heading="Add company cost", cancel_url=reverse_lazy("overhead-list"),
                       subtitle="Rent, software, equipment, tax and other running costs of the company.")
        return context


class OverheadUpdateView(SecureViewMixin, UpdateView):
    model = Overhead
    form_class = OverheadForm
    template_name = "crud/form.html"
    required_perm = FINANCE_MANAGER_PERM
    success_url = reverse_lazy("overhead-list")

    def get_queryset(self):
        return Overhead.objects.filter(company=self.request.user.company_id)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["company_id"] = self.request.user.company_id
        return kwargs

    def form_valid(self, form):
        messages.success(self.request, "Overhead saved.")
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(heading="Edit company cost", cancel_url=reverse_lazy("overhead-list"), subtitle=str(self.object))
        return context


class OverheadMarkPaidView(SecureViewMixin, View):
    required_perm = FINANCE_MANAGER_PERM

    def post(self, request, pk):
        overhead = get_object_or_404(Overhead, pk=pk, company=request.user.company_id)
        with transaction.atomic():
            overhead = Overhead.objects.select_for_update().get(pk=overhead.pk)
            following = overhead.mark_paid()
        if following:
            messages.success(request, f"Marked as paid. The next one is due {following.due_date:%d %b %Y}.")
        else:
            messages.success(request, "Marked as paid.")
        return redirect("overhead-list")


class OverheadDeleteView(CompanyDeleteView):
    model = Overhead
    heading = "Delete company cost"
    cancel_url_name = "overhead-list"


class MarginReportView(SecureViewMixin, TemplateView):
    """Month by month: what was invoiced, what it cost, and what is left, after overheads and payroll."""
    template_name = "finance/margin_report.html"
    required_perm = FINANCE_MANAGER_PERM
    export_columns = [col("Month", lambda r: r["label"])] + [
        col(title, (lambda key: lambda r: r[key])(key), "number") for title, key in (
            ("Invoiced", "invoiced"), ("Landed", "landed"), ("Project expenses", "project_expenses"), ("Staff claims", "staff_claims"),
            ("Company costs", "overheads"), ("Payroll", "payroll"), ("All costs", "costs"), ("Profit", "profit"), ("Margin %", "margin"))]

    def get(self, request, *args, **kwargs):
        fmt = requested_format(request)
        if fmt:
            from Ledgerwise import analytics
            period = analytics.resolve_period(request.GET, default="12m")
            data = analytics.monthly_margins(request.user.company, period=period)
            rows = data["rows"] + [dict(data["total"], label="Total")]
            return export_response(fmt, title="Margin report", name="margin-report", params=request.GET,
                                   rows=rows, columns=self.export_columns)
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        from Ledgerwise import analytics
        context = super().get_context_data(**kwargs)
        period = analytics.resolve_period(self.request.GET, default="12m")
        for problem in period.errors:
            messages.warning(self.request, problem)
        margins = analytics.monthly_margins(self.request.user.company, period=period)
        context.update(export_formats=FORMATS, margins=margins, period=period, period_presets=analytics.PRESETS,
                       period_form=analytics.filter_values(period, self.request.GET), currency=self.request.user.company.currency)
        return context


class MarginGroupView(SecureViewMixin, TemplateView):
    """Margin per project or per client for a period. Finance managers only, because labour cost comes from pay rates."""
    template_name = "finance/margin_groups.html"
    required_perm = FINANCE_MANAGER_PERM
    group = "project"

    def rows(self, request):
        from Ledgerwise import analytics
        period = analytics.resolve_period(request.GET, default="12m")
        build = analytics.project_margins if self.group == "project" else analytics.client_margins
        return period, build(request.user.company, period)

    def get(self, request, *args, **kwargs):
        fmt = requested_format(request)
        if not fmt:
            return super().get(request, *args, **kwargs)
        from Ledgerwise import analytics
        period, rows = self.rows(request)
        rows = rows + [dict(analytics.margin_totals(rows), name="Total", client="", projects=sum(r.get("projects", 0) for r in rows))]
        columns = [col("Project" if self.group == "project" else "Client", lambda r: r["name"])]
        columns += [col("Client", lambda r: r["client"])] if self.group == "project" else [col("Projects", lambda r: r["projects"], "number")]
        columns += [col(title, (lambda key: lambda r: r[key])(key), "number") for title, key in (
            ("Invoiced", "invoiced"), ("Landed", "landed"), ("Expenses", "expenses"), ("Labour", "labour"), ("Hours", "hours"),
            ("All costs", "costs"), ("Profit", "profit"), ("Margin %", "margin"))]
        return export_response(fmt, title=f"Margin by {self.group}", name=f"margin-by-{self.group}", params=request.GET,
                               rows=rows, columns=columns)

    def get_context_data(self, **kwargs):
        from Ledgerwise import analytics
        context = super().get_context_data(**kwargs)
        period, rows = self.rows(self.request)
        for problem in period.errors:
            messages.warning(self.request, problem)
        context.update(rows=rows, totals=analytics.margin_totals(rows), group=self.group, period=period, export_formats=FORMATS,
                       period_presets=analytics.PRESETS, period_form=analytics.filter_values(period, self.request.GET),
                       currency=self.request.user.company.currency)
        return context


class ClientMarginView(MarginGroupView):
    group = "client"
