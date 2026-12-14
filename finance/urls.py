from django.urls import path
from .views import CompanyExpenseCreateView, CompanyExpenseListView, ExpenseCreateView, ExpenseListView, ExpenseApprovalListView, ExpenseApprovalUpdateView, PaymentCreateView,ProjectPaymentInvoiceCreateView, ProjectPaymentInvoiceListView, report_view, company_invoices_view, select_project_invoices,CompanyExpenseApprovalListView, CompanyExpenseApprovalUpdateView, CompanyExpenseAccountantListView, ExpenseInvoiceView, ExpenseInvoiceDownloadView
from . import views
urlpatterns = [
    path("expenses/", ExpenseListView.as_view(), name="expense-list"),
    path("expenses/add/", ExpenseCreateView.as_view(), name="expense-add"),
    path("expenses/approve/", ExpenseApprovalListView.as_view(), name="expense_approval_list"),
    path("expenses/approve/<uuid:pk>/", ExpenseApprovalUpdateView.as_view(), name="expense_approval_update"),
    path("report/", views.report_view, name="report"),
    path("company/<uuid:company_id>/invoices/", views.company_invoices_view, name="company_invoices"),
    path("company/<uuid:company_id>/invoices/select-project/", views.select_project_invoices, name="select_project_invoices"),
    path("company-expense/add/", CompanyExpenseCreateView.as_view(), name="company-expense-add"),
    path("company-expense/", CompanyExpenseListView.as_view(), name="company-expense-list"),
    path(
        "company-expense/approve/",
        CompanyExpenseApprovalListView.as_view(),
        name="company-expense-approval-list",
    ),
    path(
        "company-expense/approve/<uuid:pk>/",
        CompanyExpenseApprovalUpdateView.as_view(),
        name="company-expense-approve",
    ),
   
    path(
        "accountant/expenses/",
        views.CompanyExpenseAccountantListView.as_view(),
        name="accountant-expense-list",
    ),

   
    path(
        "accountant/expense/<uuid:expense_id>/invoice/",
        views.ExpenseInvoiceView.as_view(),
        name="expense-invoice-view",
    ),

    
    path(
        "accountant/expense/<uuid:expense_id>/invoice/generate/",
        views.ExpenseInvoiceDownloadView.as_view(),
        name="expense-invoice-download",
    ),

    path("project-payments/", ProjectPaymentInvoiceListView.as_view(), name="project-payment-invoice-list"),
    path("project-payments/add/", ProjectPaymentInvoiceCreateView.as_view(), name="project-payment-invoice-add"),
    path("project-payments/<uuid:pk>/payment/", PaymentCreateView.as_view(), name="project-payment-add"),
    path(
        "project-payment-invoice/<uuid:invoice_id>/payments/",
        views.project_invoice_payments,
        name="project-invoice-payments"
    ),
    path("payment-accounts/", views.PaymentAccountListView.as_view(), name="payment-account-list"),
    path("payment-accounts/add/", views.PaymentAccountCreateView.as_view(), name="payment-account-add"),
    path("payment-accounts/<uuid:pk>/edit/", views.PaymentAccountUpdateView.as_view(), name="payment-account-edit"),
    path("payment-accounts/<uuid:pk>/delete/", views.PaymentAccountDeleteView.as_view(), name="payment-account-delete"),
    path("targets/", views.MonthlyTargetListView.as_view(), name="target-list"),
    path("targets/add/", views.MonthlyTargetCreateView.as_view(), name="target-add"),
    path("targets/<uuid:pk>/edit/", views.MonthlyTargetUpdateView.as_view(), name="target-edit"),
    path("targets/<uuid:pk>/delete/", views.MonthlyTargetDeleteView.as_view(), name="target-delete"),
    path("shortfall-alerts/", views.ShortfallAlertListView.as_view(), name="shortfall-alert-list"),
    path("shortfall-alerts/<uuid:pk>/", views.ShortfallAlertUpdateView.as_view(), name="shortfall-alert-edit"),
    path("overheads/", views.OverheadListView.as_view(), name="overhead-list"),
    path("overheads/add/", views.OverheadCreateView.as_view(), name="overhead-add"),
    path("overheads/<uuid:pk>/edit/", views.OverheadUpdateView.as_view(), name="overhead-edit"),
    path("overheads/<uuid:pk>/paid/", views.OverheadMarkPaidView.as_view(), name="overhead-paid"),
    path("overheads/<uuid:pk>/delete/", views.OverheadDeleteView.as_view(), name="overhead-delete"),
    path("margins/", views.MarginReportView.as_view(), name="margin-report"),
    path("margins/projects/", views.MarginGroupView.as_view(), name="margin-projects"),
    path("margins/clients/", views.ClientMarginView.as_view(), name="margin-clients"),
    # administrators: edit and delete
    path("expenses/<uuid:pk>/edit/", views.ExpenseUpdateView.as_view(), name="expense-edit"),
    path("expenses/<uuid:pk>/delete/", views.ExpenseDeleteView.as_view(), name="expense-delete"),
    path("project-payment-invoice/<uuid:pk>/edit/", views.ProjectPaymentInvoiceUpdateView.as_view(), name="project-payment-invoice-edit"),
    path("project-payment-invoice/<uuid:pk>/delete/", views.ProjectPaymentInvoiceDeleteView.as_view(), name="project-payment-invoice-delete"),
    path("payments/<uuid:pk>/edit/", views.PaymentUpdateView.as_view(), name="payment-edit"),
    path("payments/<uuid:pk>/delete/", views.PaymentDeleteView.as_view(), name="payment-delete"),
]
