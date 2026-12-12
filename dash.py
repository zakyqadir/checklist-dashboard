"""Renderer dashboard Store Checklist — susunan 1:1 dengan DashboardModule.html (Apps Script).

Bagian (urut atas→bawah):
1. Filter bar: Tipe, Frekuensi, Status, Role, Store, tanggal from/to, quick period, "Data per".
2. 4 KPI: Rata-Rata Skor, Total Walkthrough, Defect/Temuan, Anomali Durasi (<5m).
3. Distribusi Status Checklist (stacked bar + hitungan per status).
4. Dua panel: Performa Auditor (toggle Per Auditor/Per Toko, filter ALL/ACTIVE/INACTIVE, top 6 + expand,
   Export CSV) dan Store Compliance (Opening/Regular/Closing/Status).
5. Daily Tracking 7 hari + MTD (toggle Per Toko/Per Staff, 4 kartu ringkas, Export CSV).
6. Checklist Report History (counter + tabel), Export CSV.

State UI lewat query string supaya tetap server-rendered tanpa JS framework.
"""

from __future__ import annotations

import html
import urllib.parse

CSS = """
:root{--bg:#f6f6f7;--card:#fff;--ink:#16171a;--muted:#6b7280;--line:#e4e4e7;--accent:#c7141a;
--ok:#0f7a3d;--warn:#b45309;--bad:#b91c1c}
:root[data-theme="light"]{--bg:#f6f6f7;--card:#fff;--ink:#16171a;--muted:#6b7280;--line:#e4e4e7;
--accent:#c7141a;--ok:#0f7a3d;--warn:#b45309;--bad:#b91c1c}
:root[data-theme="dark"]{--bg:#111214;--card:#191a1d;--ink:#ececef;--muted:#9aa0aa;
--line:#2a2c31;--accent:#f2595f;--ok:#4ade80;--warn:#fbbf24;--bad:#f87171}

--ok:#0f7a3d;--warn:#b45309;--bad:#b91c1c}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#111214;--card:#191a1d;--ink:#ececef;--muted:#9aa0aa;
--line:#2a2c31;--accent:#f2595f;--ok:#4ade80;--warn:#fbbf24;--bad:#f87171}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif}
a{color:var(--accent);text-decoration:none}
.top{display:flex;align-items:center;gap:10px;padding:12px 16px;border-bottom:1px solid var(--line);background:var(--card)}
.top h1{margin:0;font-size:15px}
.top .who{margin-left:auto;font-size:12px;color:var(--muted);display:flex;gap:10px;align-items:center}
.wrap{padding:14px 16px 40px;display:flex;flex-direction:column;gap:12px}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:12px;color:var(--muted)}
.bar form{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
select,input[type=date]{background:var(--card);color:var(--ink);border:1px solid var(--line);
border-radius:8px;padding:6px 8px;font:inherit}
.chip{border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:999px;
padding:4px 10px;font-size:11.5px}
.chip[aria-current="true"]{border-color:var(--accent);color:var(--accent)}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:8px;overflow:hidden}
.seg a{padding:5px 10px;font-size:11.5px;color:var(--muted);background:var(--card)}
.seg a[aria-current="true"]{background:var(--accent);color:#fff}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(158px,1fr));gap:10px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.kpi .t{font-size:10.5px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);font-weight:600}
.kpi .v{font-size:22px;font-weight:700;margin-top:3px}
.kpi .s{font-size:11px;color:var(--muted)}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.card h2{margin:0 0 10px;font-size:12px;font-weight:700;letter-spacing:.03em;text-transform:uppercase;
display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
.card h2 .n{color:var(--muted);font-weight:400;text-transform:none;letter-spacing:0}
.card-head{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:8px}
.progress{display:flex;height:10px;border-radius:999px;overflow:hidden;background:var(--line)}
.progress i{display:block;height:100%}
.legend{display:flex;gap:14px;flex-wrap:wrap;font-size:11px;color:var(--muted);margin-top:8px}
.legend b{color:var(--ink)}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media (max-width:980px){.grid2{grid-template-columns:1fr}}
.mini{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin-bottom:10px}
.mini div{border:1px solid var(--line);border-radius:10px;padding:8px 10px;background:var(--bg)}
.mini .t{font-size:9.5px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);font-weight:700}
.mini .v{font-size:15px;font-weight:700;margin-top:2px}
.mini .v small{font-size:10.5px;color:var(--muted);font-weight:600}
table{width:100%;border-collapse:collapse;font-size:12px}
th{text-align:left;color:var(--muted);font-weight:600;padding:7px 8px;border-bottom:1px solid var(--line);
white-space:nowrap;position:sticky;top:0;background:var(--card);font-size:10.5px;text-transform:uppercase;letter-spacing:.03em}
td{padding:6px 8px;border-bottom:1px solid var(--line)}
tr:last-child td{border-bottom:0}
.num{text-align:right;font-variant-numeric:tabular-nums}
.scroll{max-height:340px;overflow:auto}
.scroll-lg{max-height:480px;overflow:auto}
.muted{color:var(--muted)}
.ok{color:var(--ok);font-weight:700}.bad{color:var(--bad);font-weight:700}.warn{color:var(--warn);font-weight:700}
.sub{display:block;font-size:10.5px;color:var(--muted);font-weight:600}
.toolbar{display:flex;gap:6px;align-items:center;font-size:11px;color:var(--muted);flex-wrap:wrap}
.toolbar .btn{border:1px solid var(--line);border-radius:7px;padding:4px 9px;background:var(--card);color:var(--ink);font-size:11px}
.btn-primary{background:var(--accent);color:#fff;border:1px solid var(--accent)}
.login{min-height:100vh;display:grid;place-items:center;padding:24px}
.login .box{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:22px;width:100%;max-width:340px}
.login h1{margin:0 0 4px;font-size:16px}
.login p{margin:0 0 14px;color:var(--muted);font-size:12px}
.login input{width:100%;padding:9px 10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink);font:inherit;margin-bottom:10px}
.login button{width:100%;padding:10px;border:0;border-radius:8px;background:var(--accent);color:#fff;font:inherit;font-weight:600;cursor:pointer}
.err{color:var(--accent);font-size:12.5px;margin-top:8px}
"""


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def render(v: dict, profile: dict, embed: bool, base: str, theme: str = "") -> str:
    st = v["status"]
    total = v["total"] or 1
    perf_mode = v.get("perf_mode", "AUDITOR")
    perf_status = v.get("perf_status", "ALL")
    expanded = v.get("expanded", False)
    dt_mode = v.get("dt_mode", "STORE")

    def url(**kw):
        params = {
            "type": v["f_type"], "freq": v["f_freq"], "status": v["f_status"], "role": v["f_role"],
            "store": v["sel_store"], "from": v["from"], "to": v["to"], "q": v["quick"],
            "perf": perf_mode, "pf": perf_status, "exp": "1" if expanded else "",
            "dt": dt_mode, "embed": "1" if embed else "",
        }
        params.update(kw)
        return base + "/?" + urllib.parse.urlencode({k: x for k, x in params.items() if x != ""})

    # ---- filter bar
    def opts(pairs, current):
        return "".join(f'<option value="{esc(k)}"{" selected" if current == k else ""}>{esc(lab)}</option>'
                       for k, lab in pairs)

    type_sel = opts([("ALL", "Semua tipe"), ("OPENING", "Opening"), ("CLOSING", "Closing"),
                     ("REGULAR", "Regular")], v["f_type"])
    freq_sel = opts([("ALL", "Semua frekuensi"), ("Daily", "Daily"), ("Monthly", "Monthly")], v["f_freq"])
    status_sel = opts([("ALL", "Semua status"), ("Completed", "Completed"),
                       ("Waiting Follow Up", "Waiting Follow Up"),
                       ("Waiting Approval", "Waiting Approval"), ("Submitted", "Submitted")], v["f_status"])
    role_sel = opts([("ALL", "Semua role")] + [(r, r) for r in v["roles"]], v["f_role"])
    store_sel = "".join(
        f'<option value="{esc(c)}"{" selected" if v["sel_store"] == c else ""}>{esc(c)} · {esc(v["stores"].get(c, ""))}</option>'
        for c in v["allowed"])

    chips = "".join(
        f'<a class="chip" aria-current="{str(v["quick"] == code).lower()}" href="{url(q=code, **{"from": "", "to": ""})}">{esc(label)}</a>'
        for code, label in (("TODAY", "Hari Ini"), ("YESTERDAY", "Kemarin"), ("LAST7", "7 Hari"),
                            ("LAST30", "30 Hari"), ("RESET", "Reset")))

    # ---- KPI
    kpis = f"""<div class="kpis">
  <div class="kpi"><div class="t">Rata-Rata Skor</div><div class="v">{v["avg_score"]}%</div></div>
  <div class="kpi"><div class="t">Total Walkthrough</div><div class="v">{v["total"]}</div></div>
  <div class="kpi"><div class="t">Defect / Temuan</div><div class="v">{v["defects"]}</div></div>
  <div class="kpi"><div class="t">Anomali Durasi (&lt; 5m)</div><div class="v">{v["fast"]}</div></div>
</div>"""

    # ---- distribusi status
    segments = [("Completed", st["completed"], "var(--ok)"), ("Waiting Approval", st["approval"], "var(--warn)"),
                ("Waiting Follow Up", st["follow"], "var(--bad)"), ("Submitted", st["submitted"], "var(--muted)")]
    bar = "".join(f'<i style="width:{c / total * 100:.2f}%;background:{col}" title="{esc(n)}: {c}"></i>'
                  for n, c, col in segments)
    legend = "".join(f'<span>{esc(n)}: <b>{c}</b></span>' for n, c, _ in segments)

    # ---- performa (auditor / toko)
    if perf_mode == "AUDITOR":
        people = v["person_rows"]          # semua personil (tanpa filter is_active)
        if perf_status == "ACTIVE":
            people = [p for p in people if p["count"] > 0]
        elif perf_status == "INACTIVE":
            people = [p for p in people if p["count"] == 0]
        shown = people if expanded else people[:6]
        perf_head = ("<tr><th>Auditor</th><th>Toko</th><th class='num'>Frekuensi</th>"
                     "<th class='num'>Rata-Rata</th><th>Status</th></tr>")
        perf_body = "".join(
            f'<tr><td><b>{esc(p["name"])}</b><span class="sub">{esc(p["job"])}</span></td>'
            f'<td>{esc(p["store"])}</td><td class="num">{p["count"]}x</td>'
            f'<td class="num">{(round(p["score"] / p["count"]) if p["count"] else 0)}%</td>'
            f'<td>{"<span class=\'ok\'>Aktif</span>" if p["count"] else "<span class=\'bad\'>Belum Mengerjakan</span>"}</td></tr>'
            for p in shown)
        if len(people) > 6:
            more = ("▲ Ciutkan (Top 6)" if expanded else f"▼ Lihat Semua ({len(people)} Personil)")
            perf_body += (f'<tr><td colspan="5" style="text-align:center;padding:8px">'
                          f'<a href="{url(exp="" if expanded else 1)}">{esc(more)}</a></td></tr>')
        counter = f"{v.get('person_total', len(people))} Personil"
    else:
        rows = v["store_perf"]
        perf_head = ("<tr><th>Unit Toko</th><th class='num'>Total Kunjungan</th>"
                     "<th class='num'>Rata-Rata Skor</th><th class='num'>Defect</th></tr>")
        perf_body = "".join(
            f'<tr><td><b>{esc(r["code"])} - {esc(r["name"])}</b></td><td class="num">{r["count"]}x</td>'
            f'<td class="num">{(round(r["score"] / r["count"]) if r["count"] else 0)}%</td>'
            f'<td class="num" style="{"color:var(--accent);font-weight:700" if r["defects"] else ""}">{r["defects"]}</td></tr>'
            for r in rows)
        counter = f"{len(rows)} Unit Toko"

    perf_panel = f"""<div class="card">
  <div class="card-head">
    <div class="toolbar">
      <h2 style="margin:0">Performa {'Auditor' if perf_mode == 'AUDITOR' else 'Toko'} <span class="n">{esc(counter)}</span></h2>
      <span class="seg">
        <a href="{url(perf='AUDITOR', exp='')}" aria-current="{str(perf_mode == 'AUDITOR').lower()}">Per Auditor</a>
        <a href="{url(perf='STORE', exp='')}" aria-current="{str(perf_mode == 'STORE').lower()}">Per Toko</a>
      </span>
    </div>
    <div class="toolbar">
      <select onchange="location.href=this.value">
        <option value="{url(pf='ALL', exp='')}"{" selected" if perf_status == "ALL" else ""}>Semua Status Personil</option>
        <option value="{url(pf='ACTIVE', exp='')}"{" selected" if perf_status == "ACTIVE" else ""}>Aktif (≥ 1x)</option>
        <option value="{url(pf='INACTIVE', exp='')}"{" selected" if perf_status == "INACTIVE" else ""}>Belum Mengerjakan</option>
      </select>
      <a class="btn" href="{base}/export/perf?{urllib.parse.urlencode({'perf': perf_mode, 'type': v['f_type'], 'freq': v['f_freq'], 'status': v['f_status'], 'role': v['f_role'], 'store': v['sel_store'], 'from': v['from'], 'to': v['to'], 'q': v['quick']})}">Export CSV</a>
    </div>
  </div>
  <div class="scroll"><table><thead>{perf_head}</thead><tbody>{perf_body or
    '<tr><td colspan="5" class="muted">Tidak ada personil yang sesuai filter.</td></tr>'}</tbody></table></div>
</div>"""

    compliance_body = "".join(
        f'<tr><td><b>{esc(r["code"])} - {esc(r["name"])}</b></td>'
        f'<td class="num">{"<span class=\'ok\'>Sudah</span>" if r["opening"] else "<span class=\'bad\'>Belum</span>"}</td>'
        f'<td class="num"><b>{r["regular"]}x</b></td>'
        f'<td class="num">{"<span class=\'ok\'>Sudah</span>" if r["closing"] else "<span class=\'muted\'>Belum</span>"}</td>'
        f'<td class="num">{"Active" if r["regular"] else "-"}</td></tr>'
        for r in v["store_rows"])
    compliance_panel = f"""<div class="card">
  <div class="card-head"><h2 style="margin:0">Store Compliance <span class="n">{len(v["store_rows"])} unit · semua store</span></h2></div>
  <div class="scroll"><table><thead><tr><th>Unit Toko</th><th class="num">Opening</th><th class="num">Regular</th>
  <th class="num">Closing</th><th class="num">Status</th></tr></thead>
  <tbody>{compliance_body or '<tr><td colspan="5" class="muted">Belum ada data.</td></tr>'}</tbody></table></div>
</div>"""

    # ---- daily tracking
    s = v["summary"]
    mini = f"""<div class="mini">
  <div><div class="t">Toko Selesai Hari Ini</div><div class="v">{s["stores_today"]}/{s["stores_total"]}
    <small>{s["stores_pct"]}%</small></div></div>
  <div><div class="t">Personil Aktif Hari Ini</div><div class="v">{s["staff_today"]} <small>Personil</small></div></div>
  <div><div class="t">Rata-Rata Kepatuhan MTD</div><div class="v" style="color:var(--accent)">{s["mtd_avg"]}%
    <small>Bulan Berjalan</small></div></div>
  <div><div class="t">Total Audit 7 Hari Terakhir</div><div class="v">{s["last7_total"]} <small>Checklist</small></div></div>
</div>"""

    day_head = "".join(f'<th class="num">{esc(d[0])}<span class="sub">{esc(d[1])}</span></th>' for d in v["days"])
    if dt_mode == "STORE":
        dt_rows = "".join(
            f'<tr><td><b>{esc(r["code"])} - {esc(r["name"])}</b></td>'
            + "".join(f'<td class="num">{c if c else "·"}</td>' for c in r["days"])
            + f'<td class="num">{r["mtd_active"]}</td><td class="num">{r["mtd_total"]}</td>'
              f'<td class="num"><b>{r["mtd_pct"]}%</b></td></tr>'
            for r in v["matrix_rows"])
    else:
        dt_rows = "".join(
            f'<tr><td><b>{esc(r["name"])}</b><span class="sub">{esc(r["store"])} · {esc(r["job"])}</span></td>'
            + "".join(f'<td class="num">{c if c else "·"}</td>' for c in r["days"])
            + f'<td class="num">{r["mtd_active"]}</td><td class="num">{r["mtd_total"]}</td>'
              f'<td class="num"><b>{r["mtd_pct"]}%</b></td></tr>'
            for r in v["staff_rows"])

    daily_panel = f"""<div class="card">
  <div class="card-head">
    <div class="toolbar">
      <h2 style="margin:0">Daily Tracking <span class="n">7 hari terakhir &amp; MTD</span></h2>
      <span class="seg">
        <a href="{url(dt='STORE')}" aria-current="{str(dt_mode == 'STORE').lower()}">Per Toko</a>
        <a href="{url(dt='STAFF')}" aria-current="{str(dt_mode == 'STAFF').lower()}">Per Staff</a>
      </span>
    </div>
    <div class="toolbar">
      <a class="btn" href="{base}/export/daily?{urllib.parse.urlencode({'dt': dt_mode, 'type': v['f_type'], 'freq': v['f_freq'], 'status': v['f_status'], 'role': v['f_role'], 'store': v['sel_store']})}">Export CSV</a>
      <span class="muted">{len(v["matrix_rows"]) if dt_mode == "STORE" else len(v["staff_rows"])} baris</span>
    </div>
  </div>
  {mini}
  <div class="scroll-lg"><table><thead><tr><th>{'Unit Toko' if dt_mode == 'STORE' else 'Personil'}</th>{day_head}
  <th class="num">MTD Hari Aktif</th><th class="num">Total Hari</th><th class="num">Kepatuhan MTD</th></tr></thead>
  <tbody>{dt_rows or '<tr><td colspan="11" class="muted">Belum ada data.</td></tr>'}</tbody></table></div>
</div>"""

    # ---- riwayat
    hist_body = "".join(
        f'<tr><td class="muted">{esc(h["ts"])}</td><td>{esc(h["site"])} - {esc(h["site_name"])}</td>'
        f'<td>{esc(h["auditor"])}</td><td class="num">{esc(h["type"])}</td><td class="num">{esc(h["freq"])}</td>'
        f'<td class="num"><b>{h["score"]}%</b></td><td class="muted">{esc(h["status"])}</td></tr>'
        for h in v["history"])
    history_panel = f"""<div class="card">
  <div class="card-head"><h2 style="margin:0">Checklist Report History</h2>
    <div class="toolbar"><a class="btn" href="{base}/export/history?{urllib.parse.urlencode({'type': v['f_type'], 'freq': v['f_freq'], 'status': v['f_status'], 'role': v['f_role'], 'store': v['sel_store'], 'from': v['from'], 'to': v['to'], 'q': v['quick']})}">Export CSV</a>
    <span class="muted">{len(v["history"])} Laporan</span></div></div>
  <div class="scroll-lg"><table><thead><tr><th>Waktu (WIB)</th><th>Toko</th><th>Auditor</th>
  <th class="num">Tipe</th><th class="num">Frekuensi</th><th class="num">Skor</th><th>Status</th></tr></thead>
  <tbody>{hist_body or '<tr><td colspan="7" class="muted">Tidak ada laporan pada filter ini.</td></tr>'}</tbody></table></div>
</div>"""

    who = f'{esc(profile.get("name"))} · {esc(profile.get("role"))}'
    top = "" if embed else f"""<div class="top"><h1>Store Checklist Dashboard</h1>
<span class="muted">Data per: {esc(v["last_update"])}</span>
<span class="who">{who}<a href="{base}/logout">Keluar</a></span></div>"""

    return f"""<!DOCTYPE html><html lang="id"{f' data-theme="{theme}"' if theme else ""}><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">{'<meta http-equiv="refresh" content="120">' if embed else ''}<title>Store Checklist Dashboard</title>
<style>{CSS}</style></head><body>
{top}
<div class="wrap">
<div class="bar">
  <form method="get" action="{base}/">
    <span>Tipe</span><select name="type" onchange="this.form.submit()">{type_sel}</select>
    <span>Frekuensi</span><select name="freq" onchange="this.form.submit()">{freq_sel}</select>
    <span>Status</span><select name="status" onchange="this.form.submit()">{status_sel}</select>
    <span>Role</span><select name="role" onchange="this.form.submit()">{role_sel}</select>
    <select name="store" onchange="this.form.submit()"><option value="ALL">Semua store</option>{store_sel}</select>
    <input type="date" name="from" value="{esc(v["from"])}" onchange="this.form.submit()">
    <span>s/d</span>
    <input type="date" name="to" value="{esc(v["to"])}" onchange="this.form.submit()">
    <input type="hidden" name="q" value="">
    {'<input type="hidden" name="embed" value="1">' if embed else ''}
    <input type="hidden" name="perf" value="{esc(perf_mode)}">
    <input type="hidden" name="dt" value="{esc(dt_mode)}">
    <noscript><button class="btn" type="submit">Terapkan</button></noscript>
  </form>
  <span id="last7">{esc(v["period_label"])} · {v["total"]} laporan</span>
</div>
<div class="bar">{chips}<span class="muted">Data per: {esc(v["last_update"])}</span></div>
{kpis}
<div class="card"><h2>Distribusi Status Checklist <span class="n">{v["total"]} Laporan</span></h2>
  <div class="progress">{bar}</div><div class="legend">{legend}</div></div>
<div class="grid2">{perf_panel}{compliance_panel}</div>
{daily_panel}
{history_panel}
<p class="muted" style="font-size:11px">Sumber: Supabase <code>sc_audit_report</code>,
<code>sc_areas</code>, <code>core_store_config</code>, <code>core_employee_master</code>.
Input checklist &amp; foto tetap di app Apps Script.</p>
</div></body></html>"""
