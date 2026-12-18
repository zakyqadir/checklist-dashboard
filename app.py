"""checklist-dashboard — Store Checklist dashboard (read-only) untuk Portal Hub.

Meniru dashboard Apps Script (sc_audit / sc_audit_report / core_employee_master),
read-only. Di belakang portal: dilayani di control.mataharijakarta.cloud/checklist
(portal mem-proxy /checklist/* → 127.0.0.1:8096, prefix dibuang).

BASE env = prefix publik ("/checklist"), dipakai semua URL yang dipancarkan app.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import csv
import io
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import dash

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"
SECRET_FILE = ROOT / ".secret"

COOKIE = "sc_session"
import mds_sso as mds  # FEAT-025: kuki sesi bersama lintas subdomain
SESSION_TTL = 8 * 3600
MAX_FAILS = 5
FAIL_WINDOW = 600
MAX_BODY = 4096
JKT = timezone(timedelta(hours=7))


def load_env(path: Path = ENV_FILE) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        if key.strip() and key.strip() not in os.environ:
            os.environ[key.strip()] = val.strip().strip('"').strip("'")


def secret_key() -> bytes:
    if SECRET_FILE.exists():
        data = SECRET_FILE.read_bytes().strip()
        if len(data) >= 32:
            return data
    key = secrets.token_hex(32).encode()
    SECRET_FILE.write_bytes(key)
    return key


load_env()
BASE = (os.environ.get("APP_BASE") or "").rstrip("/")
PORTAL_CHANGE = os.environ.get(
    "PORTAL_CHANGE_URL", "https://control.mataharijakarta.cloud/change-password")
HOST = os.environ.get("SC_HOST", "127.0.0.1")
PORT = int(os.environ.get("SC_PORT", "8096"))
SECRET = secret_key()
SB_URL = (os.environ.get("LOC_SB_URL") or "").rstrip("/")
SB_KEY = os.environ.get("LOC_SB_KEY") or ""


def sso_secret() -> bytes:
    value = os.environ.get("SSO_SECRET") or ""
    if len(value) < 32:
        raise RuntimeError("SSO_SECRET belum diset (min 32 char)")
    return value.encode()


# ------------------------------------------------------------------ session/auth

def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64d(txt: str) -> bytes:
    return base64.urlsafe_b64decode(txt + "=" * (-len(txt) % 4))


def sign_session(user: dict) -> str:
    payload = dict(user, exp=int(time.time()) + SESSION_TTL)
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
    return f"{body}.{hmac.new(SECRET, body.encode(), hashlib.sha256).hexdigest()}"


def verify_session(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    body, _, mac = token.rpartition(".")
    if not hmac.compare_digest(mac, hmac.new(SECRET, body.encode(), hashlib.sha256).hexdigest()):
        return None
    try:
        payload = json.loads(_b64d(body))
    except Exception:
        return None
    if not isinstance(payload, dict) or int(payload.get("exp", 0)) < time.time():
        return None
    return payload


def read_sso(token: str) -> dict | None:
    if not token or "." not in token:
        return None
    body, _, sig = token.rpartition(".")
    if not hmac.compare_digest(sig, hmac.new(sso_secret(), body.encode(), hashlib.sha256).hexdigest()):
        return None
    try:
        data = json.loads(_b64d(body))
    except Exception:
        return None
    if not isinstance(data, dict) or float(data.get("exp", 0)) < time.time():
        return None
    return data if str(data.get("nik") or "").strip() else None


def sb_get(table: str, params: dict, page: int = 1000) -> list:
    if not SB_URL or not SB_KEY:
        raise RuntimeError("Supabase belum dikonfigurasi (.env)")
    base = f"{SB_URL}/rest/v1/{table}?" + urllib.parse.urlencode(params)
    out: list = []
    start = 0
    while True:
        req = urllib.request.Request(base, headers={
            "apikey": SB_KEY, "Authorization": f"Bearer {SB_KEY}", "Accept": "application/json",
            "Range-Unit": "items", "Range": f"{start}-{start + page - 1}",
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                chunk = json.loads(resp.read().decode("utf-8", "replace") or "[]")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"PostgREST {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise RuntimeError(f"PostgREST gagal: {type(exc).__name__}") from exc
        if not chunk:
            break
        out.extend(chunk)
        if len(chunk) < page:
            break
        start += page
    return out


_FAILS: dict[str, list[float]] = {}
_LOCK = threading.Lock()


def too_many(nik: str) -> bool:
    now = time.time()
    with _LOCK:
        hits = [t for t in _FAILS.get(nik, []) if now - t < FAIL_WINDOW]
        _FAILS[nik] = hits
        return len(hits) >= MAX_FAILS


def record_fail(nik: str) -> None:
    with _LOCK:
        _FAILS.setdefault(nik, []).append(time.time())


def profile_from_row(row: dict) -> dict:
    return {"nik": str(row.get("ID") or "").strip(), "name": str(row.get("Name") or "").strip(),
            "role": str(row.get("ROLE") or "").strip().upper(),
            "store": str(row.get("Store_Code") or "").strip()}


def profile_for_nik(nik: str) -> dict | None:
    rows = sb_get("core_employee_master", {
        "select": "ID,Name,ROLE,Store_Code,is_active",
        "ID": f"ilike.{nik.strip().upper()}", "is_active": "eq.true", "limit": "1"})
    return profile_from_row(rows[0]) if rows else None


def verify_pin(nik: str, pin: str) -> tuple[dict | None, str]:
    nik = " ".join(nik.split()).upper()
    pin = pin.strip()
    if not nik or not pin:
        return None, "NIK dan PIN wajib diisi."
    if too_many(nik):
        return None, "Terlalu banyak percobaan. Tunggu beberapa menit."
    rows = sb_get("core_employee_master", {
        "select": "ID,Name,ROLE,Store_Code,is_active,Password",
        "ID": f"ilike.{nik}", "is_active": "eq.true", "limit": "1"})
    if not rows:
        record_fail(nik)
        return None, "NIK tidak terdaftar atau tidak aktif."
    stored = str(rows[0].get("Password") or "")
    digest = hashlib.sha256(pin.encode()).hexdigest()
    if not stored or not (hmac.compare_digest(stored, pin) or hmac.compare_digest(stored.lower(), digest)):
        record_fail(nik)
        return None, "PIN salah."
    with _LOCK:
        _FAILS.pop(nik, None)
    return profile_from_row(rows[0]), ""


# ------------------------------------------------------------------------ data

def score_of(row: dict) -> float:
    """score_pct di DB 0..1 (kadang sudah 0..100) → persen."""
    s = num(row.get("score_pct"))
    return s * 100 if s <= 1.0 else s


def num(value) -> float:
    try:
        return float(str(value).replace("%", "").replace(",", ".").strip() or 0)
    except (TypeError, ValueError):
        return 0.0


def load_data() -> dict:
    audits = sb_get("sc_audit_report", {
        "select": "audit_id,submitted_at,site_code,site_name,region,auditor_nik,auditor_name,auditor_role,"
                  "job_title,division,audited_position,frequency,checklist_type,score_pct,total_pass,"
                  "total_fail,pace_flag,duration_seconds,process_status",
        "order": "submitted_at.desc", "limit": "50000"})
    stores = sb_get("core_store_config", {"select": "Store_Code,Store_Name,region,is_active", "limit": "500"})
    people = sb_get("core_employee_master", {"select": "ID,Name,ROLE,Store_Code,Job_Title,is_active", "limit": "2000"})
    return {"audits": audits, "stores": stores, "people": people}


def parse_ts(value) -> datetime | None:
    if not value:
        return None
    txt = str(value).replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(txt)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def day_of(value) -> str:
    dt = parse_ts(value)
    return dt.astimezone(JKT).strftime("%Y-%m-%d") if dt else ""


def scope_stores(profile: dict, codes: list[str]) -> list[str]:
    role = profile.get("role") or ""
    store = profile.get("store") or ""
    if role in ("RM", "ADMIN", "ADM") or store.upper() == "ALL" or not store:
        return codes
    return [store] if store in codes else [store]


def parse_period(qs: dict) -> tuple[str, str, str]:
    one = lambda k: (qs.get(k) or [""])[0]
    quick = one("q")
    today = datetime.now(JKT).date()
    if quick == "TODAY":
        return today.isoformat(), today.isoformat(), "Hari Ini"
    if quick == "YESTERDAY":
        d = (today - timedelta(days=1)).isoformat()
        return d, d, "Kemarin"
    if quick == "LAST7":
        return (today - timedelta(days=6)).isoformat(), today.isoformat(), "7 Hari"
    if quick == "LAST30":
        return (today - timedelta(days=29)).isoformat(), today.isoformat(), "30 Hari"
    if quick == "RESET":
        return "", "", "Semua data"
    return one("from"), one("to"), "Rentang"


def build_view(profile: dict, data: dict, qs: dict) -> dict:
    store_names = {}
    for s in data["stores"]:
        code = str(s.get("Store_Code") or "").strip()
        if code:
            store_names[code] = str(s.get("Store_Name") or "").strip()
    codes = sorted({c for c in store_names})
    # site code yang muncul di audit tapi belum ada di core_store_config tetap ditampilkan
    for r in data["audits"]:
        site = str(r.get("site_code") or "").strip()
        if re.fullmatch(r"\d{3}", site):
            store_names.setdefault(site, str(r.get("site_name") or "").strip())
            if site not in codes:
                codes.append(site)
    codes = sorted(set(codes))
    allowed = scope_stores(profile, codes)

    one = lambda k, d="": (qs.get(k) or [d])[0]
    f_type, f_freq, f_status, f_store = one("type", "ALL"), one("freq", "ALL"), one("status", "ALL"), one("store", "ALL")
    f_role = one("role", "ALL")
    perf_mode = "STORE" if one("perf").upper() == "STORE" else "AUDITOR"
    perf_status = one("pf", "ALL").upper()
    dt_mode = "STAFF" if one("dt").upper() == "STAFF" else "STORE"
    expanded = one("exp") == "1"
    d_from, d_to, period_label = parse_period(qs)
    sel_store = f_store if f_store in allowed else "ALL"

    rows = []
    all_scope = len(allowed) == len(codes)
    for r in data["audits"]:
        site = str(r.get("site_code") or "").strip()
        known = bool(re.fullmatch(r"\d{3}", site))
        if site not in allowed and not (all_scope and not known):
            continue
        if sel_store != "ALL" and site != sel_store:
            continue
        d = day_of(r.get("submitted_at"))
        if d_from and d and d < d_from:
            continue
        if d_to and d and d > d_to:
            continue
        if f_type != "ALL" and str(r.get("checklist_type") or "REGULAR").upper() != f_type:
            continue
        if f_freq != "ALL" and str(r.get("frequency") or "").lower() != f_freq.lower():
            continue
        if f_status != "ALL" and f_status.lower() not in str(r.get("process_status") or "").lower():
            continue
        if f_role != "ALL" and str(r.get("job_title") or "").strip() != f_role:
            continue
        rows.append(r)

    total = len(rows)
    avg_score = round(sum(score_of(r) for r in rows) / total) if total else 0
    defects = sum(int(num(r.get("total_fail"))) for r in rows)
    fast = sum(1 for r in rows if "SUSPECT_FAST" in str(r.get("pace_flag") or ""))

    status_counts = {"completed": 0, "approval": 0, "follow": 0, "submitted": 0}
    for r in rows:
        st = str(r.get("process_status") or "").lower()
        if "completed" in st or "selesai" in st or "approved" in st:
            status_counts["completed"] += 1
        elif "waiting approval" in st:
            status_counts["approval"] += 1
        elif "waiting follow up" in st or "action" in st:
            status_counts["follow"] += 1
        else:
            status_counts["submitted"] += 1

    # per store: kunjungan, rata-rata skor, defect
    per_store = {}
    for code in allowed:
        per_store[code] = {"code": code, "name": store_names.get(code, code), "count": 0,
                           "score": 0.0, "defects": 0, "opening": False, "closing": False, "regular": 0}
    for r in rows:
        b = per_store.get(str(r.get("site_code") or "").strip())
        if not b:
            continue
        b["count"] += 1
        b["score"] += score_of(r)
        b["defects"] += int(num(r.get("total_fail")))
        t = str(r.get("checklist_type") or "").upper().strip()
        f = str(r.get("frequency") or "").lower().strip()
        if t == "OPENING" or f == "opening":
            b["opening"] = True
        elif t == "CLOSING" or f == "closing":
            b["closing"] = True
        else:
            b["regular"] += 1
    store_rows = sorted(per_store.values(), key=lambda b: b["count"], reverse=True)

    # per auditor: daftar personil dari master (dalam scope store), lalu hitung dari data
    people_scope = []
    for p in data["people"]:
        code = str(p.get("Store_Code") or "").strip()
        if code not in allowed:
            continue
        if sel_store != "ALL" and code != sel_store:
            continue
        people_scope.append({"nik": str(p.get("ID") or "").strip(), "name": str(p.get("Name") or "").strip(),
                             "store": code, "job": str(p.get("Job_Title") or "").strip(),
                             "count": 0, "score": 0.0})
    by_nik = {p["nik"].upper(): p for p in people_scope}
    by_name = {p["name"].upper(): p for p in people_scope}
    for r in rows:
        nik = str(r.get("auditor_nik") or "").strip().upper()
        nm = str(r.get("auditor_name") or "").split("(")[0].strip().upper()
        person = by_nik.get(nik) or by_name.get(nm)
        if person:
            person["count"] += 1
            person["score"] += score_of(r)
    person_rows = sorted(people_scope, key=lambda p: p["count"], reverse=True)

    # matriks 7 hari: baris = store
    today = datetime.now(JKT).date()
    days = [(today - timedelta(days=i)) for i in range(6, -1, -1)]
    day_keys = [d.isoformat() for d in days]
    matrix = {}
    for code in allowed:
        matrix[code] = {"code": code, "name": store_names.get(code, code),
                        "days": {k: 0 for k in day_keys}, "mtd_active": set()}
    mtd_start = today.replace(day=1).isoformat()
    for r in data["audits"]:
        code = str(r.get("site_code") or "").strip()
        if code not in matrix:
            continue
        d = day_of(r.get("submitted_at"))
        if d in matrix[code]["days"]:
            matrix[code]["days"][d] += 1
        if d >= mtd_start:
            matrix[code]["mtd_active"].add(d)
    matrix_rows = []
    for code, m in matrix.items():
        active = len(m["mtd_active"])
        total_days = today.day
        matrix_rows.append({"code": code, "name": m["name"], "days": [m["days"][k] for k in day_keys],
                            "mtd_active": active, "mtd_total": total_days,
                            "mtd_pct": round(active / total_days * 100) if total_days else 0})

    history = [{
        "ts": (parse_ts(r.get("submitted_at")).astimezone(JKT).strftime("%d %b %H:%M")
               if parse_ts(r.get("submitted_at")) else ""),
        "site": str(r.get("site_code") or ""), "site_name": str(r.get("site_name") or ""),
        "auditor": str(r.get("auditor_name") or ""), "type": str(r.get("checklist_type") or ""),
        "freq": str(r.get("frequency") or ""), "score": round(score_of(r)),
        "fail": int(num(r.get("total_fail"))), "status": str(r.get("process_status") or ""),
    } for r in rows[:200]]

    # ringkasan harian (mengikuti kartu mini dashboard GAS)
    today_key = today.isoformat()
    last7 = [d.isoformat() for d in days]
    stores_today = len({str(r.get("site_code") or "").strip() for r in rows
                        if day_of(r.get("submitted_at")) == today_key})
    staff_today = len({str(r.get("auditor_name") or "").split("(")[0].strip().upper()
                       for r in rows if day_of(r.get("submitted_at")) == today_key})
    mtd_avg = round(sum(m["mtd_pct"] for m in matrix_rows) / len(matrix_rows)) if matrix_rows else 0
    last7_total = sum(1 for r in rows if day_of(r.get("submitted_at")) in last7)

    # matriks per staff (7 hari + MTD)
    staff_matrix = {}
    for p in people_scope:
        staff_matrix[p["nik"] or p["name"]] = {"name": p["name"], "store": p["store"], "job": p["job"],
                                               "days": {k: 0 for k in day_keys}, "mtd": set()}
    by_nik2 = {k.upper(): v for k, v in staff_matrix.items()}
    by_name2 = {v["name"].upper(): v for v in staff_matrix.values()}
    for r in rows:
        nik = str(r.get("auditor_nik") or "").strip().upper()
        nm = str(r.get("auditor_name") or "").split("(")[0].strip().upper()
        bucket = by_nik2.get(nik) or by_name2.get(nm)
        if not bucket:
            continue
        d = day_of(r.get("submitted_at"))
        if d in bucket["days"]:
            bucket["days"][d] += 1
        if d >= mtd_start:
            bucket["mtd"].add(d)
    staff_rows = []
    for b in staff_matrix.values():
        active = len(b["mtd"])
        total_days = today.day
        staff_rows.append({"name": b["name"], "store": b["store"], "job": b["job"],
                           "days": [b["days"][k] for k in day_keys], "mtd_active": active,
                           "mtd_total": total_days,
                           "mtd_pct": round(active / total_days * 100) if total_days else 0})
    staff_rows.sort(key=lambda r: sum(r["days"]), reverse=True)

    all_jobs = sorted({str(r.get("job_title") or "").strip() for r in data["audits"]
                       if str(r.get("job_title") or "").strip()})
    last_update = ""
    for r in data["audits"]:
        ts = parse_ts(r.get("submitted_at"))
        if ts:
            last_update = ts.astimezone(JKT).strftime("%d %b %Y %H:%M")
            break

    return {
        "total": total, "avg_score": avg_score, "defects": defects, "fast": fast,
        "f_role": f_role, "roles": all_jobs, "quick": one("q", ""),
        "perf_mode": perf_mode, "perf_status": perf_status, "expanded": expanded, "dt_mode": dt_mode,
        "store_perf": store_rows, "staff_rows": staff_rows, "last_update": last_update or "-",
        "summary": {"stores_today": stores_today, "stores_total": len(allowed),
                    "stores_pct": round(stores_today / len(allowed) * 100) if allowed else 0,
                    "staff_today": staff_today, "mtd_avg": mtd_avg, "last7_total": last7_total},
        "status": status_counts, "period_label": period_label, "from": d_from, "to": d_to,
        "allowed": allowed, "stores": store_names, "sel_store": sel_store,
        "f_type": f_type, "f_freq": f_freq, "f_status": f_status,
        "store_rows": store_rows, "person_rows": person_rows, "person_total": len(person_rows),
        "matrix_rows": matrix_rows, "days": [(d.strftime("%a"), d.strftime("%d/%m")) for d in days],
        "history": history,
    }


# ------------------------------------------------------------------------ html

CSS = """
:root{--bg:#f6f6f7;--card:#fff;--ink:#16171a;--muted:#6b7280;--line:#e4e4e7;--accent:#c7141a;
--ok:#0f7a3d;--warn:#b45309;--bad:#b91c1c}
@media (prefers-color-scheme:dark){:root{--bg:#111214;--card:#191a1d;--ink:#ececef;--muted:#9aa0aa;
--line:#2a2c31;--accent:#f2595f;--ok:#4ade80;--warn:#fbbf24;--bad:#f87171}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif}
a{color:var(--accent)}
.top{display:flex;align-items:center;gap:10px;padding:12px 16px;border-bottom:1px solid var(--line);background:var(--card)}
.top h1{margin:0;font-size:15px}
.top .who{margin-left:auto;font-size:12px;color:var(--muted);display:flex;gap:10px;align-items:center}
.wrap{padding:16px;display:flex;flex-direction:column;gap:12px}
.filters{display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:12px;color:var(--muted)}
select,input[type=date]{background:var(--card);color:var(--ink);border:1px solid var(--line);
border-radius:8px;padding:6px 8px;font:inherit}
.chip{border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:999px;
padding:5px 11px;font-size:12px;text-decoration:none}
.chip[aria-current="true"]{border-color:var(--accent);color:var(--accent)}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.kpi .t{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}
.kpi .v{font-size:22px;font-weight:700;margin-top:4px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px}
.card h2{margin:0 0 10px;font-size:13px;font-weight:650;display:flex;justify-content:space-between;gap:10px}
.card h2 .n{color:var(--muted);font-weight:400}
.progress{display:flex;height:10px;border-radius:999px;overflow:hidden;background:var(--line)}
.progress i{display:block;height:100%}
.legend{display:flex;gap:14px;flex-wrap:wrap;font-size:11px;color:var(--muted);margin-top:8px}
.legend b{color:var(--ink)}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media (max-width:980px){.grid2{grid-template-columns:1fr}}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;color:var(--muted);font-weight:600;padding:7px 8px;border-bottom:1px solid var(--line);white-space:nowrap;position:sticky;top:0;background:var(--card)}
td{padding:7px 8px;border-bottom:1px solid var(--line)}
.num{text-align:right;font-variant-numeric:tabular-nums}
.scroll{max-height:360px;overflow:auto}
.muted{color:var(--muted)}
.ok{color:var(--ok);font-weight:600}.bad{color:var(--bad);font-weight:600}
.login{min-height:100vh;display:grid;place-items:center;padding:24px}
.login .box{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:22px;width:100%;max-width:340px}
.login h1{margin:0 0 4px;font-size:16px}
.login p{margin:0 0 14px;color:var(--muted);font-size:12px}
input{width:100%;padding:9px 10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink);font:inherit;margin-bottom:10px}
button{width:100%;padding:10px;border:0;border-radius:8px;background:var(--accent);color:#fff;font:inherit;font-weight:600;cursor:pointer}
.err{color:var(--accent);font-size:12.5px;margin-top:8px}
"""


CHANGE_PW_PAGE = """<!DOCTYPE html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Ganti Password</title><style>
body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#f6f6f7;font:14px/1.5 "Segoe UI",system-ui,sans-serif;color:#16171a}}
.card{{background:#fff;border:1px solid #e4e4e7;border-radius:10px;padding:28px;width:min(420px,92vw);box-shadow:0 4px 14px rgba(0,0,0,.06)}}
h1{{font-size:16px;margin:0 0 4px}} .sub{{font-size:11px;color:#6b7280;margin:0}}
label{{display:block;font-size:11px;font-weight:600;margin:12px 0 4px}}
input{{width:100%;box-sizing:border-box;padding:10px 12px;border:1px solid #cbd5e1;border-radius:8px;font-size:14px}}
button{{width:100%;margin-top:18px;padding:11px;background:#c7141a;color:#fff;border:0;border-radius:8px;font-size:14px;font-weight:600;cursor:pointer}}
.err{{color:#991b1b;font-size:12px;margin-top:10px}}</style></head><body>
<form class="card" method="post" action="__BASE__/change-password">
<h1>Ganti Password</h1><p class="sub">Password baru: 6-64 karakter. Berlaku di semua app Matahari.</p>
<label>Password saat ini</label><input name="current" type="password" autocomplete="current-password" required>
<label>Password baru</label><input name="new" type="password" minlength="6" maxlength="64" autocomplete="new-password" required>
<label>Konfirmasi password baru</label><input name="confirm" type="password" autocomplete="new-password" required>
<p class="err">__ERR__</p>
<button type="submit">Simpan Password Baru</button>
</form></body></html>"""


def sb_set_password(nik: str, new_pw: str) -> bool:
    """FEAT-AUTH-SHA256: tulis sha256hex(new) ke core_employee_master (independen, tanpa portal)."""
    if not SB_URL or not SB_KEY:
        return False
    url = f"{SB_URL}/rest/v1/core_employee_master?ID=eq." + urllib.parse.quote(str(nik).strip().upper())
    payload = json.dumps({"Password": hashlib.sha256(new_pw.encode("utf-8")).hexdigest()}).encode()
    req = urllib.request.Request(url, data=payload, method="PATCH", headers={
        "apikey": SB_KEY, "Authorization": f"Bearer {SB_KEY}",
        "Content-Type": "application/json", "Prefer": "return=minimal"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()
        return True
    except Exception:
        return False


def check_current_password(nik: str, cur: str) -> bool:
    """Cocokkan password saat ini terhadap stored (plaintext warisan ATAU sha256hex)."""
    rows = sb_get("core_employee_master", {
        "select": "Password", "ID": f"eq.{str(nik).strip().upper()}", "limit": 1})
    stored = str((rows or [{}])[0].get("Password") or "")
    if not stored or not cur:
        return False
    d = hashlib.sha256(cur.encode("utf-8")).hexdigest()
    return hmac.compare_digest(stored, cur) or hmac.compare_digest(stored.lower(), d)


def page_login(error: str = "") -> str:
    err = f'<p class="err">{html.escape(error)}</p>' if error else ""
    return f"""<!DOCTYPE html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Store Checklist — Masuk</title>
<style>{CSS}</style></head><body><div class="login"><form class="box" method="post" action="{BASE}/login">
<h1>Store Checklist</h1><p>Dashboard walkthrough toko. Masuk dengan NIK dan PIN.</p>
<input name="nik" placeholder="NIK" autocomplete="username" required>
<input name="pin" type="password" placeholder="Password" autocomplete="current-password" required>
<button type="submit">Masuk</button>{err}</form></div></body></html>"""


def _pct(v: float) -> str:
    return f"{v:.0f}%"


def render_dashboard(v: dict, profile: dict, embed: bool, error: str = "") -> str:
    st = v["status"]
    total = v["total"] or 1
    segments = [
        ("completed", st["completed"], "var(--ok)"),
        ("approval", st["approval"], "var(--warn)"),
        ("follow", st["follow"], "var(--bad)"),
        ("submitted", st["submitted"], "var(--muted)"),
    ]
    bar = "".join(f'<i style="width:{c / total * 100:.1f}%;background:{col}"></i>' for _, c, col in segments)
    legend = "".join(f'<span>{n.capitalize()}: <b>{c}</b></span>' for n, c, _ in segments)

    def qs(**kw):
        params = {"q": "", "from": v["from"], "to": v["to"], "type": v["f_type"], "freq": v["f_freq"],
                  "status": v["f_status"], "store": v["sel_store"], "embed": "1" if embed else ""}
        params.update(kw)
        return "?" + urllib.parse.urlencode({k: x for k, x in params.items() if x})

    chips = "".join(
        f'<a class="chip" aria-current="{str(label == v["period_label"]).lower()}" href="{qs(q=code)}">{label}</a>'
        for code, label in (("TODAY", "Hari ini"), ("YESTERDAY", "Kemarin"), ("LAST7", "7 hari"),
                            ("LAST30", "30 hari"), ("RESET", "Semua")))

    type_sel = "".join(f'<option value="{k}"{" selected" if v["f_type"] == k else ""}>{lab}</option>'
                       for k, lab in (("ALL", "Semua tipe"), ("OPENING", "Opening"), ("CLOSING", "Closing"),
                                      ("REGULAR", "Regular")))
    freq_sel = "".join(f'<option value="{k}"{" selected" if v["f_freq"] == k else ""}>{lab}</option>'
                       for k, lab in (("ALL", "Semua frekuensi"), ("Daily", "Daily"), ("Monthly", "Monthly")))
    status_sel = "".join(f'<option value="{k}"{" selected" if v["f_status"] == k else ""}>{lab}</option>'
                         for k, lab in (("ALL", "Semua status"), ("Completed", "Completed"),
                                        ("Waiting Follow Up", "Waiting Follow Up"),
                                        ("Waiting Approval", "Waiting Approval"), ("Submitted", "Submitted")))
    store_sel = "".join(
        f'<option value="{html.escape(c)}"{" selected" if v["sel_store"] == c else ""}>{html.escape(c)} · {html.escape(v["stores"].get(c, ""))}</option>'
        for c in v["allowed"])

    store_rows = "".join(
        f'<tr><td>{html.escape(b["code"])} · {html.escape(b["name"])}</td>'
        f'<td class="num">{b["count"]}</td>'
        f'<td class="num">{(round(b["score"] / b["count"]) if b["count"] else 0)}%</td>'
        f'<td class="num">{b["defects"]}</td>'
        f'<td class="num">{(b["opening"] and "Sudah" or "Belum")}</td>'
        f'<td class="num">{b["regular"]}</td>'
        f'<td class="num">{(b["closing"] and "Sudah" or "Belum")}</td></tr>'
        for b in v["store_rows"])

    person_rows = "".join(
        f'<tr><td>{html.escape(p["name"])}<span class="muted" style="display:block;font-size:11px">{html.escape(p["job"])}</span></td>'
        f'<td>{html.escape(p["store"])}</td>'
        f'<td class="num">{p["count"]}x</td>'
        f'<td class="num">{(round(p["score"] / p["count"]) if p["count"] else 0)}%</td>'
        f'<td>{"<span class=\'ok\'>Aktif</span>" if p["count"] else "<span class=\'bad\'>Belum</span>"}</td></tr>'
        for p in v["person_rows"])

    head_days = "".join(f'<th class="num">{d[0]}<br><span class="muted">{d[1]}</span></th>' for d in v["days"])
    matrix_rows = "".join(
        f'<tr><td>{html.escape(m["code"])} · {html.escape(m["name"])}</td>'
        + "".join(f'<td class="num">{c or "·"}</td>' for c in m["days"])
        + f'<td class="num">{m["mtd_active"]}/{m["mtd_total"]}</td><td class="num">{m["mtd_pct"]}%</td></tr>'
        for m in v["matrix_rows"])

    history_rows = "".join(
        f'<tr><td class="muted">{html.escape(h["ts"])}</td><td>{html.escape(h["site"])} · {html.escape(h["site_name"])}</td>'
        f'<td>{html.escape(h["auditor"])}</td><td>{html.escape(h["type"])}</td><td>{html.escape(h["freq"])}</td>'
        f'<td class="num">{h["score"]}%</td><td class="num">{h["fail"]}</td>'
        f'<td class="muted">{html.escape(h["status"])}</td></tr>'
        for h in v["history"])

    who = f'{html.escape(profile.get("name") or "")} · {html.escape(profile.get("role") or "")}'
    top_bar = "" if embed else f"""<div class="top"><h1>Store Checklist Dashboard</h1>
<span class="who">{who}<a href="{BASE}/logout">Keluar</a></span></div>"""
    err = f'<div class="card"><b>{html.escape(error)}</b></div>' if error else ""

    return f"""<!DOCTYPE html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Store Checklist Dashboard</title>
<style>{CSS}</style></head><body>
{top_bar}
<div class="wrap">
{err}
<form class="filters" method="get">
  <span>Tipe</span><select name="type" onchange="this.form.submit()">{type_sel}</select>
  <span>Frekuensi</span><select name="freq" onchange="this.form.submit()">{freq_sel}</select>
  <span>Status</span><select name="status" onchange="this.form.submit()">{status_sel}</select>
  <select name="store" onchange="this.form.submit()"><option value="ALL">Semua store</option>{store_sel}</select>
  <input type="date" name="from" value="{html.escape(v["from"])}" onchange="this.form.submit()">
  <span class="muted">s/d</span>
  <input type="date" name="to" value="{html.escape(v["to"])}" onchange="this.form.submit()">
  {'<input type="hidden" name="embed" value="1">' if embed else ''}
  <input type="hidden" name="q" value="">
</form>
<div class="filters">{chips}<span class="muted">· {html.escape(v["period_label"])} · {v["total"]} laporan</span></div>

<div class="kpis">
  <div class="kpi"><div class="t">Rata-rata skor</div><div class="v">{v["avg_score"]}%</div></div>
  <div class="kpi"><div class="t">Total walkthrough</div><div class="v">{v["total"]}</div></div>
  <div class="kpi"><div class="t">Defect / temuan</div><div class="v">{v["defects"]}</div></div>
  <div class="kpi"><div class="t">Anomali durasi (&lt; 5m)</div><div class="v">{v["fast"]}</div></div>
</div>

<div class="card"><h2>Distribusi status checklist <span class="n">{v["total"]} laporan</span></h2>
  <div class="progress">{bar}</div>
  <div class="legend">{legend}</div>
</div>

<div class="grid2">
  <div class="card"><h2>Per forma auditor <span class="n">{v["person_total"]} personil</span></h2>
    <div class="scroll"><table><thead><tr><th>Personil</th><th>Store</th><th class="num">Kunjungan</th>
    <th class="num">Rata-rata</th><th>Status</th></tr></thead><tbody>{person_rows or
    '<tr><td colspan="5" class="muted">Tidak ada personil sesuai filter.</td></tr>'}</tbody></table></div></div>

  <div class="card"><h2>Store compliance <span class="n">{len(v["store_rows"])} unit</span></h2>
    <div class="scroll"><table><thead><tr><th>Unit toko</th><th class="num">Kunjungan</th>
    <th class="num">Rata-rata</th><th class="num">Defect</th><th class="num">Opening</th>
    <th class="num">Regular</th><th class="num">Closing</th></tr></thead><tbody>{store_rows}</tbody></table></div></div>
</div>

<div class="card"><h2>Kepatuhan harian (7 hari terakhir + MTD)</h2>
  <div class="scroll"><table><thead><tr><th>Unit toko</th>{head_days}
  <th class="num">MTD aktif</th><th class="num">Kepatuhan MTD</th></tr></thead>
  <tbody>{matrix_rows}</tbody></table></div>
  <p class="muted" style="font-size:11px;margin:8px 0 0">Angka per hari = jumlah walkthrough (· = tidak ada).
  MTD aktif = hari dalam bulan berjalan yang punya walkthrough, dibagi hari yang sudah berjalan.</p>
</div>

<div class="card"><h2>Riwayat walkthrough <span class="n">{min(len(v["history"]), 200)} baris terakhir</span></h2>
  <div class="scroll"><table><thead><tr><th>Waktu</th><th>Store</th><th>Auditor</th><th>Tipe</th>
  <th>Frekuensi</th><th class="num">Skor</th><th class="num">Defect</th><th>Status</th></tr></thead>
  <tbody>{history_rows or '<tr><td colspan="8" class="muted">Tidak ada data pada filter ini.</td></tr>'}</tbody></table></div>
</div>

<p class="muted" style="font-size:11px">Sumber: Supabase <code>sc_audit_report</code>, <code>core_store_config</code>,
<code>core_employee_master</code>. Input checklist &amp; foto tetap di app Apps Script.</p>
</div></body></html>"""


# --------------------------------------------------------------------- handler

class Handler(BaseHTTPRequestHandler):
    server_version = "ChecklistDash/1.0"
    protocol_version = "HTTP/1.1"

    def _cookies(self) -> dict:
        out = {}
        for part in (self.headers.get("Cookie") or "").split(";"):
            if "=" in part:
                k, val = part.split("=", 1)
                out[k.strip()] = val.strip()
        return out

    def _user(self) -> dict | None:
        return verify_session(self._cookies().get(COOKIE))

    def _send(self, code: int, body: bytes, ctype: str,
              headers: dict | list | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        pairs = (list(headers.items()) if isinstance(headers, dict)
                 else list(headers or []))
        for k, val in pairs:
            self.send_header(k, val)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _html(self, code: int, text: str, headers: dict | None = None) -> None:
        self._send(code, text.encode("utf-8"), "text/html; charset=utf-8", headers)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj).encode(), "application/json; charset=utf-8")

    def _redirect(self, loc: str, headers: dict | list | None = None) -> None:
        pairs = [("Location", loc)]
        if headers:
            pairs += (list(headers.items()) if isinstance(headers, dict) else list(headers))
        self._send(303, b"", "text/plain; charset=utf-8", pairs)

    def _sec(self) -> bool:
        return (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"

    def _host(self) -> str:
        return self.headers.get("Host") or ""

    def _mds_clear(self) -> list:
        """FEAT-025: sapu kuki bersama — logout / sso-gagal (anti-loop bootstrap)."""
        return mds.headers(clear=True, host=self._host(), secure=self._sec())

    def _mds_user(self) -> dict | None:
        """Kuki bersama -> profil segar dari master (is_active). None bila invalid."""
        data = mds.read(self._cookies().get(mds.MDS_COOKIE))
        if not data:
            return None
        try:
            profile = profile_for_nik(str(data["nik"]))
        except RuntimeError:
            return None
        if not profile:
            return None
        return {"nik": str(profile.get("nik") or data["nik"]),
                "name": str(profile.get("name") or ""), "role": str(profile.get("role") or ""),
                "store": str(profile.get("store") or "")}

    def _cookie(self, token: str | None, mds_user: dict | None = None,
                clear_mds: bool = False) -> list:
        bits = [f"{COOKIE}={token or ''}", "Path=/", "HttpOnly", "SameSite=Lax",
                f"Max-Age={SESSION_TTL if token else 0}"]
        if self._sec():
            bits.append("Secure")
        out = [("Set-Cookie", "; ".join(bits))]
        out += mds.headers(user=mds_user, clear=clear_mds, host=self._host(), secure=self._sec())
        return out

    def _path(self) -> tuple[str, dict]:
        parts = urllib.parse.urlsplit(self.path)
        path = parts.path
        if BASE and path.startswith(BASE):
            path = path[len(BASE):] or "/"
        return path, urllib.parse.parse_qs(parts.query)

    def do_GET(self) -> None:  # noqa: N802
        path, qs = self._path()
        one = lambda k, d="": (qs.get(k) or [d])[0]
        embed = one("embed") == "1"

        if path == "/health":
            return self._json(200, {"status": "ok", "sb": bool(SB_URL and SB_KEY), "base": BASE})
        if path == "/sso":
            data = read_sso(one("token"))
            if not data:
                # token handoff portal (90 dtk) basi — JANGAN sapu kuki bersama 12 jam
                return self._redirect(f"{BASE}/login")
            try:
                profile = profile_for_nik(str(data["nik"]))
            except RuntimeError:
                return self._redirect(f"{BASE}/login")
            if not profile:
                return self._redirect(f"{BASE}/login")
            target = one("next", f"{BASE}/")
            if not target.startswith("/") or target.startswith("//"):
                target = f"{BASE}/"
            return self._redirect(target, self._cookie(sign_session(profile)))
        if path == "/change-password":
            return self._html(200, CHANGE_PW_PAGE.replace("__BASE__", BASE))

        if path == "/login":
            if self._user():
                return self._redirect(f"{BASE}/")
            _u = self._mds_user()  # FEAT-025: login sekali, masuk semua app
            if _u:
                return self._redirect(f"{BASE}/", self._cookie(sign_session(_u), mds_user=_u))
            return self._html(200, page_login())
        if path == "/logout":
            return self._redirect(f"{BASE}/login", self._cookie(None, clear_mds=True))
        if path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")

        user = self._user()
        if not user:
            return self._redirect(f"{BASE}/login")
        if path.startswith("/export/"):
            try:
                data = load_data()
                view = build_view(user, data, qs)
            except RuntimeError as exc:
                return self._send(503, str(exc).encode(), "text/plain; charset=utf-8")
            kind = path.split("/")[-1]
            rows = []
            if kind == "perf" and view["perf_mode"] == "AUDITOR":
                rows.append(["Auditor", "Job Title", "Store", "Frekuensi", "Rata-Rata Skor", "Status"])
                for p in view["person_rows"]:
                    rows.append([p["name"], p["job"], p["store"], p["count"],
                                 round(p["score"] / p["count"]) if p["count"] else 0,
                                 "Aktif" if p["count"] else "Belum Mengerjakan"])
            elif kind == "perf":
                rows.append(["Unit Toko", "Nama", "Total Kunjungan", "Rata-Rata Skor", "Defect"])
                for r in view["store_perf"]:
                    rows.append([r["code"], r["name"], r["count"],
                                 round(r["score"] / r["count"]) if r["count"] else 0, r["defects"]])
            elif kind == "daily" and view["dt_mode"] == "STORE":
                rows.append(["Unit Toko", "Nama"] + [d[1] for d in view["days"]]
                            + ["MTD Hari Aktif", "Total Hari", "Kepatuhan MTD (%)"])
                for r in view["matrix_rows"]:
                    rows.append([r["code"], r["name"]] + r["days"]
                                + [r["mtd_active"], r["mtd_total"], r["mtd_pct"]])
            elif kind == "daily":
                rows.append(["Personil", "Store", "Job Title"] + [d[1] for d in view["days"]]
                            + ["MTD Hari Aktif", "Total Hari", "Kepatuhan MTD (%)"])
                for r in view["staff_rows"]:
                    rows.append([r["name"], r["store"], r["job"]] + r["days"]
                                + [r["mtd_active"], r["mtd_total"], r["mtd_pct"]])
            else:
                rows.append(["Waktu (WIB)", "Toko", "Nama Toko", "Auditor", "Tipe", "Frekuensi", "Skor", "Status"])
                for h in view["history"]:
                    rows.append([h["ts"], h["site"], h["site_name"], h["auditor"], h["type"], h["freq"],
                                 h["score"], h["status"]])
            buf = io.StringIO()
            csv.writer(buf).writerows(rows)
            body = buf.getvalue().encode("utf-8")
            return self._send(200, body, "text/csv; charset=utf-8",
                              {"Content-Disposition": f'attachment; filename="checklist-{kind}.csv"'})
        if path != "/":
            return self._send(404, b"not found", "text/plain; charset=utf-8")

        try:
            data = load_data()
            view = build_view(user, data, qs)
        except RuntimeError as exc:
            return self._html(503, page_login(f"Data tidak bisa dimuat: {exc}"))
        return self._html(200, dash.render(view, user, embed, BASE, theme=(self._cookies().get("ph_theme") or "")))

    def do_POST(self) -> None:  # noqa: N802
        path, _ = self._path()
        if path not in ("/login", "/change-password"):
            return self._send(404, b"not found", "text/plain; charset=utf-8")
        try:
            length = min(int(self.headers.get("Content-Length") or 0), MAX_BODY)
        except ValueError:
            length = 0
        form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8", "replace") if length else "")

        if path == "/change-password":
            cur = (form.get("current") or [""])[0]
            nw = (form.get("new") or [""])[0].strip()
            cf = (form.get("confirm") or [""])[0].strip()
            nik = (form.get("nik") or [""])[0].strip()
            err = ""
            if len(nw) < 6 or len(nw) > 64:
                err = "Password harus 6-64 karakter."
            elif nw not in (cf,):
                err = "Konfirmasi password tidak sama."
            elif nw in ("1234",):
                err = "Password baru tidak boleh PIN default."
            elif not check_current_password(nik, cur):
                err = "Password saat ini salah."
            elif not sb_set_password(nik, nw):
                err = "Gagal menyimpan ke cloud."
            if err:
                return self._html(400, CHANGE_PW_PAGE.replace("__BASE__", BASE).replace("__ERR__", err))
            u = self._user()
            if u:
                return self._redirect(BASE + "/", self._cookie(
                    sign_session(dict(u, must_change=False)), mds_user=dict(u, must_change=False)))
            return self._redirect(BASE + "/login")
        nik = (form.get("nik") or [""])[0]
        pin = (form.get("pin") or [""])[0]
        try:
            user, err = verify_pin(nik, pin)
        except RuntimeError as exc:
            return self._html(503, page_login(f"Master data tidak terjangkau: {exc}"))
        if not user:
            return self._html(429 if "Terlalu banyak" in err else 401, page_login(err))
        if pin in ("1234",):
            # FEAT-AUTH-SHA256: wajib ganti PIN default (halaman mandiri)
            return self._redirect(BASE + "/change-password", self._mds_clear())
        return self._redirect(f"{BASE}/", self._cookie(sign_session(user), mds_user=user))

    def log_message(self, fmt: str, *args) -> None:
        path = urllib.parse.urlsplit(self.path).path if hasattr(self, "path") else "-"
        print(f'{self.address_string()} {self.command} {path} {args[1] if len(args) > 1 else ""}'.strip(), flush=True)


class Server(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


def main() -> int:
    if not (SB_URL and SB_KEY):
        print("WARN: LOC_SB_URL / LOC_SB_KEY kosong", flush=True)
    try:
        srv = Server((HOST, PORT), Handler)
    except OSError as exc:
        print(f"FATAL: tidak bisa bind {HOST}:{PORT} — {exc}", flush=True)
        return 1
    print(f"checklist-dashboard on http://{HOST}:{PORT}{BASE or '/'}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
