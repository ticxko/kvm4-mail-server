#!/usr/bin/env python3
"""
Orion ERP — Laporan Mingguan (weekly report).

Reads the shared `orion_db` (read-only) and emails an HTML summary as
oliver@ratunda.id via the local sendmail binary (DKIM-signed by OpenDKIM).

Designed to run ON kvm4 with bellatrix-python's venv interpreter:
    /opt/orion/bellatrix-python/.venv/bin/python weekly_report.py

Config (first found wins): env vars, or KEY=VALUE lines in a sidecar file
pointed to by REPORT_ENV_FILE (default: ./.report.env next to this script).

Required:  REPORT_DB_URL = postgresql://report_reader:<pw>@localhost:5432/orion_db
Optional:  REPORT_RECIPIENTS = comma-separated (default ticxko@gmail.com)

Flags:
    --dry-run     build the email but write the HTML to a file instead of sending
    --to a@b,c@d  override recipients for this run
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.request
from datetime import datetime
from decimal import Decimal
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate

import psycopg

# ----------------------------------------------------------------------------- config
HERE = os.path.dirname(os.path.abspath(__file__))
SENDER = "oliver@ratunda.id"
SENDER_NAME = "Oliver Ratunda"
SENDMAIL = "/usr/sbin/sendmail"
REPORT_YEAR = 2026


def load_config() -> dict:
    cfg = dict(os.environ)
    env_file = os.environ.get("REPORT_ENV_FILE", os.path.join(HERE, ".report.env"))
    if os.path.exists(env_file):
        with open(env_file) as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                cfg.setdefault(k.strip(), v.strip())
    return cfg


# ----------------------------------------------------------------------------- helpers
ID_MONTHS = [
    "", "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
]
ID_DAYS = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]

# enum -> (label Indonesia, warna badge)
LEAD_STATUS = {
    "PROSPECT":  ("Prospek",       "#64748b"),
    "QUALIFIED": ("Terkualifikasi", "#2563eb"),
    "PROPOSAL":  ("Proposal",      "#d97706"),
    "WON":       ("Menang",        "#16a34a"),
    "LOST":      ("Kalah",         "#dc2626"),
}
PROJECT_STATUS = {
    "ACTIVE":    ("Aktif",      "#16a34a"),
    "COMPLETED": ("Selesai",    "#2563eb"),
    "ON_HOLD":   ("Tertunda",   "#d97706"),
    "CANCELLED": ("Dibatalkan", "#dc2626"),
}
INVOICE_STATUS = {
    "DRAFT":     ("Draft",    "#64748b"),
    "SENT":      ("Terkirim", "#2563eb"),
    "PARTIAL":   ("Sebagian", "#d97706"),
    "PAID":      ("Lunas",    "#16a34a"),
    "OVERDUE":   ("Jatuh Tempo", "#dc2626"),
    "CANCELLED": ("Batal",    "#94a3b8"),
}
BUSINESS_LINE = {
    "RATUNDA_RENOVASI": "Ratunda",
    "POIESIS_STUDIO": "Poiesis",
    "ALL": "Umum",
}


def rupiah(value) -> str:
    if value is None:
        return "Rp 0"
    n = int(Decimal(value).quantize(Decimal("1")))
    return "Rp " + f"{n:,}".replace(",", ".")


def _id_num(s: str) -> str:
    # Convert "1,234.5" (en) -> "1.234,5" (id)
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def juta(value) -> str:
    """Format a Rupiah amount in millions, Indonesian separators. 271200000 -> 271,2"""
    if value is None:
        return "—"
    return _id_num(f"{float(value) / 1e6:,.1f}")


def pct(value) -> str:
    if value is None:
        return "—"
    return _id_num(f"{float(value):,.1f}")


def id_date(dt: datetime) -> str:
    if dt is None:
        return "-"
    return f"{ID_DAYS[dt.weekday()]}, {dt.day} {ID_MONTHS[dt.month]} {dt.year}"


def short_date(dt: datetime) -> str:
    return "-" if dt is None else f"{dt.day} {ID_MONTHS[dt.month][:3]} {dt.year}"


def badge(label: str, color: str) -> str:
    return (
        f'<span style="display:inline-block;padding:2px 9px;border-radius:11px;'
        f'background:{color};color:#fff;font-size:11px;font-weight:600;'
        f'white-space:nowrap;">{label}</span>'
    )


# ----------------------------------------------------------------------------- queries
def fetch(conn) -> dict:
    data: dict = {}
    with conn.cursor() as cur:
        # --- Leads: count by status for the report year ----------------------
        cur.execute(
            """
            select status::text, count(*)
            from leads
            where split_part(lead_code, '-', 2) = %s
            group by status
            """,
            (str(REPORT_YEAR),),
        )
        data["lead_counts"] = {r[0]: r[1] for r in cur.fetchall()}

        # --- Leads: latest 10 in active pipeline (Prospek/Qualified/Proposal) -
        cur.execute(
            """
            select lead_code, client_name, client_address, status::text,
                   business_line::text, estimated_value, created_at
            from leads
            where status in ('PROSPECT', 'QUALIFIED', 'PROPOSAL')
            order by created_at desc
            limit 10
            """
        )
        data["latest_leads"] = cur.fetchall()

        # --- Projects: count by business line + status (report year) ---------
        cur.execute(
            """
            select "businessLine"::text, status::text, count(*)
            from projects
            where date_part('year', "createdAt") = %s
            group by 1, 2
            """,
            (REPORT_YEAR,),
        )
        data["project_counts"] = cur.fetchall()

        # Active-project financials come from the canonical project-financial
        # API (GL-based), not the invoices table — see fetch_project_financials().

        # --- Cash month-to-date (incoming = debit, outgoing = credit) --------
        cur.execute(
            """
            select coalesce(sum(jl.debit), 0), coalesce(sum(jl.credit), 0)
            from journal_lines jl
            join journal_entries je on je.id = jl."journalEntryId"
            join accounts a on a.id = jl."accountId"
            where (a."isCash" or a."isBank")
              and je.date >= date_trunc('month', now())
              and je.date <= now()
            """
        )
        inc, out = cur.fetchone()
        data["cash_mtd"] = {"incoming": inc, "outgoing": out}

        # --- Last 5 journal transactions -------------------------------------
        cur.execute(
            """
            select je.date, je.description, je."sourceType"::text,
                   (select coalesce(sum(debit), 0)
                      from journal_lines where "journalEntryId" = je.id)
            from journal_entries je
            order by je.date desc, je."createdAt" desc
            limit 5
            """
        )
        data["last_txns"] = cur.fetchall()

    return data


def fetch_project_financials(cfg: dict) -> list[dict]:
    """Pull GL-based per-project financials from the canonical
    project-financial endpoint (same engine as the Orion accounting UI), so the
    email and the app agree. Returns [] on any failure (report still sends)."""
    base = cfg.get("ACCOUNTING_API_URL", "http://localhost:8000").rstrip("/")
    key = cfg.get("ACCOUNTING_API_KEY")
    if not key:
        sys.stderr.write("WARN: ACCOUNTING_API_KEY not set; project financials skipped\n")
        return []
    req = urllib.request.Request(
        f"{base}/api/accounting/project-financial",
        headers={"X-API-Key": key},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read()).get("projects", [])
    except Exception as exc:  # noqa: BLE001 — never let the report die on this
        sys.stderr.write(f"WARN: project-financial fetch failed: {exc}\n")
        return []


def is_2026(code: str | None) -> bool:
    # Code shape e.g. R-KN06-26IV-PASO-LANT — 3rd segment carries the year (26).
    parts = (code or "").split("-")
    return len(parts) >= 3 and parts[2].startswith("26")


# ----------------------------------------------------------------------------- html
CARD = (
    "background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;"
    "padding:18px 20px;margin:0 0 18px 0;"
)
TH = (
    "text-align:left;padding:7px 10px;font-size:11px;text-transform:uppercase;"
    "letter-spacing:.04em;color:#64748b;border-bottom:2px solid #e2e8f0;"
)
TD = "padding:8px 10px;font-size:13px;color:#0f172a;border-bottom:1px solid #f1f5f9;"


def section_title(icon: str, text: str) -> str:
    return (
        f'<h2 style="margin:0 0 12px 0;font-size:17px;color:#0f172a;">'
        f'{icon}&nbsp; {text}</h2>'
    )


def build_html(data: dict, now: datetime) -> str:
    p = []
    p.append(
        '<div style="max-width:680px;margin:0 auto;font-family:'
        "-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;"
        'background:#f8fafc;padding:24px;color:#0f172a;">'
    )
    # header
    p.append(
        '<div style="background:linear-gradient(135deg,#1e293b,#334155);'
        'border-radius:14px;padding:22px 24px;margin-bottom:20px;color:#fff;">'
        '<div style="font-size:13px;opacity:.8;letter-spacing:.05em;">'
        'ORION ERP &middot; RATUNDA</div>'
        '<div style="font-size:23px;font-weight:700;margin-top:4px;">'
        '📋 Laporan Mingguan</div>'
        f'<div style="font-size:13px;opacity:.85;margin-top:6px;">'
        f'Per {id_date(now)} &middot; pukul {now:%H:%M} WIB</div>'
        '</div>'
    )

    # ===================================================== LEADS
    p.append(f'<div style="{CARD}">')
    p.append(section_title("📊", "Leads"))
    total_leads = sum(data["lead_counts"].values())
    p.append(
        f'<div style="font-size:13px;color:#475569;margin-bottom:12px;">'
        f'Total leads {REPORT_YEAR}: '
        f'<b style="color:#0f172a;font-size:15px;">{total_leads}</b></div>'
    )
    # status chips
    p.append('<div style="margin-bottom:16px;">')
    for status, (label, color) in LEAD_STATUS.items():
        n = data["lead_counts"].get(status, 0)
        p.append(
            f'<span style="display:inline-block;margin:0 8px 8px 0;">'
            f'{badge(f"{label}: {n}", color)}</span>'
        )
    p.append("</div>")
    # latest 10 (active pipeline)
    p.append(
        '<div style="font-size:12px;font-weight:600;color:#475569;'
        'margin-bottom:6px;">🆕 10 Leads Terbaru '
        '<span style="font-weight:400;color:#94a3b8;">'
        '(Prospek · Terkualifikasi · Proposal)</span></div>'
    )
    p.append('<table style="width:100%;border-collapse:collapse;">')
    p.append(
        f'<tr><th style="{TH}">Kode</th><th style="{TH}">Klien</th>'
        f'<th style="{TH}">Lini</th><th style="{TH}">Status</th>'
        f'<th style="{TH};text-align:right;">Estimasi</th></tr>'
    )
    for code, client, addr, status, bl, est, _created in data["latest_leads"]:
        lbl, col = LEAD_STATUS.get(status, (status, "#64748b"))
        client_cell = client
        if addr:
            client_cell += f'<br><span style="color:#94a3b8;">{addr}</span>'
        p.append(
            f'<tr><td style="{TD};vertical-align:top;">{code}</td>'
            f'<td style="{TD}">{client_cell}</td>'
            f'<td style="{TD};vertical-align:top;">{BUSINESS_LINE.get(bl, bl)}</td>'
            f'<td style="{TD};vertical-align:top;">{badge(lbl, col)}</td>'
            f'<td style="{TD};text-align:right;vertical-align:top;">'
            f'{rupiah(est) if est else "-"}</td></tr>'
        )
    p.append("</table></div>")

    # ===================================================== PROJECTS
    p.append(f'<div style="{CARD}">')
    p.append(section_title("🏗️", "Proyek"))
    # roll counts into {bl: {status: n}}
    by_bl: dict = {}
    for bl, st, n in data["project_counts"]:
        by_bl.setdefault(bl, {})[st] = n
    grand = sum(n for d in by_bl.values() for n in d.values())
    p.append(
        f'<div style="font-size:13px;color:#475569;margin-bottom:14px;">'
        f'Total proyek {REPORT_YEAR}: '
        f'<b style="color:#0f172a;font-size:15px;">{grand}</b></div>'
    )
    for bl_key in ("RATUNDA_RENOVASI", "POIESIS_STUDIO"):
        counts = by_bl.get(bl_key, {})
        sub = sum(counts.values())
        p.append(
            f'<div style="font-size:13px;font-weight:600;margin:6px 0 8px 0;">'
            f'{BUSINESS_LINE[bl_key]} '
            f'<span style="color:#64748b;font-weight:400;">({sub})</span></div>'
        )
        p.append('<div style="margin-bottom:14px;">')
        for status, (label, color) in PROJECT_STATUS.items():
            n = counts.get(status, 0)
            if n:
                p.append(
                    f'<span style="display:inline-block;margin:0 8px 8px 0;">'
                    f'{badge(f"{label}: {n}", color)}</span>'
                )
        p.append("</div>")

    # active projects — GL-based financial performance (canonical engine)
    p.append(
        '<div style="font-size:12px;font-weight:600;color:#475569;'
        'margin:6px 0;">📈 Kinerja Finansial — Proyek Aktif '
        '<span style="font-weight:400;color:#94a3b8;">(sumber: GL / akuntansi)</span></div>'
    )
    actives = sorted(
        [r for r in data["proj_fin"]
         if r.get("status") == "ACTIVE" and is_2026(r.get("code"))],
        key=lambda r: (r.get("businessLine") or "", r.get("code") or ""),
    )
    p.append('<table style="width:100%;border-collapse:collapse;">')
    p.append(
        f'<tr><th style="{TH}">Proyek</th>'
        f'<th style="{TH};text-align:right;">Kontrak</th>'
        f'<th style="{TH};text-align:right;">Diterima</th>'
        f'<th style="{TH};text-align:right;">Sisa</th>'
        f'<th style="{TH};text-align:right;">Biaya</th>'
        f'<th style="{TH};text-align:right;">Laba</th>'
        f'<th style="{TH};text-align:right;">GM%</th></tr>'
    )
    for r in actives:
        kontrak = r.get("kontrakValue") or 0
        diterima = r.get("collectedAmount") or 0
        sisa = kontrak - diterima
        biaya = r.get("totalCosts") or 0
        laba = r.get("grossProfit") or 0
        gm = r.get("grossMarginPct")
        laba_col = "#dc2626" if laba < 0 else "#16a34a"
        gm_txt = "—" if gm is None else f"{pct(gm)}%"
        gm_col = "#dc2626" if (gm is not None and gm < 0) else "#0f172a"
        p.append(
            f'<tr><td style="{TD}"><b>{r.get("code")}</b><br>'
            f'<span style="color:#94a3b8;">{BUSINESS_LINE.get(r.get("businessLine"), "")}'
            f'</span></td>'
            f'<td style="{TD};text-align:right;">{juta(kontrak)}</td>'
            f'<td style="{TD};text-align:right;color:#16a34a;">{juta(diterima)}</td>'
            f'<td style="{TD};text-align:right;">{juta(sisa)}</td>'
            f'<td style="{TD};text-align:right;">{juta(biaya)}</td>'
            f'<td style="{TD};text-align:right;color:{laba_col};font-weight:600;">{juta(laba)}</td>'
            f'<td style="{TD};text-align:right;color:{gm_col};">{gm_txt}</td></tr>'
        )
    if not actives:
        p.append(f'<tr><td colspan="7" style="{TD};color:#94a3b8;">'
                 f'{"Data finansial tidak tersedia." if not data["proj_fin"] else "Tidak ada proyek aktif."}'
                 f'</td></tr>')
    p.append("</table>")
    p.append(
        '<div style="font-size:11px;color:#94a3b8;margin-top:8px;line-height:1.5;">'
        'Nilai dalam juta Rupiah. <b>Diterima</b> = pendapatan diakui di GL; '
        '<b>Sisa</b> = Kontrak − Diterima. Proyek Poiesis mengakui pendapatan saat '
        'penyelesaian, sehingga DP yang sudah masuk dapat tampil sebagai Diterima 0.'
        '</div></div>'
    )

    # ===================================================== FINANCIAL
    p.append(f'<div style="{CARD}">')
    p.append(section_title("💰", "Keuangan"))
    # Kopra balance — placeholder pending Octopus
    p.append(
        '<div style="background:#fffbeb;border:1px dashed #f59e0b;border-radius:10px;'
        'padding:12px 14px;margin-bottom:16px;">'
        '<div style="font-size:12px;color:#92400e;">🏦 Saldo Bank Mandiri Kopra</div>'
        '<div style="font-size:15px;font-weight:600;color:#92400e;margin-top:2px;">'
        '⏳ Menunggu integrasi Octopus</div>'
        '<div style="font-size:11px;color:#b45309;margin-top:2px;">'
        'Saldo bank langsung akan tersedia setelah Octopus mulai mencatat saldo harian.</div>'
        '</div>'
    )
    # cash in/out MTD
    inc = data["cash_mtd"]["incoming"]
    out = data["cash_mtd"]["outgoing"]
    net = (inc or 0) - (out or 0)
    net_color = "#16a34a" if net >= 0 else "#dc2626"
    p.append(
        f'<div style="font-size:12px;color:#64748b;margin-bottom:8px;">'
        f'Arus kas bulan berjalan ({ID_MONTHS[now.month]} {now.year}, s.d. hari ini)</div>'
    )
    p.append('<table style="width:100%;border-collapse:collapse;margin-bottom:16px;">')
    p.append(
        f'<tr>'
        f'<td style="{TD};width:33%;">📈 Kas Masuk<br>'
        f'<b style="color:#16a34a;font-size:15px;">{rupiah(inc)}</b></td>'
        f'<td style="{TD};width:33%;">📉 Kas Keluar<br>'
        f'<b style="color:#dc2626;font-size:15px;">{rupiah(out)}</b></td>'
        f'<td style="{TD};width:33%;">⚖️ Net<br>'
        f'<b style="color:{net_color};font-size:15px;">{rupiah(net)}</b></td>'
        f'</tr>'
    )
    p.append("</table>")
    # last 5 transactions
    p.append(
        '<div style="font-size:12px;font-weight:600;color:#475569;'
        'margin-bottom:6px;">🧾 5 Transaksi Terakhir</div>'
    )
    p.append('<table style="width:100%;border-collapse:collapse;">')
    p.append(
        f'<tr><th style="{TH}">Tanggal</th><th style="{TH}">Keterangan</th>'
        f'<th style="{TH};text-align:right;">Nilai</th></tr>'
    )
    for date, desc, _src, amt in data["last_txns"]:
        desc = (desc or "")[:70]
        p.append(
            f'<tr><td style="{TD};white-space:nowrap;">{short_date(date)}</td>'
            f'<td style="{TD}">{desc}</td>'
            f'<td style="{TD};text-align:right;">{rupiah(amt)}</td></tr>'
        )
    p.append("</table></div>")

    # footer
    p.append(
        '<div style="text-align:center;font-size:11px;color:#94a3b8;'
        'margin-top:8px;line-height:1.6;">'
        'Laporan otomatis dari Orion ERP &middot; dikirim oleh oliver@ratunda.id<br>'
        'Data bersumber dari basis data Orion (orion_db). Dibuat otomatis — mohon tidak dibalas.'
        '</div>'
    )
    p.append("</div>")
    return "".join(p)


def build_text(data: dict, now: datetime) -> str:
    lines = [f"ORION ERP — Laporan Mingguan (per {id_date(now)} {now:%H:%M} WIB)", ""]
    total_leads = sum(data["lead_counts"].values())
    lines.append(f"== LEADS == (total {REPORT_YEAR}: {total_leads})")
    for status, (label, _c) in LEAD_STATUS.items():
        lines.append(f"  - {label}: {data['lead_counts'].get(status, 0)}")
    lines.append("  10 leads terbaru (Prospek/Terkualifikasi/Proposal):")
    for code, client, addr, status, bl, est, _cr in data["latest_leads"]:
        lines.append(f"    {code} | {client} | {BUSINESS_LINE.get(bl, bl)} | "
                     f"{LEAD_STATUS.get(status, (status,))[0]} | "
                     f"{rupiah(est) if est else '-'}")
        if addr:
            lines.append(f"        {addr}")
    inc = data["cash_mtd"]["incoming"]
    out = data["cash_mtd"]["outgoing"]
    lines += ["", "== KEUANGAN =="]
    lines.append("  Saldo Kopra: menunggu integrasi Octopus")
    lines.append(f"  Kas masuk MTD: {rupiah(inc)} | Kas keluar MTD: {rupiah(out)}")
    lines.append("  5 transaksi terakhir:")
    for date, desc, _src, amt in data["last_txns"]:
        lines.append(f"    {short_date(date)} | {(desc or '')[:60]} | {rupiah(amt)}")
    lines += ["", "Laporan otomatis Orion ERP — mohon tidak dibalas."]
    return "\n".join(lines)


# ----------------------------------------------------------------------------- send
def send(html: str, text: str, recipients: list[str], now: datetime) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"📋 Laporan Mingguan Orion — {now.day} {ID_MONTHS[now.month]} {now.year}"
    msg["From"] = f"{SENDER_NAME} <{SENDER}>"
    msg["To"] = ", ".join(recipients)
    msg["Date"] = formatdate(localtime=True)
    msg.attach(MIMEText(text, "plain", "utf-8"))
    msg.attach(MIMEText(html, "html", "utf-8"))
    proc = subprocess.run(
        [SENDMAIL, "-f", SENDER, "-i"] + recipients,
        input=msg.as_bytes(),
        check=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"sendmail exited {proc.returncode}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true",
                    help="write HTML to a file instead of sending")
    ap.add_argument("--to", help="override recipients (comma-separated)")
    args = ap.parse_args()

    cfg = load_config()
    db_url = cfg.get("REPORT_DB_URL")
    if not db_url:
        sys.stderr.write("ERROR: REPORT_DB_URL not set (env or .report.env)\n")
        return 2
    if args.to:
        recipients = [r.strip() for r in args.to.split(",") if r.strip()]
    else:
        recipients = [r.strip() for r in
                      cfg.get("REPORT_RECIPIENTS", "ticxko@gmail.com").split(",")
                      if r.strip()]

    now = datetime.now()
    with psycopg.connect(db_url) as conn:
        data = fetch(conn)
    data["proj_fin"] = fetch_project_financials(cfg)

    html = build_html(data, now)
    text = build_text(data, now)

    if args.dry_run:
        out = os.path.join(HERE, "weekly_report_preview.html")
        with open(out, "w") as fh:
            fh.write(html)
        print(f"[dry-run] HTML written to {out}")
        print(f"[dry-run] would send to: {', '.join(recipients)}")
        return 0

    send(html, text, recipients, now)
    print(f"Sent to {', '.join(recipients)} at {now:%Y-%m-%d %H:%M}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
