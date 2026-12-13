from django import template

register = template.Library()


@register.filter
def short_id(value):
    """Old ID column filter; kept until every template uses ``serial``, then removed."""
    return str(value).replace("-", "")[:8].upper() if value else ""


@register.simple_tag(takes_context=True)
def serial(context, loop):
    """The row's serial number: 1, 2, 3 ... carried across pages (page 2 of 25 per page starts at 26)."""
    page = context.get("page_obj")
    start = page.start_index() - 1 if page is not None and page.paginator.count else 0
    return start + loop["counter"]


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
