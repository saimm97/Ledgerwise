"""
Fill the demo company with about ten months of believable history, so every screen is tested under load.

Usage (Docker):
    docker compose exec server python manage.py seed_demo
    docker compose exec server python manage.py seed_history --rebuild

What it builds, for the demo company only ("Northwind Labs" unless you pass --company):
    * about 30 employees (some hired during the period, two who left), allowances and loans
    * 12 clients in four currencies and 20 projects that start and finish at different times
    * a working day of approved timesheets for every employee, and leave requests
    * expenses in every category (approved, rejected, and some still waiting) with their invoices
    * a client invoice every month for every running project, paid on time, late, partly or never
    * payment accounts (Wise, US bank, Payoneer, local bank) that the invoices and payments point to
    * a real payroll run for each full month

The data is generated from a fixed seed, so two runs give the same company.
It REPLACES the demo company's existing timesheets, invoices, expenses, projects, clients and payroll runs,
so it only runs when you pass --rebuild. Run seed_demo first. Only runs when DEBUG is on, unless you pass --force.
"""
import datetime
import random
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import Role, User
from finance.models import (
    Expense, ExpenseCategory, Invoice, InvoiceItem, Overhead, Payment, PaymentAccount, ProjectPaymentInvoice,
)
from operations.models import Client, Company, EmployeeProject, Project
from workforce.leave import ensure_default_leave_types, weekdays
from workforce.models import (
    Allowance, EmployeeProfile, EmployeeRecovery, LeaveRequest, LeaveStatus, LeaveType, PayrollRun, Timesheet,
)
from workforce.services import generate_payroll

SEED = 20261214
DEMO_PASSWORD = "Demo@12345"
CENT = Decimal("0.01")

FIRST = ["Zara", "Omar", "Maya", "Ethan", "Sana", "Lucas", "Iman", "Noah", "Layla", "Owen", "Hira", "Adam", "Mina", "Jack",
         "Rida", "Leo", "Aisha", "Finn", "Dina", "Ryan", "Sofia", "Hamza", "Nina", "Theo", "Alina"]
LAST = ["Malik", "Nguyen", "Brooks", "Haider", "Silva", "Foster", "Rahman", "Keller", "Iqbal", "Murphy", "Tanaka", "Bashir",
        "Novak", "Qureshi", "Dubois", "Chaudhry", "Evans", "Farooq", "Lindgren", "Sheikh", "Patel", "Hussain", "Ward", "Aziz", "Kim"]
TITLES = ["Senior Engineer", "Engineer", "Engineer", "Junior Engineer", "QA Engineer", "DevOps Engineer", "Product Designer",
          "Data Analyst", "Project Manager", "Tech Lead"]

# name, email, currency, how it pays, payment terms in days, tax %
CLIENTS = [
    ("Acme Corporation", "ap@acme.test", "USD", "prompt", 30, 0),
    ("Globex Industries", "billing@globex.test", "USD", "slow", 30, 0),
    ("Initech", "accounts@initech.test", "USD", "prompt", 15, 0),
    ("Umbrella Logistics", "pay@umbrella.test", "USD", "partial", 30, 0),
    ("Stark Retail Group", "finance@stark.test", "USD", "problem", 45, 0),
    ("Wayne Health Systems", "ap@wayne.test", "USD", "prompt", 30, 0),
    ("Hooli Media", "pay@hooli.test", "USD", "partial", 30, 0),
    ("Pied Piper Analytics", "ap@piedpiper.test", "USD", "prompt", 15, 0),
    ("Cardiff Energy", "accounts@cardiff.test", "GBP", "prompt", 30, 20),
    ("Thames Ventures", "ap@thames.test", "GBP", "slow", 30, 20),
    ("Rhein Mobility", "buchhaltung@rhein.test", "EUR", "prompt", 30, 19),
    ("Gulf Horizon Trading", "ap@gulfhorizon.test", "AED", "partial", 45, 5),
]
FX = {"USD": Decimal("1"), "GBP": Decimal("0.79"), "EUR": Decimal("0.92"), "AED": Decimal("3.67")}

PROJECTS = ["Mobile app", "Data migration", "Website revamp", "ERP rollout", "Payments gateway", "Analytics dashboard",
            "Customer portal", "Cloud move", "Inventory system", "Booking engine", "Support chatbot", "Security audit",
            "Reporting suite", "Partner API", "Loyalty app", "Fleet tracker", "HR portal", "Billing engine", "Data lake",
            "Design system"]

CATEGORIES = {  # name: (low, high, weight)
    "Contractor fees": (1500, 9000, 3), "Cloud hosting": (300, 4500, 4), "Travel": (200, 2400, 3),
    "Software": (50, 1800, 4), "Equipment": (400, 2600, 1), "Training": (150, 900, 1), "Other": (30, 500, 2),
}

ACCOUNTS = [  # name, mode, currency, bank, title, number, routing
    ("Wise USD", "wise", "USD", "Wise", "Northwind Labs", "0000 1111 2222 0001", "TRWIUS35"),
    ("US Bank (Chase)", "us_bank", "USD", "Chase", "Northwind Labs LLC", "000123450001", "021000021"),
    ("Payoneer USD", "payoneer", "USD", "Payoneer", "Northwind Labs", "0000 1111 2222 0003", ""),
    ("Wise GBP", "wise", "GBP", "Wise", "Northwind Labs", "GB00 DEMO 0000 0000 0001", "TRWIGB2L"),
    ("Wise EUR", "wise", "EUR", "Wise", "Northwind Labs", "BE00 0000 0000 0001", "TRWIBEB1"),
    ("HBL Lahore", "local_bank", "PKR", "HBL", "Northwind Labs Pvt Ltd", "PK00 DEMO 0000 0000 0001", "HABBPKKA"),
]


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def month_start(day, shift=0):
    """First day of the month, ``shift`` months away (negative = earlier)."""
    index = day.year * 12 + day.month - 1 + shift
    return datetime.date(index // 12, index % 12 + 1, 1)


def aware(day, hour=10):
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, 0)))


class Command(BaseCommand):
    help = "Add about ten months of demo history (people, projects, timesheets, invoices, payments, payroll)."

    def add_arguments(self, parser):
        parser.add_argument("--company", default="Northwind Labs", help="The demo company (created by seed_demo).")
        parser.add_argument("--months", type=int, default=10, help="How many months of history (default 10, at most 18).")
        parser.add_argument("--rebuild", action="store_true", help="Replace the company's existing records with the generated history.")
        parser.add_argument("--force", action="store_true", help="Allow running when DEBUG is off.")

    def handle(self, *args, **opts):
        if not settings.DEBUG and not opts["force"]:
            raise CommandError("Refusing to seed demo data while DEBUG is off. Use --force if you really mean it.")
        if not 1 <= opts["months"] <= 18:
            raise CommandError("--months must be between 1 and 18.")
        company = Company.objects.filter(name=opts["company"]).first()
        if company is None:
            raise CommandError(f"There is no company called {opts['company']}. Run seed_demo first.")
        roles = {r.name: r for r in Role.objects.filter(company=company)}
        if "Engineer" not in roles:
            raise CommandError("The demo roles are missing. Run seed_demo first.")
        admin_profile = EmployeeProfile.objects.filter(company=company, role__name="Company Admin").first()
        if admin_profile is None:
            raise CommandError("There is no Company Admin in the demo company. Run seed_demo first.")
        busy = (Timesheet.objects.filter(employee__company=company).exists()
                or ProjectPaymentInvoice.objects.filter(company=company).exists()
                or Expense.objects.filter(company=company).exists())
        if busy and not opts["rebuild"]:
            raise CommandError(
                "The demo company already has timesheets, invoices or expenses. This command replaces them, "
                "so add --rebuild if that is what you want.")
        with transaction.atomic():
            summary = Builder(company, roles, admin_profile, opts["months"]).run()
        self.stdout.write(self.style.SUCCESS("Demo history ready for " + company.name + ":"))
        for line in summary:
            self.stdout.write("  " + line)


class Builder:
    def __init__(self, company, roles, admin_profile, months):
        self.company, self.roles, self.admin = company, roles, admin_profile
        self.admin_user = admin_profile.user
        self.rng = random.Random(SEED)
        self.today = timezone.localdate()
        self.first_month = month_start(self.today, -months)
        self.months = months
        self.staff = []          # EmployeeProfile of everyone who works on projects
        self.left_on = {}        # employee id -> last working day
        self.accounts = {}

    # ------------------------------------------------------------------ driver
    def run(self):
        self.clear()
        self.make_accounts()
        self.make_people()
        self.make_clients_and_projects()
        self.make_leave()
        self.make_timesheets()
        self.make_expenses()
        self.make_invoices_and_payments()
        self.make_overheads()
        runs = self.make_payroll()
        c = self.company
        return [
            f"{EmployeeProfile.objects.filter(company=c).count()} employees, {Client.objects.filter(company=c).count()} clients, "
            f"{Project.objects.filter(company=c).count()} projects",
            f"{Timesheet.objects.filter(employee__company=c).count()} timesheets, {LeaveRequest.objects.filter(employee__company=c).count()} leave requests",
            f"{Expense.objects.filter(company=c).count()} expenses, {Invoice.objects.filter(company=c).count()} expense invoices",
            f"{ProjectPaymentInvoice.objects.filter(company=c).count()} client invoices, {Payment.objects.filter(company=c).count()} payments "
            f"across {PaymentAccount.objects.filter(company=c).count()} payment accounts",
            f"{Overhead.objects.filter(company=c).count()} company costs (rent, software, tax and more)",
            f"{runs} payroll runs",
        ]

    def clear(self):
        """Remove the demo company's records that this command regenerates. People and roles are kept."""
        c = self.company
        Payment.objects.filter(company=c).delete()
        ProjectPaymentInvoice.objects.filter(company=c).delete()
        Invoice.objects.filter(company=c).delete()
        Expense.objects.filter(company=c).delete()
        Overhead.objects.filter(company=c).delete()
        LeaveRequest.objects.filter(employee__company=c).delete()
        PayrollRun.objects.filter(company=c).delete()
        Timesheet.objects.filter(employee__company=c).delete()
        EmployeeProject.objects.filter(project__company=c).delete()
        Project.objects.filter(company=c).delete()
        Client.objects.filter(company=c).delete()
        Allowance.objects.filter(employee__company=c).delete()
        EmployeeRecovery.objects.filter(employee__company=c).delete()
        EmployeeProfile.objects.filter(company=c).update(is_active=True)

    # ------------------------------------------------------------------ setup
    def make_accounts(self):
        for name, mode, currency, bank, title, number, routing in ACCOUNTS:
            self.accounts[name], _ = PaymentAccount.objects.get_or_create(
                company=self.company, name=name,
                defaults=dict(mode=mode, currency=currency, bank_name=bank, account_title=title,
                              account_number=number, routing_code=routing, notes="Demo account, not a real one."))

    def make_people(self):
        c, rng = self.company, self.rng
        password = make_password(DEMO_PASSWORD)
        window_start = self.first_month
        names = [(f, l) for f in FIRST for l in LAST]
        rng.shuffle(names)
        for n in range(25):
            first, last = names[n]
            email = f"{first}.{last}".lower() + "@northwind.test"
            user = User.objects.filter(email=email).first()
            if user is None:
                user = User.objects.create(username=f"{first}.{last}".lower(), email=email, first_name=first, last_name=last,
                                           company=c, created_by=self.admin_user, password=password)
            profile = EmployeeProfile.objects.filter(user=user).first()
            title = TITLES[n % len(TITLES)]
            hourly = n % 5 in (0, 3)
            hired_during = n in (4, 9, 13, 16, 19, 21, 23)       # seven people join during the period
            if hired_during:
                joined = window_start + datetime.timedelta(days=rng.randint(20, max(21, (self.months - 2) * 28)))
            else:
                joined = window_start - datetime.timedelta(days=rng.randint(30, 600))
            rate, salary = money(rng.randint(12, 30)), money(rng.randrange(1200, 3700, 100))   # always drawn: same seed, same company
            if profile is None:
                profile = EmployeeProfile.objects.create(
                    user=user, company=c, role=self.roles["Finance Manager" if n == 24 else "Engineer"], job_title=title,
                    employment_type="full_time", salary_type="hourly" if hourly else "fixed", joining_date=joined,
                    hourly_rate=rate if hourly else None, base_salary=None if hourly else salary,
                    pay_by_hours=hired_during, provident_fund_rate=Decimal("10.00") if not hourly else Decimal("0.00"))
            if n in (6, 17):                                    # two people leave during the period
                self.left_on[profile.pk] = month_start(self.today, -(self.months - 4 if n == 6 else 3)) + datetime.timedelta(days=17)
        self.everyone = list(EmployeeProfile.objects.filter(company=c).select_related("user", "role"))
        # Engineers and leads do project work. Sorted by email so every run sees them in the same order.
        self.staff = sorted((p for p in self.everyone if p.role and p.role.name == "Engineer"), key=lambda p: p.user.email)
        # a few allowances and loans, so payslips have lines
        for i, p in enumerate(self.staff[:14]):
            Allowance.objects.create(employee=p, name="Internet allowance", amount=Decimal("40.00") if i % 2 else Decimal("55.00"))
            if i % 4 == 0:
                Allowance.objects.create(employee=p, name="Transport allowance", amount=Decimal("90.00"), taxable=False)
        for p in self.staff[3:6]:
            EmployeeRecovery.objects.create(employee=p, kind="loan", description="Laptop loan",
                                            total_amount=Decimal("1200.00"), monthly_installment=Decimal("200.00"))

    def make_clients_and_projects(self):
        c, rng = self.company, self.rng
        self.clients = []
        for name, email, currency, behaviour, terms, tax in CLIENTS:
            client = Client.objects.create(company=c, name=name, email=email, phone="+1 555 01" + str(rng.randint(10, 99)),
                                           address="Demo street " + str(rng.randint(1, 200)))
            usd_accounts = ["Wise USD", "US Bank (Chase)", "Payoneer USD"]
            account = {"USD": usd_accounts[len(self.clients) % 3], "GBP": "Wise GBP", "EUR": "Wise EUR", "AED": "Payoneer USD"}[currency]
            self.clients.append(dict(obj=client, currency=currency, behaviour=behaviour, terms=terms, tax=tax,
                                     account=self.accounts[account]))
        managers = [p for p in self.staff if p.job_title in ("Tech Lead", "Project Manager", "Engineering Lead")] or self.staff[:3]
        self.projects = []
        for i, name in enumerate(PROJECTS):
            client = self.clients[i % len(self.clients)]
            if i < 6:                                        # the first six were already running before the period began
                starts = month_start(self.today, -(self.months + rng.randint(1, 3)))
            elif i < 18:                                     # twelve more start one after another through the period
                starts = month_start(self.today, -(self.months - ((i - 6) * self.months) // 12))
            else:                                            # the last two are still being planned
                starts = month_start(self.today, 1)
            length = rng.randint(6, 10)
            ends = month_start(starts, length) - datetime.timedelta(days=1)
            status = "planned" if starts > self.today else ("completed" if ends < self.today else "active")
            budget = Decimal(rng.randrange(140000, 330000, 5000))
            project = Project.objects.create(
                company=c, client=client["obj"], name=name, description=f"{name} for {client['obj'].name}.", budget=budget,
                project_manager=rng.choice(managers), status=status, start_date=starts, end_date=ends)
            team = rng.sample(self.staff, rng.randint(3, 6))
            for member in team:
                EmployeeProject.objects.get_or_create(employee=member, project=project, defaults=dict(role_in_project="Team member"))
            self.projects.append(dict(obj=project, client=client, team=team, start=starts, end=ends, months=length))
        self.assigned = {}
        for p in self.projects:
            for member in p["team"]:
                self.assigned.setdefault(member.pk, []).append(p)

    # ------------------------------------------------------------------ work
    def make_leave(self):
        ensure_default_leave_types(self.company)
        types = {t.name: t for t in LeaveType.objects.filter(company=self.company)}
        self.leave_days = set()
        rng = self.rng
        for person in self.rng.sample(self.staff, min(len(self.staff), 18)):
            for _ in range(rng.randint(1, 3)):
                kind = rng.choices(["Casual leave", "Sick leave", "Annual leave", "Unpaid leave"], weights=[4, 4, 3, 1])[0]
                begin = self.first_month + datetime.timedelta(days=rng.randint(40, max(41, (self.today - self.first_month).days - 20)))
                begin = begin + datetime.timedelta(days=(7 - begin.weekday()) % 7 if begin.weekday() > 4 else 0)
                end = begin + datetime.timedelta(days=rng.randint(0, 3))
                if end.year != begin.year or end >= self.today or begin < person.joining_date:
                    continue
                if LeaveRequest.objects.filter(employee=person, start_date__lte=end, end_date__gte=begin).exists():
                    continue
                leave = LeaveRequest(employee=person, leave_type=types[kind], start_date=begin, end_date=end,
                                     reason="Demo leave", status=LeaveStatus.APPROVED, decided_by=self.admin_user,
                                     decided_at=aware(begin - datetime.timedelta(days=3)))
                try:
                    leave.save()
                except Exception:           # a clash with a weekend-only range or a holiday: skip it
                    continue
                self.leave_days.update((person.pk, d) for d in weekdays(begin, end))

    def make_timesheets(self):
        rng, today = self.rng, self.today
        rows = []
        approved_until = today - datetime.timedelta(days=8)
        for person in self.everyone:
            projects = self.assigned.get(person.pk)
            if not projects:
                continue
            last_day = min(self.left_on.get(person.pk, today), today - datetime.timedelta(days=1))
            day = max(person.joining_date, self.first_month)
            while day <= last_day:
                if day.weekday() < 5 and (person.pk, day) not in self.leave_days and rng.random() > 0.03:
                    live = [p for p in projects if p["start"] <= day <= p["end"] + datetime.timedelta(days=10)]
                    if live:
                        main = live[(day.toordinal() + len(person.job_title)) % len(live)]
                        hours = rng.choices([Decimal("8.00"), Decimal("7.50"), Decimal("8.50"), Decimal("6.00")], weights=[6, 3, 2, 1])[0]
                        if len(live) > 1 and rng.random() < 0.25:
                            other = rng.choice([p for p in live if p is not main])
                            rows.append(self.sheet(person, other, day, Decimal("3.00"), approved_until))
                            hours -= Decimal("3.00")
                        rows.append(self.sheet(person, main, day, hours, approved_until))
                day += datetime.timedelta(days=1)
        Timesheet.objects.bulk_create(rows, batch_size=1000)

    def sheet(self, person, project, day, hours, approved_until):
        approved = day <= approved_until
        return Timesheet(employee=person, project=project["obj"], date=day, hours_worked=hours,
                         status="approved" if approved else "submitted",
                         approved_by=self.admin_user if approved else None,
                         approved_at=aware(day + datetime.timedelta(days=2)) if approved else None)

    def make_expenses(self):
        rng, c = self.rng, self.company
        cats = {n: ExpenseCategory.objects.get_or_create(company=c, name=n)[0] for n in CATEGORIES}
        names = list(CATEGORIES)
        weights = [CATEGORIES[n][2] for n in names]
        rows = []
        for back in range(self.months, -1, -1):
            start = month_start(self.today, -back)
            end = min(month_start(start, 1) - datetime.timedelta(days=1), self.today - datetime.timedelta(days=1))
            if end < start:
                continue
            live = [p for p in self.projects if p["start"] <= end and p["end"] >= start]
            for _ in range(rng.randint(9, 14)):
                if not live:
                    break
                project = rng.choice(live)
                person = rng.choice(project["team"])
                name = rng.choices(names, weights=weights)[0]
                low, high, _w = CATEGORIES[name]
                day = start + datetime.timedelta(days=rng.randint(0, (end - start).days))
                recent = day > self.today - datetime.timedelta(days=18)
                status = "submitted" if recent and rng.random() < 0.7 else rng.choices(["approved", "rejected"], weights=[88, 12])[0]
                rows.append(Expense(
                    company=c, project=project["obj"], employee=person, category=cats[name], amount=money(rng.randint(low, high)),
                    currency="USD", description=f"{name} for {project['obj'].name}", expense_date=day, status=status,
                    approved_by=self.admin_user if status != "submitted" else None,
                    approved_at=aware(day + datetime.timedelta(days=2)) if status != "submitted" else None))
        Expense.objects.bulk_create(rows, batch_size=500)
        for exp in Expense.objects.filter(company=c, status="approved", project__isnull=False).select_related("project", "category"):
            invoice = Invoice.objects.create(
                company=c, expense=exp, client=exp.project.client, project=exp.project, invoice_no=f"EXI-{exp.pk.hex[:8].upper()}",
                issue_date=exp.expense_date, due_date=exp.expense_date + datetime.timedelta(days=30), subtotal=exp.amount,
                status="sent", invoice_sent=True, created_by=self.admin_user)
            InvoiceItem.objects.create(invoice=invoice, description=exp.description, category=exp.category.name,
                                       quantity=Decimal("1"), unit_price=exp.amount)

    # ------------------------------------------------------------------ billing
    def make_invoices_and_payments(self):
        rng, c, today = self.rng, self.company, self.today
        number = 0
        for project in self.projects:
            client = project["client"]
            monthly = project["obj"].budget / project["months"]
            for step in range(1, project["months"] + 1):
                work_month = month_start(project["start"], step - 1)
                issue = month_start(work_month, 1) + datetime.timedelta(days=rng.randint(1, 5))
                if issue > today or work_month < self.first_month - datetime.timedelta(days=31):
                    continue
                number += 1
                amount = money(monthly * Decimal(str(rng.uniform(0.85, 1.1))) * FX[client["currency"]] / 50) * 50
                invoice = ProjectPaymentInvoice.objects.create(
                    company=c, project=project["obj"], invoice_no=f"NW-{issue:%Y%m}-{number:03d}", issue_date=issue,
                    due_date=issue + datetime.timedelta(days=client["terms"]), amount=amount, currency=client["currency"],
                    tax_percentage=Decimal(client["tax"]), description=f"{project['obj'].name}, {work_month:%B %Y}",
                    invoice_sent=True, created_by=self.admin_user, payment_account=client["account"])
                self.pay(invoice, client, issue)
                invoice.update_payment_status()

    def pay(self, invoice, client, issue):
        """Record payments the way this client really behaves. Nothing is dated in the future."""
        rng, today = self.rng, self.today
        due, total, how = invoice.due_date, invoice.total_amount, client["behaviour"]
        age = (today - issue).days
        plan = []                                     # (date, amount)
        if how == "prompt":
            plan = [(due + datetime.timedelta(days=rng.randint(-5, 3)), total)]
        elif how == "slow":
            plan = [(due + datetime.timedelta(days=rng.randint(12, 38)), total)]
        elif how == "partial":
            first = money(total * Decimal(str(rng.uniform(0.5, 0.7))))
            plan = [(due + datetime.timedelta(days=rng.randint(5, 15)), first)]
            if age > 150:
                plan.append((due + datetime.timedelta(days=rng.randint(40, 60)), total - first))
        elif how == "problem":
            if age > 150:
                plan = [(due + datetime.timedelta(days=rng.randint(30, 50)), total)]
        for when, amount in plan:
            if when >= today or amount <= 0:
                continue
            account = client["account"] if rng.random() < 0.9 else self.accounts["Payoneer USD"] if client["currency"] == "USD" else client["account"]
            Payment.objects.create(
                company=invoice.company, invoice=invoice, amount=amount, status="confirmed", paid_at=aware(when),
                payment_method="bank_transfer", payment_account=account, transaction_ref=f"TXN-{invoice.invoice_no}-{when:%d%m}",
                created_by=self.admin_user, received_by=self.admin_user)

    # ------------------------------------------------------------------ payroll
    def make_overheads(self):
        """Running costs of the company itself: rent, internet, software every month, some equipment, tax each quarter."""
        rng = self.rng
        today = self.today
        rows = []
        for back in range(self.months, -1, -1):
            first = month_start(today, -back)
            rows.append(("rent", "Office rent", Decimal(4200), first, "monthly"))
            rows.append(("internet", "Internet and utilities", Decimal(rng.randrange(360, 520, 10)), first + datetime.timedelta(days=9), "monthly"))
            rows.append(("software", "Software subscriptions", Decimal(rng.randrange(1150, 1450, 10)), first + datetime.timedelta(days=4), "monthly"))
            if first.month in (3, 6, 9, 12):
                rows.append(("tax", "Quarterly tax payment", Decimal(rng.randrange(14000, 21000, 500)), first + datetime.timedelta(days=24), "quarterly"))
            if rng.random() < 0.3:
                rows.append(("equipment", "Laptops and equipment", Decimal(rng.randrange(1800, 6500, 100)), first + datetime.timedelta(days=rng.randint(2, 20)), "once"))
            if rng.random() < 0.2:
                rows.append(("contractors", "Contractor: design work", Decimal(rng.randrange(1500, 4000, 100)), first + datetime.timedelta(days=rng.randint(5, 22)), "once"))
        unpaid_tax_kept = False
        for category, title, amount, due, recurrence in rows:
            overdue_tax = category == "tax" and due < today and not unpaid_tax_kept and due > today - datetime.timedelta(days=60)
            if overdue_tax:
                unpaid_tax_kept = True            # one late tax bill, so the overdue state is visible
            paid = due < today - datetime.timedelta(days=2) and not overdue_tax
            cost = Overhead(company=self.company, category=category, title=title, amount=amount, due_date=due,
                            recurrence=recurrence, status="paid" if paid else "due", paid_date=due + datetime.timedelta(days=rng.randint(0, 3)) if paid else None,
                            created_by=self.admin_user)
            if cost.paid_date and cost.paid_date > today:
                cost.paid_date = today
            cost.save()

    def make_payroll(self):
        runs = 0
        everyone = list(EmployeeProfile.objects.filter(company=self.company))
        for back in range(self.months, 0, -1):
            start = month_start(self.today, -back)
            end = month_start(start, 1) - datetime.timedelta(days=1)
            for p in everyone:                           # who was on the payroll in that month
                p.is_active = p.joining_date <= end and not (p.pk in self.left_on and self.left_on[p.pk] < start)
            EmployeeProfile.objects.bulk_update(everyone, ["is_active"])
            run = PayrollRun.objects.create(company=self.company, period_start=start, period_end=end, created_by=self.admin_user)
            generate_payroll(run)
            runs += 1
        for p in everyone:                               # today: leavers stay inactive, everyone else is active
            p.is_active = not (p.pk in self.left_on)
        EmployeeProfile.objects.bulk_update(everyone, ["is_active"])
        return runs
