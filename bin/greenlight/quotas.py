"""Quota windows, agent answers and time arithmetic. All instants are epoch seconds."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from decimal import Decimal
from typing import Any, Literal

from greenlight.prs import parse_iso_timestamp

DAY = 86400
SESSION = 5 * 3600
WEEK = 7 * DAY
MAX_TIME = 253402214400
EXPIRED = "reset · waiting for a new reading"
NOT_JSON = "answered with something that is not JSON"
REPORTED = "reported an error"
SLOTS = {"claude": ("session", "week"), "codex": ("primary", "secondary"), "agy": ("gemini-5h", "gemini-weekly")}


def number(value: Any) -> bool:
    return type(value) in (float, int) and -1e308 <= value <= 1e308


def positive(value: Any) -> bool:
    return number(value) and 0 < value <= MAX_TIME


def window_label(seconds: float | None) -> str:
    if not seconds:
        return "Quota"
    if seconds == WEEK:
        return "Week"
    for size, unit in ((DAY, "d"), (3600, "h")):
        if seconds % size == 0:
            return f"{int(seconds // size)} {unit}"
    return f"{int(seconds / 60 + 0.5)} min"


@dataclass(frozen=True)
class Window:
    slot: str
    used: float
    length: float | None
    reset: int | None

    @property
    def percent(self) -> int:
        return int(self.used + 0.5)

    def tone(self, threshold: int) -> str:
        return "full" if self.percent == 100 else "warning" if self.percent >= threshold else "normal"

    def pace(self, now: float) -> float | None:
        if not self.length or not self.reset:
            return None
        return min(1.0, max(0.0, 1 - (self.reset - now) / self.length))

    def reset_text(self, now: float) -> str:
        if not self.reset:
            return ""
        left = self.reset - now
        if left <= 0:
            return EXPIRED
        if left >= DAY:
            dt = datetime.fromtimestamp(self.reset)
            day = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[dt.weekday()]
            return f"resets {day} {dt:%H:%M}"
        hours, minutes = divmod(int(left // 60), 60)
        if not hours:
            return f"resets in {max(1, minutes)} min"
        return f"resets in {hours} h" + (f" {minutes} min" if minutes else "")


@dataclass(frozen=True)
class Answer:
    status: Literal["ok", "failed", "unavailable"]
    message: str = ""
    windows: tuple[Window, ...] = ()


@dataclass(frozen=True)
class Reading:
    tried: float
    answer: Answer
    read_at: float | None = None

    @classmethod
    def update(cls, now: float, answer: Answer, previous: Reading | None) -> Reading:
        if answer.status == "failed" and previous:
            return cls(now, Answer("failed", answer.message, previous.answer.windows), previous.read_at)
        return cls(now, answer, now if answer.status == "ok" else None)


def first_line(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip().split("\n", 1)[0].split("\r", 1)[0][:512]
    return "".join(ch for ch in text if ch.isprintable()).strip()


def exit_failure(code: int | None) -> Answer:
    if not code:
        return Answer("failed", NOT_JSON)
    return Answer("failed", f"killed by signal {-code}" if code < 0 else f"exited with code {code}")


def obj(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def decode(text: str) -> dict | None:
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _result(kind: str, found: dict[str, Window], missing: str) -> Answer:
    windows = tuple(found[s] for s in SLOTS[kind] if s in found)
    return Answer("ok", windows=windows) if windows else Answer("unavailable", missing)


_RESET = re.compile(
    r"(?:([a-z]{3,9})\.? (\d{1,2}),?(?: at)? )?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*\(([^)]+)\)", re.I | re.ASCII
)
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def claude_reset(text: str, now: float, zones: dict[str, tzinfo]) -> int | None:
    match = _RESET.fullmatch(text.strip()) if len(text) <= 256 else None
    if not match:
        return None
    month, day, hour, minute, period, key = match.groups()
    zone = zones.get(key)
    if zone is None:
        return None
    h = int(hour)
    if period:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if period.lower() == "pm" else 0)
    today = datetime.fromtimestamp(now, zone).date()
    # Test both sides of a repeated hour, and reject wall times skipped by a clock change.
    for offset in (0, 1):
        try:
            date = (
                today.replace(year=today.year + offset, month=_MONTHS.index(month[:3].lower()) + 1, day=int(day))
                if month
                else today + timedelta(days=offset)
            )
            wall = datetime(date.year, date.month, date.day, h, int(minute or 0))
        except (ValueError, OverflowError):
            continue
        choices = sorted({int(wall.replace(tzinfo=zone, fold=fold).timestamp()) for fold in (0, 1)})
        for ts in choices:
            if datetime.fromtimestamp(ts, zone).replace(tzinfo=None) != wall:
                continue
            recent = ts >= now - DAY if month else ts > now - 60
            if recent:
                return ts if positive(ts) else None
    return None


_USAGE = re.compile(r"Current (session|week \(all models\)):\s*([0-9]+(?:\.[0-9]+)?)% used\s*(?:·.*)?")


def claude_windows(result: str) -> dict[str, tuple[float, int, str]]:
    found = {}
    for line in result.splitlines():
        match = _USAGE.fullmatch(line.strip())
        if not match:
            continue
        slot, length = ("session", SESSION) if match[1] == "session" else ("week", WEEK)
        used = float(match[2])
        if slot in found or not number(used):
            continue
        reset = re.search(r"·\s*resets (.+)", match[0])
        found[slot] = (min(100, used), length, reset[1] if reset else "")
    return found


def parse_claude(data: dict | None, code: int, now: float, zones: dict[str, tzinfo], command: str = "claude") -> Answer:
    result = obj(data).get("result")
    if obj(data).get("is_error") is True:
        return Answer("failed", first_line(result) or REPORTED)
    if code or data is None:
        return exit_failure(code)
    if not isinstance(result, str) or not result.strip().startswith("You are currently using your subscription"):
        return Answer("unavailable", f"Not signed in with a subscription. Run {command}, then /login.")
    found = {
        slot: Window(slot, used, length, claude_reset(reset, now, zones))
        for slot, (used, length, reset) in claude_windows(result).items()
    }
    return _result("claude", found, f"Unknown answer. Update {command}.")


def codex_reply(line: str, command: str = "codex") -> Answer | None:
    data = decode(line)
    if not data or type(data.get("id")) is not int or data["id"] not in (1, 2):
        return None
    if data.get("error") is not None:
        error = obj(data["error"])
        text = error.get("message")
        message = text if isinstance(text, str) else ""
        if data["id"] == 2:
            if re.search(r"authentic|sign in|log ?in", message, re.I):
                return Answer("unavailable", f"Not signed in. Run {command} login.")
            if error.get("code") == -32601 or re.search(r"method not found|unknown (variant|method)", message, re.I):
                return Answer("unavailable", "Cannot report its quota. Update Codex.")
        return Answer("failed", first_line(message) or REPORTED)
    if data["id"] != 2:
        return None
    result = obj(data.get("result"))
    bucket = (
        obj(result["rateLimitsByLimitId"]).get("codex") if "rateLimitsByLimitId" in result else result.get("rateLimits")
    )
    found = {}
    for slot in SLOTS["codex"]:
        item = obj(obj(bucket).get(slot))
        used, mins, reset = item.get("usedPercent"), item.get("windowDurationMins"), item.get("resetsAt")
        if number(used):
            length = mins * 60 if positive(mins) and positive(mins * 60) else None
            found[slot] = Window(
                slot, min(100, max(0, used)), length, int(reset) if positive(reset) and reset >= 1 else None
            )
    return _result("codex", found, "No subscription quota. Sign in with ChatGPT.")


_AUTH = re.compile(
    r"\b(?:authentication\s+(?:required|failed)|unauthori[sz]ed|unauthenticated|not\s+(?:logged|signed)\s+in)\b", re.I
)


def agy_auth(value: Any) -> bool:
    return isinstance(value, str) and bool(_AUTH.search(value))


def signed_out(command: str) -> Answer:
    return Answer("unavailable", f"Not signed in. Run {command} and sign in.")


def agy_reset(text: Any) -> int | None:
    if not isinstance(text, str) or not re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)", text, re.ASCII
    ):
        return None
    ts = parse_iso_timestamp(re.sub(r"\.\d+", "", text))
    return int(ts) if positive(ts) and ts >= 1 else None


def parse_agy(data: dict | None, code: int, command: str = "agy") -> Answer:
    status = obj(data).get("status")
    if isinstance(status, str) and status != "SUCCESS":
        error = data.get("error")
        response = first_line(data.get("response"))
        if agy_auth(error) or agy_auth(response):
            return signed_out(command)
        return Answer("failed", first_line(error) or response or first_line(status) or REPORTED)
    if code:
        return exit_failure(code)
    groups = obj(obj(obj(data).get("command")).get("data")).get("groups")
    if status != "SUCCESS" or not isinstance(groups, list):
        return Answer("unavailable", f"Unknown answer. Update {command}.")
    found = {}
    for group in groups:
        buckets = obj(group).get("buckets")
        if not isinstance(buckets, list):
            continue
        for item in buckets:
            slot = obj(item).get("id")
            fraction = obj(item).get("remaining_fraction")
            if slot in SLOTS["agy"] and slot not in found and number(fraction):
                # Decimal preserves half-percent boundaries in the original fraction.
                used = float((1 - Decimal(str(min(1, max(0, fraction))))) * 100)
                found[slot] = Window(
                    slot, used, SESSION if slot == "gemini-5h" else WEEK, agy_reset(item.get("reset_time"))
                )
    return _result("agy", found, "No Gemini quota for this account.")


def restore(kind: str, raw: Any, now: float) -> Reading | None:
    """Reject inconsistent records so they can never postpone a fresh read."""
    tried, read_at = obj(raw).get("tried"), obj(raw).get("read_at")
    if not positive(tried) or tried > now:
        return None
    answer = obj(raw.get("answer"))
    status, message, items = answer.get("status"), answer.get("message"), answer.get("windows")
    if status not in ("ok", "unavailable", "failed") or not isinstance(message, str):
        return None
    if len(message) > 4608 or not message.isprintable() or bool(message) != (status != "ok"):
        return None
    if not isinstance(items, list) or len(items) > len(SLOTS[kind]):
        return None
    if items:
        if status == "unavailable" or not positive(read_at) or read_at > tried:
            return None
    elif status == "ok" or read_at is not None:
        return None
    windows = {}
    for item in items:
        if not isinstance(item, dict) or not item.keys() >= {"slot", "used", "length", "reset"}:
            return None
        slot, used, length, reset = item["slot"], item["used"], item["length"], item["reset"]
        if slot not in SLOTS[kind] or slot in windows or not number(used) or not 0 <= used <= 100:
            return None
        if length is not None and not positive(length):
            return None
        if reset is not None and (type(reset) is not int or not positive(reset)):
            return None
        windows[slot] = Window(slot, used, length, reset)
    return Reading(tried, Answer(status, message, tuple(windows[s] for s in SLOTS[kind] if s in windows)), read_at)
