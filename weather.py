"""Sun forecast from Open-Meteo (free, no key). Coordinates are rounded to about 1 km."""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timedelta

URL = ("https://api.open-meteo.com/v1/forecast?latitude={lat:.2f}&longitude={lon:.2f}"
       "&hourly=sunshine_duration&daily=sunshine_duration,sunrise,sunset&timezone=auto&forecast_days=2")


def fetch(lat: float, lon: float, timeout: float = 10) -> dict:
    req = urllib.request.Request(URL.format(lat=lat, lon=lon), headers={"User-Agent": "solar-charger"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def summarize(data: dict, now: datetime) -> dict:
    """Hours of sun: left today, all of today, all of tomorrow (in the forecast's own time zone)."""
    today = now.strftime("%Y-%m-%d")
    h = data["hourly"]
    # Open-Meteo's value at 18:00 is the sun from 17:00 to 18:00, so file it under 17:00.
    by_hour = {(datetime.fromisoformat(t) - timedelta(hours=1)).strftime("%Y-%m-%dT%H"): s
               for t, s in zip(h["time"], h["sunshine_duration"]) if s is not None}
    left = sum(s for t, s in by_hour.items() if t.startswith(today) and t >= now.strftime("%Y-%m-%dT%H")) / 3600
    d = dict(zip(data["daily"]["time"], data["daily"]["sunshine_duration"]))
    dates = data["daily"]["time"]
    tomorrow = dates[1] if len(dates) > 1 and dates[0] == today else None
    i = dates.index(today) if today in dates else None
    rise = data["daily"].get("sunrise", [None] * len(dates))[i] if i is not None else None
    sset = data["daily"].get("sunset", [None] * len(dates))[i] if i is not None else None
    if sset and now.strftime("%H:%M") >= sset[11:16]:
        left = 0  # the hour of sunset still has some sun in it, but it's over

    def hourly(day):  # minutes of sun in each hour, 0 to 23
        mins = [0] * 24
        for t, s in by_hour.items():
            if day and t.startswith(day):
                mins[int(t[11:13])] = round(s / 60)
        return mins
    return {"sun_left_today_h": round(left, 1),
            "hourly_today": hourly(today),
            "hourly_tomorrow": hourly(tomorrow),
            "sunrise": rise[11:16] if rise else None,   # "07:14", local time
            "sunset": sset[11:16] if sset else None,
            "sun_today_h": round((d.get(today) or 0) / 3600, 1),
            "sun_tomorrow_h": round((d.get(tomorrow) or 0) / 3600, 1) if tomorrow else None,
            "fetched_at": now.isoformat(timespec="seconds")}


def label(hours: float | None, sunny_h: float) -> str:
    if hours is None:
        return "unknown"
    if hours >= sunny_h:
        return "sunny"
    if hours >= sunny_h / 2:
        return "partly sunny"
    return "cloudy"
