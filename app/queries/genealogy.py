"""Shared serial-route presentation, including step-owned conditions."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from .spec import cycle_time_minutes


def temperature_label(value):
    text = str(value).strip()
    try:
        numeric = Decimal(text)
        if numeric.is_finite():
            return "0" if numeric == 0 else format(numeric.normalize(), "f")
    except InvalidOperation:
        pass
    return text


def build_genealogy(serial, headers, steps):
    grouped = defaultdict(list)
    for step in steps:
        if step.get("SERIALNUMBER") == serial:
            grouped[str(step.get("TESTHEADERID"))].append(step)
    route = []
    for header in headers:
        owned = grouped.get(str(header.get("TESTHEADERID")), [])
        owned.sort(key=lambda step: (step.get("SEQ") is None, float(step.get("SEQ") or 0), int(step.get("TESTHEADERSTEPID") or 0)))
        details = [{"step": step.get("OPERATIONSTEPNAME"),
                    "temperature": step.get("TEMPERATURE"), "result": step.get("RESULT")}
                   for step in owned]
        temperatures = list(dict.fromkeys(temperature_label(step["temperature"]) for step in details
                                         if step["temperature"] is not None and str(step["temperature"]).strip()))
        if not temperatures and header.get("TEMPERATURE") is not None and str(header["TEMPERATURE"]).strip():
            temperatures = [temperature_label(header["TEMPERATURE"])]
        start, end = header.get("STARTTIME"), header.get("ENDTIME")
        route.append({"testheader_id": header.get("TESTHEADERID"),
                      "operation": header.get("OPERATIONNAME"),
                      "station": header.get("TESTSTATION"), "operator": header.get("OPERATORID"),
                      "result": header.get("RESULT"),
                      "start": start.isoformat() if hasattr(start, "isoformat") else start,
                      "end": end.isoformat() if hasattr(end, "isoformat") else end,
                      "cycle_min": cycle_time_minutes(start, end),
                      "temperatures": temperatures, "steps": details})
    return {"serial": serial, "route": route, "operations": len(route)}
