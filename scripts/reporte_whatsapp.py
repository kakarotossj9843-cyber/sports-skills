#!/usr/bin/env python3
"""Reporte diario de favoritos listo para pegar en WhatsApp.

Uso:  python scripts/reporte_whatsapp.py [YYYY-MM-DD]
Fuentes: ESPN (cuotas 1X2 / moneyline, sin margen) y Polymarket (precio = probabilidad).
Genera prueba.txt, basico.txt y vip.txt en reports/whatsapp/<fecha>/ y los imprime.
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
MIN_WIN_SOCCER = 0.50  # ganar
MIN_DC_SOCCER = 0.75  # gana o empata
MIN_WIN_US = 0.60

# --- Planes (edita estos datos) ---
PAGO = "Yape o Plin"
PLANES = {
    "basico": {"nombre": "Básico", "picks": 10, "precio": "S/ 5 día · S/ 25 semana · S/ 70 mes"},
    "vip": {"nombre": "VIP", "picks": 15, "precio": "S/ 10 día · S/ 45 semana · S/ 130 mes"},
}
VERDE, AMARILLO = 0.75, 0.60  # 🟢 >= 75 % · 🟡 >= 60 % · 🔴 resto
AVISO = "🔞 _Solo +18 · Contenido informativo, ningún resultado está garantizado. Apuesta con responsabilidad._"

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


def _ml(x) -> float | None:
    """Moneyline americana -> probabilidad implícita. None si no es numérica (p. ej. 'OFF')."""
    try:
        x = int(str(x).strip().upper().replace("EVEN", "100"))
    except (TypeError, ValueError):
        return None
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
            ids = (t["home"]["team"].get("id"), t["away"]["team"].get("id"))
            yield e, t["home"]["team"]["shortDisplayName"], t["away"]["team"]["shortDisplayName"], odds, ids
        except (KeyError, IndexError, TypeError):
            continue


def soccer_espn(league: str, ymd: str):
    out = []
    for e, h, a, o, ids in espn_events(f"soccer/{league}", ymd):
        if not all(o.values()):
            continue
        p = [_ml(o[s]) for s in ("home", "draw", "away")]
        if None in p:
            continue
        s = sum(p)
        out.append(dict(t=_local(e["date"]), home=h, away=a, p=[x / s for x in p], src="ESPN", lg=league, ids=ids))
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
    for e, h, a, o, _ids in espn_events(path, ymd):
        if not (o["home"] and o["away"]):
            continue
        ph, pa = _ml(o["home"]), _ml(o["away"])
        if ph is None or pa is None:
            continue
        ph, pa = ph / (ph + pa), pa / (ph + pa)
        fav, rival, prob, where = (h, a, ph, "vs") if ph >= pa else (a, h, pa, "en")
        if prob >= MIN_WIN_US:
            out.append(dict(t=_local(e["date"]), sport=name, fav=fav, rival=rival, where=where, prob=prob))
    return out


def nivel(p: float) -> str:
    p = round(p, 2)  # coherente con el % mostrado
    return "🟢" if p >= VERDE else "🟡" if p >= AMARILLO else "🔴"


def tier(x: dict) -> str:
    """Semáforo del pick: una alerta baja un nivel (🟢→🟡→🔴)."""
    n = nivel(x["prob"])
    if x.get("alerts"):
        n = {"🟢": "🟡", "🟡": "🔴"}.get(n, n)
    return n


_CTX: dict = {}


def team_context(league: str, team_id: str, kickoff: dt.datetime) -> dict | None:
    """Récord de local/visita, partidos en los 7 días previos y últimos resultados (ESPN)."""
    key = (league, team_id)
    if key not in _CTX:
        _CTX[key] = (_get(f"{ESPN}/soccer/{league}/teams/{team_id}/schedule") or {}).get("events", [])
    rows = []
    for e in _CTX[key]:
        try:
            c = e["competitions"][0]
            t = _local(e["date"])
            if t >= kickoff or c["status"]["type"]["state"] != "post":
                continue
            me = next(x for x in c["competitors"] if x["team"]["id"] == team_id)
            op = next(x for x in c["competitors"] if x["team"]["id"] != team_id)
            r = "W" if _score(me) > _score(op) else "L" if _score(me) < _score(op) else "D"
            rows.append((t, me["homeAway"], r))
        except (KeyError, IndexError, TypeError, ValueError, StopIteration):
            continue
    if not rows:
        return None
    rows.sort()
    split = {ha: [r for _, h, r in rows if h == ha] for ha in ("home", "away")}
    return dict(
        split={ha: (v.count("W"), v.count("D"), v.count("L")) for ha, v in split.items()},
        last7=sum(kickoff - dt.timedelta(days=7) <= t < kickoff for t, _, _ in rows),
        form="".join(r for _, _, r in rows[-5:]),
    )


def _score(x: dict) -> float:
    v = x.get("score")
    return float((v or {}).get("value", 0)) if isinstance(v, dict) else float(v or 0)


def alertas(m: dict, home_fav: bool) -> list[str]:
    if "lg" not in m:
        return []
    fid, rid = m["ids"] if home_fav else m["ids"][::-1]
    fav, riv = team_context(m["lg"], fid, m["t"]), team_context(m["lg"], rid, m["t"])
    out = []
    if fav:
        w, d, l = fav["split"]["home" if home_fav else "away"]
        if w + d + l >= 3 and w / (w + d + l) < 0.35:
            out.append(f"flojo de {'local' if home_fav else 'visita'} ({w}-{d}-{l})")
        if fav["last7"] >= 2:
            out.append(f"{fav['last7'] + 1}º partido en 7 días")
    if riv and riv["form"][-3:] == "WWW":
        out.append("rival en racha")
    return out


def collect(date: dt.date) -> list[dict]:
    """Lista unificada de picks ordenada por probabilidad."""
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
        home_fav = ph >= pa
        fav, rival = (m["home"], m["away"]) if home_fav else (m["away"], m["home"])
        win = ph if home_fav else pa
        dc = win + pd
        if win < MIN_WIN_SOCCER and dc < MIN_DC_SOCCER:
            continue
        mk, prob = ("Gana", win) if win >= VERDE else (f"Gana o empata ({'1X' if home_fav else 'X2'})", dc)
        picks.append(
            dict(
                t=m["t"],
                dep="⚽",
                fav=fav,
                rival=rival,
                where="vs" if home_fav else "en",
                mk=mk,
                prob=prob,
                m=m,
                hf=home_fav,
            )
        )
    for x in us:
        picks.append(
            dict(
                t=x["t"],
                dep={"NFL": "🏈", "NHL": "🏒"}.get(x["sport"], "🏀"),
                fav=x["fav"],
                rival=x["rival"],
                where=x["where"],
                mk=f"Gana ({x['sport']})",
                prob=x["prob"],
            )
        )
    soc_picks = [x for x in picks if "m" in x]
    with cf.ThreadPoolExecutor(10) as ex:
        for x, a in zip(soc_picks, ex.map(lambda x: alertas(x["m"], x["hf"]), soc_picks)):
            x["alerts"] = a
    # las alertas restan prioridad al elegir los picks del día
    picks.sort(key=lambda x: -(x["prob"] - 0.08 * len(x.get("alerts", []))))
    return picks


def _linea(x: dict) -> str:
    al = f" ⚠️ _{', '.join(x['alerts'])}_" if x.get("alerts") else ""
    return f"{tier(x)} {x['dep']} *{x['fav']}* {x['where']} {x['rival']} — {x['t']:%H:%M} · {x['mk']} · {x['prob']:.0%}{al}"


def reporte(date: dt.date, picks: list[dict], plan: str, titulo: str | None = None) -> str:
    cfg = PLANES[plan]
    sel = sorted(picks[: cfg["picks"]], key=lambda x: x["t"])
    L = [
        f"📊 *PRONÓSTICOS {titulo or cfg['nombre'].upper()} — {date:%d/%m/%Y}*",
        "_Hora de Perú · 🟢 Fuerte · 🟡 Medio · 🔴 Riesgo_",
        "",
    ]
    if not sel:
        return "\n".join(L + ["No quedan partidos con favorito claro por jugar hoy. Mejor no apostar. ✋", "", AVISO])
    L += [_linea(x) for x in sel] + [""]
    if plan == "vip":
        verdes = [x for x in picks if tier(x) == "🟢"]
        L.append("🎯 *COMBINADAS DEL DÍA* (más riesgo, stake menor)")
        for n, (a, b) in enumerate(zip(verdes[0:4:2], verdes[1:4:2]), 1):
            L.append(f"{n}. {a['fav']} + {b['fav']} → acierto estimado {a['prob'] * b['prob']:.0%}")
        if len(verdes) < 2:
            L.append("Hoy no hay suficientes 🟢 para combinadas.")
        if not picks:
            return "\n".join(L + [AVISO])
        top = picks[0]
        L += [
            "",
            "🧠 *ANÁLISIS*",
            f"• Pick más sólido: *{top['fav']}* ({top['prob']:.0%}).",
            f"• En esta lista: {sum(tier(x) == '🟢' for x in sel)} 🟢, "
            f"{sum(tier(x) == '🟡' for x in sel)} 🟡 y {sum(tier(x) == '🔴' for x in sel)} 🔴.",
            "• Apuesta máx. 3% de tu bankroll por jugada; en combinadas, la mitad.",
            "",
        ]
    return "\n".join(L + [AVISO])


def prueba(date: dt.date, picks: list[dict]) -> str:
    verdes = sorted([x for x in picks if tier(x) == "🟢"][:3], key=lambda x: x["t"])
    L = [
        f"🎁 *PRUEBA GRATIS — {date:%d/%m/%Y}*",
        f"_Tus {len(verdes)} equipos 🟢 de hoy (hora de Perú):_" if verdes else "_Hora de Perú_",
        "",
    ]
    L += [_linea(x) for x in verdes] or ["Hoy no hay 🟢 claros; mañana te envío tu prueba. ✋"]
    L += [
        "",
        "¿Te gustó? Elige tu plan:",
        f"🔹 *{PLANES['basico']['nombre']}* ({PLANES['basico']['picks']} equipos): {PLANES['basico']['precio']}",
        f"💎 *{PLANES['vip']['nombre']}* ({PLANES['vip']['picks']} equipos + 2 combinadas + análisis + soporte): "
        f"{PLANES['vip']['precio']}",
        f"💳 Pago por {PAGO}.",
        "",
        AVISO,
    ]
    return "\n".join(L)


def main() -> int:
    try:
        date = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.datetime.now(PERU).date()
    except ValueError:
        print("Error: fecha inválida, usa YYYY-MM-DD")
        return 1
    picks = collect(date)
    out = Path(__file__).resolve().parent.parent / "reports" / "whatsapp" / date.isoformat()
    out.mkdir(parents=True, exist_ok=True)
    futbol = [x for x in picks if x["dep"] == "⚽"]
    salidas = (
        ("prueba", prueba(date, picks)),
        ("basico", reporte(date, picks, "basico")),
        ("vip", reporte(date, picks, "vip")),
        ("futbol", reporte(date, futbol, "vip", titulo="FÚTBOL")),
    )
    for name, text in salidas:
        (out / f"{name}.txt").write_text(text + "\n", encoding="utf-8")
        print(f"===== {name.upper()} =====\n{text}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
