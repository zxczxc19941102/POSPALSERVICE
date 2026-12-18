"""Read the official coupon calendar contract without executing JavaScript."""
from __future__ import annotations

from datetime import date
import re

from marketing_native import NativeError

_SELECTORS = {"txt_makeStartDate": "makeStartDate", "txt_makeEndDate": "makeEndDate",
              "txt_startDate": "startDate", "txt_endDate": "endDate"}


def validate_date(value: str, label: str, minimum: str = "", maximum: str = "") -> str:
    """Validate an exact ISO calendar date and the verified picker range."""
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError
        parsed = date.fromisoformat(value)
    except ValueError:
        raise NativeError(label + "格式不正确（yyyy-MM-dd）") from None
    if (minimum and parsed < date.fromisoformat(minimum)) or (maximum and parsed > date.fromisoformat(maximum)):
        raise NativeError(label + "须在 " + minimum + " 至 " + maximum + " 之间")
    return value


def coupon_date_bounds(source: str, year: int | None = None) -> dict[str, tuple[str, str]]:
    """Recognize only literal ranges or the observed current-year-plus-N expression."""
    result: dict[str, tuple[str, str]] = {}
    conflicts: set[str] = set()
    current_year = date.today().year if year is None else year
    for match in re.finditer(r"new\s+pospal\.ui\.dateTimePicker\s*\(\s*\{(.*?)\}\s*\)", source, re.S):
        body = match[1]
        selector = re.search(r"container\s*:\s*\$\(\s*['\"]#(txt_\w+)['\"]\s*\)", body)
        if not selector or selector[1] not in _SELECTORS:
            continue
        key = _SELECTORS[selector[1]]
        range_match = re.search(r"yearRange\s*:\s*(.*?)(?:,|$)", body, re.S)
        expression = range_match[1].strip() if range_match else ""
        literal = re.fullmatch(r"['\"](\d{4}):(\d{4})['\"]", expression)
        dynamic = re.fullmatch(r"['\"](\d{4}):['\"]\s*\+\s*\(\s*parseInt\(\s*new\s+Date\(\)\.getFullYear\(\)\s*\)\s*\+\s*(\d{1,2})\s*\)", expression)
        if literal:
            low, high = int(literal[1]), int(literal[2])
        elif dynamic:
            low, high = int(dynamic[1]), current_year + int(dynamic[2])
        else:
            conflicts.add(key)
            continue
        if not 1 <= low <= high <= 9999:
            conflicts.add(key)
            continue
        bounds = (f"{low:04d}-01-01", f"{high:04d}-12-31")
        if key in result and result[key] != bounds:
            conflicts.add(key)
        result[key] = bounds
    return {key: bounds for key, bounds in result.items() if key not in conflicts}
