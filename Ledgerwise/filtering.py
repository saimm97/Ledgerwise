"""Small helpers shared by every list screen that has a filter bar.

Everything reads ``request.GET`` defensively: a bad date, number or id is ignored (and reported back in
``errors``) instead of crashing the page, and the values are returned so the form can show what was typed."""
import datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID


class Filters:
    """Reads typed values out of a GET dict. ``errors`` collects messages about ignored input."""

    def __init__(self, params):
        self.params = params
        self.errors = []

    def text(self, name):
        return (self.params.get(name, "") or "").strip()

    def choice(self, name, allowed):
        value = self.text(name)
        if value and value not in allowed:
            self.errors.append(f"'{value}' is not a valid choice for {name.replace('_', ' ')}.")
            return ""
        return value

    def date(self, name):
        value = self.text(name)
        if not value:
            return None
        try:
            return datetime.date.fromisoformat(value)
        except ValueError:
            self.errors.append(f"'{value}' is not a valid date for {name.replace('_', ' ')}.")
            return None

    def number(self, name):
        value = self.text(name)
        if not value:
            return None
        try:
            number = Decimal(value)
            if not number.is_finite():
                raise InvalidOperation
            return number
        except InvalidOperation:
            self.errors.append(f"'{value}' is not a valid number for {name.replace('_', ' ')}.")
            return None

    def uuid(self, name):
        value = self.text(name)
        if not value:
            return None
        try:
            return UUID(value)
        except ValueError:
            self.errors.append(f"'{value}' is not a valid id for {name.replace('_', ' ')}.")
            return None

    def flag(self, name):
        return self.text(name).lower() in {"1", "true", "on", "yes"}

    def date_range_error(self, start, end, label):
        if start and end and start > end:
            self.errors.append(f"{label}: the start date is after the end date.")
            return True
        return False


def query_string(params, drop=("page",)):
    """The current filters as '&a=1&b=2' (without ``page``) so pagination links keep them."""
    from urllib.parse import urlencode
    pairs = [(k, v) for k, values in params.lists() for v in values if k not in drop and v != ""]
    return ("&" + urlencode(pairs)) if pairs else ""


def active_count(params, ignore=("page", "sort")):
    """How many filters are set (for a 'Filters (3)' badge and a Clear button)."""
    return sum(1 for k in params if k not in ignore and params.get(k, "") != "")


def filter_bar(params, fields):
    """Describes a filter bar for ``templates/partials/filter_bar.html`` (used by the smaller list screens).

    ``fields`` is a list of dicts: ``name``, ``label``, ``kind`` ("search", "select", "date", "number"),
    and optionally ``options`` [(value, label)], ``empty`` (text of the "any" choice), ``placeholder``,
    ``wide`` and ``advanced`` (put it in the collapsible "More filters" strip). The typed value and the
    selected option are filled in here so the template stays simple."""
    main, more = [], []
    for spec in fields:
        field = dict(spec)
        value = (params.get(field["name"], "") or "").strip()
        field["value"] = value
        field["id"] = f"f-{field['name']}"
        if field["kind"] == "select":
            field["options"] = [(str(v), label, str(v) == value) for v, label in field.get("options", [])]
        (more if field.get("advanced") else main).append(field)
    return {
        "main": main,
        "more": more,
        "more_open": any(f["value"] for f in more),
        "active": active_count(params),
    }
