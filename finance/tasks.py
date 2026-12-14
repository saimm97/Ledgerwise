from celery import shared_task
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
import logging
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import Invoice, MonthlyTarget, ProjectPaymentInvoice, ShortfallAlert

logger = logging.getLogger(__name__)


@shared_task
def send_invoice_email(invoice_id):
    invoice = Invoice.objects.get(id=invoice_id)

    
    if invoice.invoice_sent:
        return "Already sent"
    if not (invoice.client and invoice.client.email and invoice.project):
        return "Skipped: invoice has no client email or project"

    html_content = render_to_string(
        "finance/email_invoice.html",
        {
            "invoice": invoice,
            "invoice_items": invoice.items.all(),
            "company": invoice.company,
            "client": invoice.client,
        }
    )

    subject = f"Invoice #{invoice.invoice_no} for Project: {invoice.project.name}"
    from_email = "noreply@ledgerwise.com"
    to_email = [invoice.client.email]

    email = EmailMultiAlternatives(subject, "", from_email, to_email)
    email.attach_alternative(html_content, "text/html")
    email.send()  # a failure must raise, so the invoice is not marked as sent

    
    invoice.invoice_sent = True
    invoice.save()

@shared_task
def send_payment_invoice_email(invoice_id):
    try:
        invoice = ProjectPaymentInvoice.objects.get(id=invoice_id)
    except ProjectPaymentInvoice.DoesNotExist:
        return f"Invoice {invoice_id} not found."

    if invoice.invoice_sent:
        return "Already sent"
    if not (invoice.project.client and invoice.project.client.email):
        return f"Skipped: project of invoice {invoice.invoice_no} has no client email"

    # Render the email content using the new detailed template
    html_content = render_to_string(
        "finance/email_payment_invoice.html",
        {
            "invoice": invoice,
            "client": invoice.project.client,
        }
    )

    # Email details
    subject = f"Invoice #{invoice.invoice_no} for Project: {invoice.project.name}"
    from_email = "noreply@ledgerwise.com"
    to_email = [invoice.project.client.email]

    # Send the email
    email = EmailMultiAlternatives(subject, "", from_email, to_email)
    email.attach_alternative(html_content, "text/html")
    email.send()  # a failure must raise, so the invoice is not marked as sent

    # Mark invoice as sent
    invoice.invoice_sent = True
    invoice.save()

    return f"Invoice {invoice.invoice_no} sent successfully."

def finance_managers(company):
    """Active people in the company who hold the finance permission and have an email address."""
    from Ledgerwise.mixins import FINANCE_MANAGER_PERM
    users = get_user_model().objects.filter(company=company, is_active=True).exclude(email="")
    return [u for u in users if u.has_perm(FINANCE_MANAGER_PERM)]


def run_shortfall_check(today=None):
    """Compare landed money with the target for every closed month and raise an alert where it fell short.

    Safe to run every day: a month gets at most one alert, and its email is sent once."""
    from Ledgerwise import analytics
    today = today or timezone.localdate()
    created = []
    for target in MonthlyTarget.objects.select_related("company").filter(alerts__isnull=True):
        if not analytics.month_is_closed(target.month, today):
            continue
        totals = analytics.monthly_totals(target.company, [target.month], target.currency)[target.month]
        landed = Decimal(str(totals["landed"]))
        shortfall = target.amount - landed
        if shortfall <= target.amount * analytics.SHORTFALL_TOLERANCE:
            continue
        try:
            with transaction.atomic():
                alert = ShortfallAlert.objects.create(
                    company=target.company, target=target, month=target.month, currency=target.currency,
                    target_amount=target.amount, landed_amount=landed, invoiced_amount=Decimal(str(totals["invoiced"])),
                    shortfall=shortfall)
        except IntegrityError:
            continue
        created.append(alert)
        _email_alert(alert)
    return created


def _email_alert(alert):
    people = finance_managers(alert.company)
    if not people:
        return
    body = (f"{alert.month:%B %Y} landed {alert.landed_amount:,.0f} {alert.currency} against a target of "
            f"{alert.target_amount:,.0f}. That is {alert.shortfall:,.0f} {alert.currency} less than anticipated "
            f"({alert.invoiced_amount:,.0f} was invoiced in the month).\n\n"
            "Open Shortfall alerts in Ledgerwise to add a note on why and set the status.")
    try:
        send_mail(f"{alert.company.name}: {alert.shortfall:,.0f} {alert.currency} landed below target in {alert.month:%B %Y}",
                  body, None, [u.email for u in people])
    except Exception:  # an email problem must not hide the alert, which is already saved
        logger.exception("Could not email shortfall alert %s", alert.pk)
        return
    alert.notified_at = timezone.now()
    alert.save(update_fields=["notified_at"])


@shared_task
def check_monthly_shortfalls():
    return len(run_shortfall_check())
