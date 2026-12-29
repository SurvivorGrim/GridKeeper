"""How much sun to expect, for the place chosen on the Settings page. Off until one is chosen. Asks Open-Meteo once an hour and sends only the place, rounded to
0.1 degree (several miles). Nothing depends on it: without an answer the page just shows no forecast."""
import json, math, os, time, urllib.parse, urllib.request
from datetime import date, timedelta
from pathlib import Path

HOUR, OLD = 3600, 12 * 3600   # seconds between questions; a forecast older than this isn't shown
def get(host, path, args):
    with urllib.request.urlopen(f"https://{host}{path}?{urllib.parse.urlencode(args)}", timeout=15) as r: return json.loads(r.read(400000))

def load(f):
    try: d = json.loads(f.read_text())
    except (OSError, ValueError): return {}
    return d if isinstance(d, dict) else {}
def save(f, d): t = f.with_suffix(".tmp"); t.write_text(json.dumps(d)); os.replace(t, f)

def find(text):
    """A town or postal code -> its name and rounded position, or None."""
    args = {"name": text, "count": 1, "language": "en"}
    if text.isdigit() and len(text) == 5: args["countryCode"] = "US"
    r = (get("geocoding-api.open-meteo.com", "/v1/search", args).get("results") or [None])[0]
    return r and {"name": ", ".join(x for x in (r.get("name"), r.get("admin1")) if isinstance(x, str))[:80], "lat": round(float(r["latitude"]), 1), "lon": round(float(r["longitude"]), 1)}

def clear_day(lat, day):
    """Sun energy of a cloudless day there, MJ per square meter: about three quarters of what reaches the top of the air."""
    n = day.timetuple().tm_yday; f = math.radians(lat); s = math.radians(23.45) * math.sin(2 * math.pi * (284 + n) / 365)
    w = math.acos(max(-1, min(1, -math.tan(f) * math.tan(s))))
    return .75 * 37.6 * (1 + .033 * math.cos(2 * math.pi * n / 365)) * (w * math.sin(f) * math.sin(s) + math.cos(f) * math.cos(s) * math.sin(w))

def sky(code): return "storms" if code >= 95 else "snow" if code in (71, 73, 75, 77, 85, 86) else "rain" if code >= 51 else ""

LOSS = .8   # wiring, heat and conversion: what usually remains of the panels' rated watts
def rated(groups, day="9999"): return sum(g["count"] * g["watts"] for g in groups if g.get("since", "") <= day)

def learn(got, sun, groups):
    """How the panels do against LOSS, from past hours: 1 = as expected. got: {(day, hour): (kwh, share)}, sun: {(day, hour): W/m2}. A full battery takes less than the
    panels could give, so share says how much of the panels fed batteries with room (0 to 1), and kwh is only theirs. Roof angle and shade end up in this number. Returns it and how many hours it's from; 1 before there are 10."""
    use = [(got[k][0], sun[k] / 1e6 * rated(groups, k[0]) * LOSS * got[k][1]) for k in got if got[k][1] and sun.get(k, 0) >= 100 and rated(groups, k[0])]
    want = sum(b for _, b in use)
    return (max(.3, min(2, sum(a for a, _ in use) / want)) if len(use) >= 10 else 1), len(use)

def read(raw, lat, today):
    """Open-Meteo's answer -> {day: sun energy} for past days, and today and tomorrow for the page."""
    d, h = raw["daily"], raw["hourly"]; num = lambda x: x if type(x) in (int, float) and 0 <= x < 5000 else None
    sun = {t: num(v) for t, v in zip(d["time"], d["shortwave_radiation_sum"])}; days = []
    for back in (0, 1):
        t = today + timedelta(back); k = t.isoformat()
        if sun.get(k) is None: continue
        hours = {int(a[11:13]): num(v) or 0 for a, v in zip(h["time"], h["shortwave_radiation"]) if a[:10] == k}; top = max(hours.values(), default=0)
        good = [x for x, v in hours.items() if top > 0 and v >= top * .6]   # each value is the hour that ends then
        days.append({"day": k, "mj": sun[k], "pct": min(100, round(sun[k] / max(.1, clear_day(lat, t)) * 100)), "sky": sky(int(num(d["weather_code"][d["time"].index(k)]) or 0)), "from": min(good) - 1 if good else None, "to": max(good) if good else None})
    return {k: v for k, v in sun.items() if v is not None and k < today.isoformat()}, days

def by_hour(raw):
    """{(day, hour): W/m2}. The service gives each hour the time it ends."""
    out = {}
    for a, v in zip(raw["hourly"]["time"], raw["hourly"]["shortwave_radiation"]):
        if type(v) in (int, float) and 0 <= v < 2000 and int(a[11:13]): out[a[:10], int(a[11:13]) - 1] = v
    return out

def refresh(folder, got, now=None):
    """One question to Open-Meteo. got: see learn()."""
    place = load(folder / "place.json")
    if not place: return
    now = now or time.time(); today = date.fromtimestamp(now); groups = load(folder / "panels.json").get("groups", [])
    raw = get("api.open-meteo.com", "/v1/forecast", {"latitude": place["lat"], "longitude": place["lon"], "daily": "shortwave_radiation_sum,weather_code", "hourly": "shortwave_radiation", "timezone": "auto", "past_days": 60, "forecast_days": 3})
    past, days = read(raw, place["lat"], today); sun = by_hour(raw); k, hours = learn(got, sun, groups)
    make = lambda day: {h: v / 1000 * rated(groups, day) * LOSS * k for (d, h), v in sun.items() if d == day}   # watts by hour
    for d in days:
        w = make(d["day"]); d["kwh"] = round(sum(w.values()) / 1000, 1) if rated(groups) else None; d["watts"] = round(max(w.values(), default=0), -1) if rated(groups) else None
        d["hours"] = [round(w.get(h, 0)) for h in range(24)] if rated(groups) else None
    could = {d: round(sum(make(d).values()) / 1000, 2) for d in past if rated(groups, d) and any(x == d for x, _ in got)}
    old = load(folder / "weather.json"); said = {a: b for a, b in old.get("said", {}).items() if a > (today - timedelta(90)).isoformat()}
    if days and days[0]["day"] == today.isoformat() and time.localtime(now).tm_hour >= 5:   # what the morning said, to compare later
        one = said.setdefault(days[0]["day"], {"mj": days[0]["mj"], "kwh": days[0]["kwh"]})
        if one["kwh"] is None: one["kwh"] = days[0]["kwh"]
    if load(folder / "place.json") != place: return   # changed meanwhile
    save(folder / "weather.json", {"ts": now, "days": days, "said": said, "hours": hours, "could": could})

def set_groups(folder, groups, today=None):
    """Saves the panel groups, or returns what's wrong. Each keeps the day it was added, so past days aren't measured against panels that weren't there yet."""
    if type(groups) is not list or len(groups) > 8: return "Up to 8 groups."
    before = load(folder / "panels.json"); out = []
    for g in groups:
        if not isinstance(g, dict) or type(g.get("name")) is not str or not g["name"].isprintable() or len(g["name"]) > 40: return "Check the names. Up to 40 characters."
        if type(g.get("count")) is not int or not 1 <= g["count"] <= 60: return "Enter how many panels, from 1 to 60."
        if type(g.get("watts")) is not int or not 20 <= g["watts"] <= 1000: return "Enter the watts of one panel, from 20 to 1000."
        n = {"name": g["name"].strip() or f"Group {len(out) + 1}", "count": g["count"], "watts": g["watts"]}
        was = next((b for b in before.get("groups", []) if (b["name"], b["count"], b["watts"]) == (n["name"], n["count"], n["watts"])), None) or next((b for b in before.get("groups", []) if (b["count"], b["watts"]) == (n["count"], n["watts"])), None)
        out.append({**n, "since": was["since"] if was else (today or date.today()).isoformat() if before else ""})
    save(folder / "panels.json", {"groups": out})

def by_now(hours, now):
    """Kwh the forecast expected from midnight until now."""
    t = time.localtime(now); return round((sum(hours[:t.tm_hour]) + hours[t.tm_hour] * t.tm_min / 60) / 1000, 2)

def show(folder, now=None):
    """For the page: the place, and today and tomorrow unless that's too old. Today also gets what was expected by now."""
    place = load(folder / "place.json")
    if not place: return None
    now = now or time.time(); w = load(folder / "weather.json"); today = date.fromtimestamp(now).isoformat()
    fresh = now - w.get("ts", 0) < OLD; days = []
    for d in w.get("days", []):
        if not fresh or d["day"] < today: continue
        hours = d.get("hours"); d = {k: v for k, v in d.items() if k != "hours"}
        if hours and d["day"] == today: d["by"] = by_now(hours, now)
        days.append(d)
    return {"place": place["name"], "days": days, "hours": w.get("hours", 0), "could": w.get("could", {}), "ts": w.get("ts")}
