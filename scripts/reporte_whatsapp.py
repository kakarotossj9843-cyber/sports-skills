#!/usr/bin/env python3
"""Reporte diario de favoritos listo para pegar en WhatsApp.

Uso:  python scripts/reporte_whatsapp.py [YYYY-MM-DD]
Fuentes: ESPN (cuotas 1X2 / moneyline, sin margen) y Polymarket (precio = probabilidad).
Guarda el texto en reports/whatsapp/<fecha>.txt y lo imprime.
"""

from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

PERU = dt.timezone(dt.timedelta(hours=-5))
MIN_WIN_SOCCER = 0.65  # ganar
MIN_DC_SOCCER = 0.85  # gana o empata
MIN_WIN_US = 0.75
MAX_PICKS = 12

# --- Promoción (edita estos datos) ---
MARCA = "Análisis Cuantitativo Deportivo"
PRECIO_VIP = "S/25 al mes"
PAGO = "Yape / Plin"
CONTACTO = "999 999 999"  # tu número de WhatsApp
BENEFICIOS_VIP = [
    "Reporte completo diario (fútbol + NBA, NHL, NFL, NCAA)",
    "Alertas de dinero grande (smart money)",
    "Balance semanal transparente, con aciertos y fallos",
]

ESPN = "https://site.api.espn.com/apis/site/v2/sports"
SOCCER = [
    "eng.1",
    "eng.2",
    "eng.3",
    "eng.fa",
    "eng.league_cup",
    "sco.1",
    "esp.1",
    "esp.2",
    "esp.copa_del_rey",
    "ita.1",
    "ita.2",
    "ita.coppa_italia",
    "ger.1",
    "ger.2",
    "ger.dfb_pokal",
    "fra.1",
    "fra.2",
    "fra.coupe_de_france",
    "ned.1",
    "por.1",
    "bel.1",
    "tur.1",
    "gre.1",
    "aut.1",
    "sui.1",
    "den.1",
    "ksa.1",
    "uae.1",
    "qat.1",
    "egy.1",
    "aus.1",
    "jpn.1",
    "arg.1",
    "bra.1",
    "mex.1",
    "usa.1",
    "col.1",
    "per.1",
    "gua.1",
    "uefa.champions",
    "uefa.europa",
    "uefa.europa.conf",
]
US = {
    "NBA": "basketball/nba",
    "NHL": "hockey/nhl",
    "NFL": "football/nfl",
    "NCAA": "basketball/mens-college-basketball?groups=50&limit=400",
}
PM_SOCCER = [
    "idn1",
    "tha1",
    "egy1",
    "mar1",
    "saf1",
    "spl",
    "rou1",
    "isr",
    "pt2",
    "tur2",
    "es3",
    "ind",
    "kor",
    "jap",
    "chi1",
    "uzb1",
]


def _get(url: str):
    try:
        with urllib.request.urlopen(url, timeout=25) as r:
            return json.load(r)
    except Exception:
        return None


def _ml(x) -> float:
    x = int(str(x).replace("EVEN", "100"))
    return -x / (-x + 100) if x < 0 else 100 / (x + 100)


def _local(iso: str) -> dt.datetime:
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(PERU)


def espn_events(path: str, ymd: str):
    p, _, q = path.partition("?")
    data = _get(f"{ESPN}/{p}/scoreboard?{q + '&' if q else ''}dates={ymd}") or {}
    for e in data.get("events", []):
        try:
            if e["status"]["type"]["state"] != "pre":
                continue
            c = e["competitions"][0]
            t = {x["homeAway"]: x for x in c["competitors"]}
            ml = ((c.get("odds") or [{}])[0] or {}).get("moneyline") or {}
            odds = {s: ((ml.get(s) or {}).get("close") or {}).get("odds") for s in ("home", "draw", "away")}
            yield e, t["home"]["team"]["shortDisplayName"], t["away"]["team"]["shortDisplayName"], odds
        except (KeyError, IndexError, TypeError):
            continue


def soccer_espn(league: str, ymd: str):
    out = []
    for e, h, a, o in espn_events(f"soccer/{league}", ymd):
        if not all(o.values()):
            continue
        p = [_ml(o[s]) for s in ("home", "draw", "away")]
        s = sum(p)
        out.append(dict(t=_local(e["date"]), home=h, away=a, p=[x / s for x in p], src="ESPN"))
    return out


def soccer_pm(code: str, date: str):
    try:
        r = subprocess.run(
            [
                "sports-skills",
                "polymarket",
                "get_todays_events",
                f"--sport={code}",
                f"--date={date}",
                "--limit=60",
                "--compact=true",
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        events = (json.loads(r.stdout).get("data") or {}).get("events", [])
    except Exception:
        return []
    out = []
    for e in events:
        title = e.get("title", "")
        if " vs. " not in title or " - " in title:
            continue
        home, away = title.split(" vs. ", 1)
        p = {"home": None, "draw": None, "away": None}
        start = None
        for m in e.get("markets", []):
            if m.get("sports_market_type") != "moneyline":
                continue
            q = m.get("question", "")
            yes = next((o["price"] for o in m.get("outcomes", []) if o["name"] == "Yes"), None)
            start = start or m.get("game_start_time")
            if q.startswith(f"Will {home} win"):
                p["home"] = yes
            elif q.startswith(f"Will {away} win"):
                p["away"] = yes
            elif "end in a draw" in q:
                p["draw"] = yes
        if None in p.values() or not start:
            continue
        t = dt.datetime.fromisoformat(start.replace(" ", "T").replace("+00", "+00:00")).astimezone(PERU)
        if t <= dt.datetime.now(PERU):
            continue
        s = sum(p.values())
        out.append(dict(t=t, home=home, away=away, p=[p[k] / s for k in ("home", "draw", "away")], src="Polymarket"))
    return out


def us_sport(name: str, path: str, ymd: str):
    out = []
    for e, h, a, o in espn_events(path, ymd):
        if not (o["home"] and o["away"]):
            continue
        ph, pa = _ml(o["home"]), _ml(o["away"])
        ph, pa = ph / (ph + pa), pa / (ph + pa)
        fav, rival, prob, where = (h, a, ph, "vs") if ph >= pa else (a, h, pa, "en")
        if prob >= MIN_WIN_US:
            out.append(dict(t=_local(e["date"]), sport=name, fav=fav, rival=rival, where=where, prob=prob))
    return out


def build(date: dt.date) -> str:
    ymd, iso = date.strftime("%Y%m%d"), date.isoformat()
    with cf.ThreadPoolExecutor(10) as ex:
        soc = [m for r in ex.map(lambda l: soccer_espn(l, ymd), SOCCER) for m in r]
        soc += [m for r in ex.map(lambda c: soccer_pm(c, iso), PM_SOCCER) for m in r]
        us = [m for r in ex.map(lambda kv: us_sport(*kv, ymd), US.items()) for m in r]

    seen, picks = set(), []
    for m in soc:
        key = (m["t"].strftime("%H:%M"), m["home"][:5].lower())
        if key in seen:
            continue
        seen.add(key)
        ph, pd, pa = m["p"]
        if ph >= pa:
            fav, rival, win, dc, mk, where = m["home"], m["away"], ph, ph + pd, "1X", "vs"
        else:
            fav, rival, win, dc, mk, where = m["away"], m["home"], pa, pa + pd, "X2", "en"
        if win >= MIN_WIN_SOCCER or dc >= MIN_DC_SOCCER:
            picks.append(dict(t=m["t"], fav=fav, rival=rival, where=where, win=win, dc=dc, mk=mk))
    picks.sort(key=lambda x: -x["dc"])
    us.sort(key=lambda x: -x["prob"])

    L = [f"📊 *REPORTE DEPORTIVO — {date.strftime('%d/%m/%Y')}*", "_Hora de Perú · Probabilidades de mercado_", ""]
    if picks:
        L.append("⚽ *FÚTBOL*")
        for i, x in enumerate(picks[:MAX_PICKS], 1):
            L.append(f"{i}. *{x['fav']}* {x['where']} {x['rival']} — {x['t']:%H:%M}")
            L.append(f"   Gana: {x['win']:.0%} · Gana o empata ({x['mk']}): {x['dc']:.0%}")
        L.append("")
    if us:
        L.append("🏀🏈🏒 *OTROS DEPORTES*")
        for x in us[:MAX_PICKS]:
            L.append(f"• *{x['fav']}* {x['where']} {x['rival']} ({x['sport']}) — {x['t']:%H:%M} · {x['prob']:.0%}")
        L.append("")
    if not picks and not us:
        L.append("Hoy no hay favoritos claros. Mejor no apostar. ✋")
        L.append("")
    top = picks[0] if picks else None
    if top:
        L.append(f"⭐ *Pick del día:* {top['fav']} — gana o empata ({top['dc']:.0%})")
        L.append("")
    L += [
        "💡 Stake máx. 3% del bankroll por jugada. Sin combinadas largas.",
        "",
        "━━━━━━━━━━━━━━━",
        f"🔥 *ÚNETE AL GRUPO VIP — {MARCA}*",
        *[f"✅ {b}" for b in BENEFICIOS_VIP],
        f"💰 *{PRECIO_VIP}* · Pago por {PAGO}",
        f"📲 Escríbeme al *{CONTACTO}* y te agrego hoy mismo.",
        "━━━━━━━━━━━━━━━",
        "",
        "⚠️ _+18 · Contenido informativo. Ningún resultado está garantizado. Apuesta con responsabilidad._",
    ]
    return "\n".join(L)


def main() -> int:
    try:
        date = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.datetime.now(PERU).date()
    except ValueError:
        print("Error: fecha inválida, usa YYYY-MM-DD")
        return 1
    text = build(date)
    out = Path(__file__).resolve().parent.parent / "reports" / "whatsapp" / f"{date.isoformat()}.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
