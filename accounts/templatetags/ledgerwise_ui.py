from django import template

from Ledgerwise.exports import short_id as _short_id

register = template.Library()


@register.filter
def short_id(value):
    """An id shortened to its first 8 characters, for the ID column. The full id goes in the cell's title."""
    return _short_id(value)


@register.simple_tag(takes_context=True)
def export_url(context, fmt, table=""):
    """The current page's URL with its filters kept and ``export=<fmt>`` added (page numbers are dropped)."""
    request = context["request"]
    params = request.GET.copy()
    params.pop("page", None)
    params["export"] = fmt
    if table:
        params["table"] = table
    return "?" + params.urlencode()
