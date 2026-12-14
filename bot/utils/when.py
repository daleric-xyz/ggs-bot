"""Parse the casual start times people type — 'now', 'in 30m', '20:00', 'tomorrow 8pm', 'sat 19:30', '21/12 20:00'."""
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# (label, IANA name) — kept under Discord's 25-option limit
TIMEZONES = [
    ("UK / Ireland",                "Europe/London"),
    ("Portugal",                    "Europe/Lisbon"),
    ("Central Europe (NL, DE, FR)", "Europe/Amsterdam"),
    ("Nordics (SE, NO, DK)",        "Europe/Stockholm"),
    ("Eastern Europe (FI, EE, GR)", "Europe/Helsinki"),
    ("Turkey",                      "Europe/Istanbul"),
    ("US / Canada Eastern",         "America/New_York"),
    ("US / Canada Central",         "America/Chicago"),
    ("US / Canada Mountain",        "America/Denver"),
    ("Arizona",                     "America/Phoenix"),
    ("US / Canada Pacific",         "America/Los_Angeles"),
    ("Canada Atlantic",             "America/Halifax"),
    ("Brazil",                      "America/Sao_Paulo"),
    ("South Africa",                "Africa/Johannesburg"),
    ("Gulf (UAE)",                  "Asia/Dubai"),
    ("India",                       "Asia/Kolkata"),
    ("Singapore / Philippines",     "Asia/Singapore"),
    ("Japan / Korea",               "Asia/Tokyo"),
    ("Australia West",              "Australia/Perth"),
    ("Australia Brisbane",          "Australia/Brisbane"),
    ("Australia Sydney / Melbourne", "Australia/Sydney"),
    ("New Zealand",                 "Pacific/Auckland"),
    ("UTC / game time",             "UTC"),
]

_DAYS  = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_DELTA = re.compile(r"(?:in\s+)?(?:(\d{1,3})\s*h(?:ours?|rs?)?)?\s*(?:(\d{1,4})\s*m(?:in(?:ute)?s?)?)?")
_CLOCK = re.compile(r"(?:at\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?")


def _clock(text: str) -> tuple[int, int] | None:
    m = _CLOCK.fullmatch(text.strip())
    if not m or not (m[2] or m[3]):  # a bare "8" is ambiguous
        return None
    hour, minute = int(m[1]), int(m[2] or 0)
    if m[3]:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if m[3] == "pm" else 0)
    return (hour, minute) if hour < 24 and minute < 60 else None


def parse_when(text: str, tz: str, now: datetime | None = None) -> datetime | None:
    """Return an aware UTC datetime, or None if the text isn't understood."""
    now   = now or datetime.now(timezone.utc)
    text  = re.sub(r"\s+", " ", text.lower()).strip()
    if text in ("now", "asap", "right now"):
        return now
    delta = _DELTA.fullmatch(text)
    if text and delta and (delta[1] or delta[2]):
        return now + timedelta(hours=int(delta[1] or 0), minutes=int(delta[2] or 0))

    local = now.astimezone(ZoneInfo(tz))
    head, _, rest = text.partition(" ")
    day, explicit = local.date(), True
    if head in ("today", "tonight"):
        pass
    elif head in ("tomorrow", "tmr", "tmrw"):
        day += timedelta(days=1)
    elif head[:3] in _DAYS and head.isalpha():
        day += timedelta(days=(_DAYS.index(head[:3]) - local.weekday()) % 7)
    elif m := re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{4}))?", head):
        try:
            day = day.replace(year=int(m[3] or day.year), month=int(m[2]), day=int(m[1]))
            if not m[3] and day < local.date():
                day = day.replace(year=day.year + 1)
        except ValueError:
            return None
    else:
        rest, explicit = text, False

    clock = _clock(rest)
    if not clock:
        return None

    def build(d):
        return datetime(d.year, d.month, d.day, *clock, tzinfo=ZoneInfo(tz)).astimezone(timezone.utc)

    when = build(day)
    if when <= now:
        if not explicit:
            when = build(day + timedelta(days=1))       # "20:00" after 8pm means tomorrow
        elif head[:3] in _DAYS and head.isalpha():
            when = build(day + timedelta(days=7))       # "sat 10:00" on Saturday afternoon
    return when
