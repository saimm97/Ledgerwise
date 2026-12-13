from django.urls import path
from .views import (
    MyTimesheetListView,
    TimesheetCreateView,
    TimesheetUpdateView,
    TimesheetDeleteView,
    ProjectTimesheetListView,
    TimesheetApproveView,
    PayrollRunListView,
    PayrollRunCreateView,
    MyPayrollView,
    PayrollRunDetailView,
    PayslipView,
    PayslipPDFView,
    EmployeePayrollHistoryView,
    MyLeaveView,
    LeaveRequestCreateView,
    LeaveCancelView,
    LeaveApprovalListView,
    LeaveDecideView,
    EmployeeDetailView,
)

from .admin_views import (
    EmployeeDeleteView, EmployeeUpdateView, TimesheetAdminDeleteView, TimesheetAdminUpdateView,
)
from .adjustment_views import (
    AdjustmentsView, AllowanceCreateView, AllowanceToggleView, AllowanceUpdateView,
    RecoveryCreateView, RecoveryToggleView, RecoveryUpdateView,
)

urlpatterns = [
    path("", MyTimesheetListView.as_view(), name="my_timesheets"),
    path("add/", TimesheetCreateView.as_view(), name="timesheet_add"),
    path("<uuid:pk>/edit/", TimesheetUpdateView.as_view(), name="timesheet_edit"),
    path("<uuid:pk>/delete/", TimesheetDeleteView.as_view(), name="timesheet_delete"),
    path("project-timesheets/", ProjectTimesheetListView.as_view(), name="project_timesheets"),
    path("approve/<uuid:pk>/", TimesheetApproveView.as_view(), name="approve_timesheet"),
    path("payroll/", PayrollRunListView.as_view(), name="payroll_list"),
    path("payroll/<uuid:pk>/", PayrollRunDetailView.as_view(), name="payroll_run_detail"),
    path("payslip/<uuid:pk>/", PayslipView.as_view(), name="payslip"),
    path("payslip/<uuid:pk>/pdf/", PayslipPDFView.as_view(), name="payslip_pdf"),
    path("employee/<uuid:pk>/", EmployeeDetailView.as_view(), name="employee_detail"),
    path("employee/<uuid:pk>/edit/", EmployeeUpdateView.as_view(), name="employee_edit"),
    path("employee/<uuid:pk>/delete/", EmployeeDeleteView.as_view(), name="employee_delete"),
    path("admin/<uuid:pk>/edit/", TimesheetAdminUpdateView.as_view(), name="timesheet_admin_edit"),
    path("admin/<uuid:pk>/delete/", TimesheetAdminDeleteView.as_view(), name="timesheet_admin_delete"),
    path("employee/<uuid:pk>/payroll/", EmployeePayrollHistoryView.as_view(), name="employee_payroll_history"),
    path("create/", PayrollRunCreateView.as_view(), name="payroll_run_create"),
    path("my/", MyPayrollView.as_view(), name="my_payroll"),
    path("leave/", MyLeaveView.as_view(), name="my_leave"),
    path("leave/new/", LeaveRequestCreateView.as_view(), name="leave_add"),
    path("leave/<uuid:pk>/cancel/", LeaveCancelView.as_view(), name="leave_cancel"),
    path("leave/approvals/", LeaveApprovalListView.as_view(), name="leave_approvals"),
    path("leave/<uuid:pk>/decide/", LeaveDecideView.as_view(), name="leave_decide"),
    path("adjustments/", AdjustmentsView.as_view(), name="adjustments"),
    path("adjustments/allowance/add/", AllowanceCreateView.as_view(), name="allowance_add"),
    path("adjustments/allowance/<uuid:pk>/edit/", AllowanceUpdateView.as_view(), name="allowance_edit"),
    path("adjustments/allowance/<uuid:pk>/toggle/", AllowanceToggleView.as_view(), name="allowance_toggle"),
    path("adjustments/deduction/add/", RecoveryCreateView.as_view(), name="recovery_add"),
    path("adjustments/deduction/<uuid:pk>/edit/", RecoveryUpdateView.as_view(), name="recovery_edit"),
    path("adjustments/deduction/<uuid:pk>/toggle/", RecoveryToggleView.as_view(), name="recovery_toggle"),

]
