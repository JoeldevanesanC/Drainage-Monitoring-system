"""
Drainage Monitoring System - FRONTEND + launcher.

Pages, login, inline SVG rendering and the public-tunnel launcher.
All data, alert logic and the JSON API live in backend.py.

    pip install -r requirements.txt
    python app.py            -> Flask server + public tunnel (ngrok static domain, else Cloudflare)
    gunicorn app:app         -> cloud deployment (Procfile); the launcher is not started

Needs a `templates/` folder next to this file (login, index, nodes, alerts, home).
"""
import json
import math
import os
import random
import re
import subprocess
import sys
import threading
import time
import urllib.request

from flask import Flask, redirect, render_template, request, session, url_for

import backend as be
from backend import (
    BLOCKAGE_WATER_LEVEL_MIN, DEFAULT_TRIGGERS, KNOWN_LOCATIONS, REFRESH_SECONDS,
    WATER_LEVEL_CRITICAL, WATER_LEVEL_WARNING,
    _load_safety_contacts, _lock, _now, _resolve, _save_safety_contacts, _snapshot,
    _stamp, _upsert_contact, _device_row, alerts, net_history,
)

DIR = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("PORT", 5000))
LOCAL_URL = f"http://127.0.0.1:{PORT}"

# Tunnel settings (leave NGROK_DOMAIN empty to use a Cloudflare quick tunnel)
NGROK_DOMAIN = os.environ.get("NGROK_DOMAIN", "mammal-resolved-insect.ngrok-free.app")
NGROK_TOKEN = os.environ.get("NGROK_AUTH_TOKEN", "")

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "drainage-safety-session-secret-key-2026")
app.register_blueprint(be.api)          # JSON API from the backend


@app.after_request
def add_headers(response):
    response.headers["ngrok-skip-browser-warning"] = "true"
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-API-KEY"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


# ---------------------------------------------------------------------------
# Presentation helpers — inline SVG
# ---------------------------------------------------------------------------
def tank_svg(level_pct):
    w, h = 50, 68
    clamped = max(0.0, min(100.0, float(level_pct)))
    uid = f"tk{int(clamped * 10)}_{random.randint(100, 999)}"

    # 3D fluid height inside cylinder
    fluid_max_h = 44.0
    fluid_h = (clamped / 100.0) * fluid_max_h
    fluid_y = 54.0 - fluid_h

    # Color theme based on warning/critical
    if clamped >= WATER_LEVEL_CRITICAL:
        c_top, c_mid, c_deep = "#FF6565", "#DE1B1B", "#7F0505"
    elif clamped >= WATER_LEVEL_WARNING:
        c_top, c_mid, c_deep = "#FFD15C", "#E59500", "#854C00"
    else:
        c_top, c_mid, c_deep = "#7CE8FF", "#1B73FF", "#0A358C"

    return f'''<svg class="tank-3d-svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">
  <defs>
    <linearGradient id="glassWall_{uid}" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#4B6A99" stop-opacity="0.75"/>
      <stop offset="20%" stop-color="#8DB3EC" stop-opacity="0.3"/>
      <stop offset="50%" stop-color="#DDEBFF" stop-opacity="0.15"/>
      <stop offset="80%" stop-color="#6F98D6" stop-opacity="0.4"/>
      <stop offset="100%" stop-color="#2D4366" stop-opacity="0.9"/>
    </linearGradient>
    <linearGradient id="liquid3D_{uid}" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="{c_deep}"/>
      <stop offset="25%" stop-color="{c_mid}"/>
      <stop offset="60%" stop-color="{c_top}"/>
      <stop offset="85%" stop-color="{c_mid}"/>
      <stop offset="100%" stop-color="{c_deep}"/>
    </linearGradient>
    <radialGradient id="meniscusGrad_{uid}" cx="50%" cy="40%" r="50%">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.8"/>
      <stop offset="50%" stop-color="{c_top}"/>
      <stop offset="100%" stop-color="{c_deep}"/>
    </radialGradient>
    <linearGradient id="glare3D_{uid}" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0"/>
      <stop offset="15%" stop-color="#FFFFFF" stop-opacity="0.55"/>
      <stop offset="30%" stop-color="#FFFFFF" stop-opacity="0.05"/>
      <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>
    </linearGradient>
    <clipPath id="innerTankClip_{uid}">
      <rect x="7" y="10" width="36" height="46" rx="4"/>
    </clipPath>
  </defs>
  <ellipse cx="25" cy="62" rx="19" ry="4" fill="rgba(0,0,0,0.45)"/>
  <rect x="7" y="10" width="36" height="46" fill="#0C1422" stroke="rgba(255,255,255,0.08)" stroke-width="1"/>
  <ellipse cx="25" cy="56" rx="18" ry="4.5" fill="#080F1B"/>
  <line x1="9" y1="44" x2="14" y2="44" stroke="rgba(255,255,255,0.2)" stroke-width="1"/>
  <line x1="9" y1="33" x2="16" y2="33" stroke="rgba(255,255,255,0.25)" stroke-width="1"/>
  <line x1="9" y1="22" x2="14" y2="22" stroke="rgba(255,255,255,0.2)" stroke-width="1"/>
  <g clip-path="url(#innerTankClip_{uid})">
    <rect x="7" y="{fluid_y:.1f}" width="36" height="{fluid_h + 8:.1f}" fill="url(#liquid3D_{uid})"/>
    <ellipse cx="25" cy="56" rx="18" ry="4" fill="{c_deep}" opacity="0.6"/>
    <ellipse cx="25" cy="{fluid_y:.1f}" rx="18" ry="4.2" fill="url(#meniscusGrad_{uid})" stroke="rgba(255,255,255,0.7)" stroke-width="0.8"/>
  </g>
  <rect x="7" y="10" width="36" height="46" rx="3" fill="url(#glassWall_{uid})" stroke="rgba(255,255,255,0.35)" stroke-width="1.2"/>
  <rect x="7" y="10" width="36" height="46" rx="3" fill="url(#glare3D_{uid})"/>
  <ellipse cx="25" cy="58" rx="19.5" ry="4" fill="none" stroke="#667B9E" stroke-width="1.5"/>
  <ellipse cx="25" cy="10" rx="18" ry="4.5" fill="#1C2738" stroke="#879DBF" stroke-width="1.4"/>
  <ellipse cx="25" cy="10" rx="15" ry="3.5" fill="#0C1420" stroke="rgba(255,255,255,0.4)" stroke-width="0.8"/>
</svg>'''


def gauge_svg(pct):
    size = 160
    r = 58
    stroke = 14
    clamped = max(0.0, min(100.0, float(pct)))

    arc_angle = 260.0
    start_angle = 140.0
    val_angle = start_angle + (clamped / 100.0) * arc_angle

    if clamped >= WATER_LEVEL_CRITICAL:
        c1, c2 = "#FF7A7A", "#FF1F1F"
        glow_filter = "drop-shadow(0 0 10px rgba(255,50,50,0.8))"
    elif clamped >= WATER_LEVEL_WARNING:
        c1, c2 = "#FFE072", "#F59E0B"
        glow_filter = "drop-shadow(0 0 8px rgba(245,158,11,0.7))"
    else:
        c1, c2 = "#7DE3FF", "#1868FF"
        glow_filter = "drop-shadow(0 0 8px rgba(24,104,255,0.7))"

    rad = math.radians(val_angle)
    needle_len = 42
    nx = size / 2 + needle_len * math.cos(rad)
    ny = size / 2 + needle_len * math.sin(rad)

    circumference = 2 * 3.14159265 * r
    visible_length = circumference * (arc_angle / 360.0)
    val_length = visible_length * (clamped / 100.0)

    return f'''<svg class="gauge-3d-svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}">
  <defs>
    <radialGradient id="dialBezel3D" cx="45%" cy="40%" r="60%">
      <stop offset="0%" stop-color="#41536E"/>
      <stop offset="55%" stop-color="#182333"/>
      <stop offset="90%" stop-color="#0E1622"/>
      <stop offset="100%" stop-color="#2D3B4F"/>
    </radialGradient>
    <radialGradient id="dialFace3D" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#0E1520"/>
      <stop offset="85%" stop-color="#080C13"/>
      <stop offset="100%" stop-color="#04060A"/>
    </radialGradient>
    <linearGradient id="gaugeArcGrad" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="{c1}"/>
      <stop offset="100%" stop-color="{c2}"/>
    </linearGradient>
    <radialGradient id="hubCap3D" cx="35%" cy="30%" r="65%">
      <stop offset="0%" stop-color="#FFFFFF"/>
      <stop offset="40%" stop-color="#9CB3D3"/>
      <stop offset="80%" stop-color="#30435C"/>
      <stop offset="100%" stop-color="#141E2B"/>
    </radialGradient>
    <filter id="dialShadow3D" x="-20%" y="-20%" width="140%" height="140%">
      <feDropShadow dx="0" dy="4" stdDeviation="6" flood-color="#000000" flood-opacity="0.8"/>
    </filter>
  </defs>
  <circle cx="{size/2}" cy="{size/2}" r="76" fill="url(#dialBezel3D)" filter="url(#dialShadow3D)"/>
  <circle cx="{size/2}" cy="{size/2}" r="75" fill="none" stroke="rgba(255,255,255,0.25)" stroke-width="1.2"/>
  <circle cx="{size/2}" cy="{size/2}" r="72" fill="none" stroke="rgba(0,0,0,0.6)" stroke-width="2"/>
  <circle cx="{size/2}" cy="{size/2}" r="70" fill="url(#dialFace3D)"/>
  <circle cx="{size/2}" cy="{size/2}" r="{r}" stroke-width="{stroke}" fill="none"
          stroke="rgba(255,255,255,0.06)" stroke-linecap="round"
          stroke-dasharray="{visible_length:.2f} {circumference:.2f}"
          transform="rotate(140 {size/2} {size/2})"/>
  <circle cx="{size/2}" cy="{size/2}" r="{r}" stroke-width="{stroke}" fill="none"
          stroke="url(#gaugeArcGrad)" stroke-linecap="round"
          stroke-dasharray="{val_length:.2f} {circumference:.2f}"
          transform="rotate(140 {size/2} {size/2})"
          style="filter:{glow_filter};"/>
  <line x1="{size/2}" y1="{size/2}" x2="{nx:.1f}" y2="{ny:.1f}" stroke="{c1}" stroke-width="3" stroke-linecap="round" style="filter:drop-shadow(0 0 4px {c1});"/>
  <circle cx="{size/2}" cy="{size/2}" r="15" fill="url(#hubCap3D)" stroke="#6A80A1" stroke-width="1.5" style="filter:drop-shadow(0 2px 5px rgba(0,0,0,0.7));"/>
  <circle cx="{size/2}" cy="{size/2}" r="4" fill="{c1}"/>
  <text x="{size/2}" y="{size/2 + 34}" text-anchor="middle" class="gauge-value-text" fill="#FFFFFF" font-family="'IBM Plex Mono', monospace" font-size="20" font-weight="700" style="filter:drop-shadow(0 2px 4px rgba(0,0,0,0.9));">{clamped:.0f}%</text>
  <text x="{size/2}" y="{size/2 + 48}" text-anchor="middle" class="gauge-unit-text" fill="#7E93AF" font-family="'Space Grotesk', sans-serif" font-size="10" font-weight="600" letter-spacing="1">AVG LEVEL</text>
</svg>'''


def sparkline_svg(values, color, width=120, height=34):
    if len(values) < 2:
        return f'<svg class="sparkline" viewBox="0 0 {width} {height}"></svg>'
    pad = 3
    lo, hi = min(values), max(values)
    span = max(hi - lo, 0.01)
    step = (width - pad * 2) / (len(values) - 1)
    pts = []
    for i, v in enumerate(values):
        x = pad + i * step
        y = height - pad - ((v - lo) / span) * (height - pad * 2)
        pts.append(f"{x:.1f},{y:.1f}")
    last_x, last_y = pts[-1].split(",")
    return (f'<svg class="sparkline" viewBox="0 0 {width} {height}">'
            f'<polyline points="{" ".join(pts)}" fill="none" stroke="{color}" '
            f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<circle cx="{last_x}" cy="{last_y}" r="2.6" fill="{color}"/></svg>')


def flow_chart_svg(values):
    w, h, pad = 320, 110, 6
    if len(values) < 2:
        return f'<svg class="flow-chart" viewBox="0 0 {w} {h}"></svg>'
    lo, hi = min(values), max(values)
    span = max(hi - lo, 0.01)
    step = (w - pad * 2) / (len(values) - 1)
    pts = []
    for i, v in enumerate(values):
        x = pad + i * step
        y = h - pad - ((v - lo) / span) * (h - pad * 2 - 10)
        pts.append((x, y))
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    area = f"{pad},{h} {line} {w-pad},{h}"
    lx, ly = pts[-1]
    return f'''<svg class="flow-chart" viewBox="0 0 {w} {h}" preserveAspectRatio="none">
  <defs>
    <linearGradient id="flowFill" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#5CC8FF" stop-opacity="0.35"/>
      <stop offset="100%" stop-color="#5CC8FF" stop-opacity="0"/>
    </linearGradient>
  </defs>
  <polygon class="flow-area" points="{area}"/>
  <polyline class="flow-line" points="{line}"/>
  <circle class="flow-pulse" cx="{lx:.1f}" cy="{ly:.1f}" r="4"/>
  <circle class="flow-dot" cx="{lx:.1f}" cy="{ly:.1f}" r="4"/>
</svg>'''


# ---------------------------------------------------------------------------
# Login gatekeeper
# ---------------------------------------------------------------------------
@app.before_request
def require_safety_login():
    if request.endpoint in {"login", "static"} or request.path.startswith("/api/"):
        return
    user = session.get("user") or {}
    if not all(user.get(k) for k in ("email", "name", "phone", "zone")):
        return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    contacts = _load_safety_contacts()
    if request.method == "POST":
        form = {k: request.form.get(k, "").strip() for k in ("name", "email", "phone", "zone")}
        if not all(form.values()):
            return render_template(
                "login.html",
                error_msg="All 4 fields (Your Name, Email Address, Phone Number, and Preferred Drainage Zone) "
                          "must be entered to access the system.",
                known_locations=KNOWN_LOCATIONS, prev_name=form["name"], prev_email=form["email"],
                prev_phone=form["phone"], safety_contacts=contacts)
        session["user"] = {**form, "login_at": _stamp()}
        _upsert_contact(contacts, **form)
        _save_safety_contacts(contacts)
        return redirect(url_for("index"))
    return render_template("login.html", known_locations=KNOWN_LOCATIONS, safety_contacts=contacts)


@app.route("/logout")
def logout():
    session.pop("user", None)
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# Template context
# ---------------------------------------------------------------------------
def _build_dashboard_context(active_page, tick_demo=False):
    with _lock:
        s = _snapshot(tick_demo)
        if tick_demo or not net_history["level"]:
            net_history["level"].append(s["avg_level"])
            net_history["flow"].append(s["avg_flow"])

        device_rows = [{**_device_row(d), "tank_svg": tank_svg(d["water_level"])} for d in s["device_list"]]
        alert_rows, levels = s["alert_rows"], s["levels"]
        contacts = _load_safety_contacts()
        return {
            "active_page": active_page,
            "devices": device_rows,
            "alerts": alert_rows,
            "alert_count": len(alert_rows),
            "critical_count": sum(1 for a in alert_rows if a["severity"] == "critical"),
            "warning_count": sum(1 for a in alert_rows if a["severity"] == "warning"),
            "offline_count": sum(1 for a in alert_rows if a["severity"] == "offline"),
            "online_count": s["online_count"],
            "total_count": len(device_rows),
            "avg_level": s["avg_level"],
            "avg_flow": s["avg_flow"],
            "highest_level": max(levels),
            "lowest_level": min(levels),
            "gauge_svg": gauge_svg(s["avg_level"]),
            "flow_chart_svg": flow_chart_svg(list(net_history["flow"])),
            "level_trend_svg": sparkline_svg(list(net_history["level"]), "#5CC8FF", 280, 90),
            "flow_trend_svg": sparkline_svg(list(net_history["flow"]), "#3D78FF", 280, 90),
            "demo_mode": be.demo_mode,
            "refresh_seconds": REFRESH_SECONDS,
            "now": _now().strftime("%H:%M:%S"),
            "safety_count": len(contacts),
            "contacts": contacts,
            "known_locations": KNOWN_LOCATIONS,
            "current_user": session.get("user"),
        }


# ---------------------------------------------------------------------------
# Page routes
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html", **_build_dashboard_context("twin", tick_demo=True))


@app.route("/nodes")
def nodes_page():
    return render_template("nodes.html", **_build_dashboard_context("nodes", tick_demo=True))


@app.route("/analytics")
@app.route("/alerts")
def alerts_page():
    return render_template("alerts.html", **_build_dashboard_context("alerts", tick_demo=True))


@app.route("/alerts/<alert_id>/resolve", methods=["POST"])
def resolve_alert(alert_id):
    _resolve(alert_id)
    return redirect(url_for("alerts_page"))


@app.route("/background")
@app.route("/safety")
@app.route("/contacts")
@app.route("/home")
def home():
    ctx = _build_dashboard_context("safety")
    ctx["status_msg"] = request.args.get("status_msg")
    ctx["test_alert_msg"] = request.args.get("test_alert_msg")
    return render_template("home.html", **ctx)


@app.route("/safety/register", methods=["POST"])
def safety_register():
    f = request.form
    name, email, phone = (f.get(k, "").strip() for k in ("name", "email", "phone"))
    if not email or not name:
        return redirect(url_for("home", status_msg="Please provide your name and a valid email address."))

    contacts = _load_safety_contacts()
    added = _upsert_contact(
        contacts, name, email, phone, f.get("zone", "All Zones").strip(),
        role=f.get("role", "Local Resident").strip(),
        alert_level=f.get("alert_level", "Critical & Warnings").strip(),
        triggers=f.getlist("alert_triggers") or DEFAULT_TRIGGERS)
    _save_safety_contacts(contacts)
    msg = (f"Registration successful! Safety alerts will now be dispatched to {email}." if added
           else f"Safety contact details updated successfully for {email}!")
    return redirect(url_for("home", status_msg=msg))


@app.route("/safety/delete/<contact_id>", methods=["POST"])
def safety_delete(contact_id):
    _save_safety_contacts([c for c in _load_safety_contacts() if c.get("id") != contact_id])
    return redirect(url_for("home", status_msg="Safety recipient unsubscribed successfully."))


@app.route("/safety/test-alert", methods=["POST"])
def safety_test_alert():
    email = request.form.get("email", "Subscriber")
    name = request.form.get("name", "Resident")
    zone = request.form.get("zone", "All Zones")
    with _lock:
        active = [a for a in alerts.values() if not a["resolved"]]
    sample_loc = zone if zone != "All Zones" else (active[0]["device_id"] if active else "Market Culvert")
    msg_text = active[0]["message"] if active else "Water level exceeded 90.0% threshold (Critical overflow risk)."
    preview = (
        f"<b>To:</b> {name} &lt;{email}&gt;<br>"
        f"<b>Subject:</b> 🚨 URGENT SAFETY ALERT: Drainage Surge Alert at {sample_loc}<br>"
        f"<b>Timestamp:</b> {_stamp(seconds=True)}<br>"
        f"<b>Status:</b> CRITICAL SURGE DETECTED<br>"
        f"<b>Details:</b> {msg_text}<br>"
        f"<b>Emergency Action Advice:</b> Avoid low-lying culvert crossings and pedestrian subways. "
        f"Municipal drainage team deployed.")
    return redirect(url_for("home", test_alert_msg=preview))


# ---------------------------------------------------------------------------
# Launcher — only runs for `python app.py` (not under gunicorn)
# ---------------------------------------------------------------------------
def _server_up():
    try:
        with urllib.request.urlopen(f"{LOCAL_URL}/login", timeout=1) as r:
            return r.status == 200
    except Exception:
        return False


def _drain(stream):
    for _ in stream:
        pass


def _start_tunnel():
    """Returns (process, public_url) or (None, None)."""
    if NGROK_DOMAIN:
        if NGROK_TOKEN:
            subprocess.run(["ngrok", "config", "add-authtoken", NGROK_TOKEN], capture_output=True)
        print(f"[*] Starting ngrok tunnel: https://{NGROK_DOMAIN} ...", flush=True)
        proc = subprocess.Popen(["ngrok", "http", f"--url={NGROK_DOMAIN}", str(PORT)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return proc, f"https://{NGROK_DOMAIN}"

    exe = os.path.join(DIR, "cloudflared.exe")
    if not os.path.exists(exe):
        print("[-] cloudflared.exe not found.", flush=True)
        return None, None
    print("[*] Requesting Cloudflare quick tunnel...", flush=True)
    proc = subprocess.Popen([exe, "tunnel", "--url", LOCAL_URL], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, bufsize=1)
    for line in proc.stdout:
        m = re.search(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", line)
        if m:
            threading.Thread(target=_drain, args=(proc.stdout,), daemon=True).start()
            return proc, m.group(0)
    proc.terminate()
    return None, None


def launch():
    print("=" * 65 + "\n 🌊 DRAINAGE MONITORING SYSTEM \n" + "=" * 65, flush=True)
    if _server_up():
        print(f"[+] Server already running on {LOCAL_URL}", flush=True)
    else:
        threading.Thread(target=lambda: app.run(host="0.0.0.0", port=PORT, debug=False, use_reloader=False),
                         daemon=True).start()
        for _ in range(20):
            time.sleep(0.5)
            if _server_up():
                print(f"[+] Flask server active on {LOCAL_URL}", flush=True)
                break

    tunnel, public_url = _start_tunnel()
    if not tunnel:
        print(f"[!] No public tunnel — local access only: {LOCAL_URL}", flush=True)
    else:
        with open(os.path.join(DIR, "live_urls.json"), "w") as f:
            json.dump({"local_url": LOCAL_URL, "public_url": public_url,
                       "permanent": bool(NGROK_DOMAIN), "started_at": time.time()}, f, indent=2)
        print(f"\n 🌐 Public link:  {public_url}", flush=True)
    print(f" 💻 Local link:   {LOCAL_URL}\n Keep this window open. Press Ctrl+C to stop.\n" + "=" * 65, flush=True)

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nShutting down...", flush=True)
        if tunnel:
            tunnel.terminate()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    launch()
