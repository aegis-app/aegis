# ============================================================
# 📋 Convert advisory — 汎用種別（警報系 15 種別）の Event 化
# ============================================================
"""Generic conversion for the fifteen advisory kinds: the ten
added in the Aegis family unification stage 4 (flood / sediment /
tornado / record-rain / linear-rain / volcano / river / dam /
heat / evacuation) plus quake-advisory / weather-info /
power-outage from the hub coverage expansion, telecom-outage
and road-closure.

📌 Design: ONE generic renderer plus a per-kind spec table
(:data:`KIND_SPECS`) instead of ten bespoke converters. Each
spec supplies only what differs — the bot-canon label, the
bot-canon colour, the severity mapping, the title and the body
lines — while identity, time labelling, attribution and the
Event shape are shared. Labels and colours follow the Aegis
Bot embeds (``aegis-bot/src/embeds/<kind>.ts``), the same canon
bosai's ``lib/kind-labels.ts`` ported for the web surface.

📌 Time labelling (family common spec §2): these kinds carry a
single report time, shown as 発表時刻; river / dam carry an
observation time only, shown as 観測時刻. Neither is ever
labelled 発生時刻.

📌 Colours: this client renders text, so the canon colour is
carried on the Event as ``raw["color"]`` (hex string) for any
surface that can use it, next to the severity emoji the text
surfaces already show.

📌 Release / lifted events are converted (never silently
dropped) with INFO severity: the engine records them and the
configured severity threshold decides notification, exactly
like every other kind.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .models import Event, Severity

# ------------------------------------------------------------
# 🏷️ 種別ラベル（全 20 種別）
# ------------------------------------------------------------
KIND_LABELS = {
    "quake": "地震情報",
    "eew": "緊急地震速報",
    "tsunami": "津波情報",
    "warning": "気象警報・注意報",
    "typhoon": "台風情報",
    "flood": "指定河川洪水予報",
    "sediment": "土砂災害警戒情報",
    "tornado": "竜巻注意情報",
    "record-rain": "記録的短時間大雨情報",
    "linear-rain": "顕著な大雨に関する情報",
    "volcano": "火山情報",
    "river": "河川情報",
    "dam": "ダム情報",
    "heat": "熱中症警戒アラート",
    "evacuation": "避難情報",
    "quake-advisory": "地震関連の臨時・解説情報",
    "weather-info": "気象情報",
    "power-outage": "停電情報",
    "telecom-outage": "通信障害情報",
    "road-closure": "道路規制情報",
}

# 📌 このモジュールが扱う汎用 15 種別（ハブの EVENT_KINDS のうち
# 専用変換器が無いもの）
ADVISORY_KINDS = (
    "flood", "sediment", "tornado", "record-rain", "linear-rain",
    "volcano", "river", "dam", "heat", "evacuation",
    "quake-advisory", "weather-info", "power-outage", "telecom-outage",
    "road-closure",
)


def _s(v) -> str:
    return str(v) if v is not None else ""


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# ------------------------------------------------------------
# 🎨 色（Bot の Embed 色を hex 文字列で保持する）
# ------------------------------------------------------------
def flood_color(ev: dict) -> str:
    sev = _num(ev.get("severity")) or 0
    if ev.get("cancelled") is True or sev <= 0:
        return "#43a047"
    if sev >= 5:
        return "#8e24aa"
    if sev == 4:
        return "#d32f2f"
    if sev == 3:
        return "#ef6c00"
    return "#f9a825"


def sediment_color(ev: dict) -> str:
    return "#43a047" if ev.get("released") is True else "#d32f2f"


def volcano_color(ev: dict) -> str:
    level = _num(ev.get("level"))
    if ev.get("category") == "噴火速報":
        return "#d32f2f"
    if level is not None and level >= 4:
        return "#d32f2f"
    if level is not None and level >= 3:
        return "#ef6c00"
    if ev.get("category") == "噴火警報・予報":
        return "#ef6c00"
    return "#607d8b"


def river_color(ev: dict) -> str:
    sev = _num(ev.get("stateSeverity"))
    if sev is None:
        return "#757575"
    if sev >= 5:
        return "#8e24aa"
    if sev == 4:
        return "#d32f2f"
    if sev == 3:
        return "#e64a19"
    if sev == 2:
        return "#ef6c00"
    if sev == 1:
        return "#f9a825"
    if sev < 0:
        return "#757575"
    return "#42a5f5"


def dam_color(ev: dict) -> str:
    return "#ef6c00" if ev.get("discharging") is True else "#42a5f5"


def heat_color(ev: dict) -> str:
    if ev.get("released") is True:
        return "#43a047"
    level = _num(ev.get("level")) or 0
    if level >= 3:
        return "#8e24aa"
    if level == 2:
        return "#d32f2f"
    if level == 1:
        return "#ef6c00"
    return "#757575"


def evacuation_color(ev: dict) -> str:
    """警戒レベルの公式色: L5 #212121 / L4 #8e24aa / L3 #d32f2f、
    レベル不明は #ef6c00、解除は #78909c（Bot の正典）。"""
    if ev.get("status") == "lifted":
        return "#78909c"
    return {5: "#212121", 4: "#8e24aa", 3: "#d32f2f"}.get(_num(ev.get("maxLevel")), "#ef6c00")


def evacuation_level_label(level) -> str:
    return {3: "レベル3 高齢者等避難", 4: "レベル4 避難指示",
            5: "レベル5 緊急安全確保"}.get(level, f"レベル{level}")


def evacuation_source_label(ev: dict) -> str:
    """出典ラベルは由来で分ける（Bot の規則）: 公式ポータル由来は
    「<都道府県>防災ポータル」、非公式フォールバックは媒体名そのもの。"""
    if ev.get("official") is True:
        return f"{_s(ev.get('prefName'))}防災ポータル"
    return "Yahoo!天気・災害"


# ------------------------------------------------------------
# 🔔 重要度（エンジンの通知閾値判定に使う内部 Severity への写像）
# ------------------------------------------------------------
_LADDER = {0: Severity.INFO, 1: Severity.LOW, 2: Severity.MEDIUM,
           3: Severity.HIGH, 4: Severity.CRITICAL, 5: Severity.CRITICAL}


def _ladder(v) -> Severity:
    n = _num(v)
    if n is None or n < 0:
        return Severity.INFO
    return _LADDER.get(int(n), Severity.CRITICAL)


def _fixed(sev: Severity) -> Callable[[dict], Severity]:
    return lambda ev: sev


def _flood_severity(ev: dict) -> Severity:
    if ev.get("cancelled") is True:
        return Severity.INFO
    return _ladder(ev.get("severity"))


def _sediment_severity(ev: dict) -> Severity:
    return Severity.INFO if ev.get("released") is True else Severity.HIGH


def _volcano_severity(ev: dict) -> Severity:
    level = _num(ev.get("level"))
    if ev.get("category") == "噴火速報" or (level is not None and level >= 4):
        return Severity.CRITICAL
    if (level is not None and level >= 3) or ev.get("category") == "噴火警報・予報":
        return Severity.HIGH
    return Severity.MEDIUM


def _river_severity(ev: dict) -> Severity:
    return _ladder(ev.get("stateSeverity"))


def _dam_severity(ev: dict) -> Severity:
    return Severity.MEDIUM if ev.get("discharging") is True else Severity.INFO


def _heat_severity(ev: dict) -> Severity:
    if ev.get("released") is True:
        return Severity.INFO
    return _ladder(ev.get("level"))


def _evacuation_severity(ev: dict) -> Severity:
    if ev.get("status") == "lifted":
        return Severity.INFO
    level = _num(ev.get("maxLevel"))
    if level is not None and level >= 4:
        return Severity.CRITICAL
    if level is not None and level >= 3:
        return Severity.HIGH
    return Severity.MEDIUM


# ------------------------------------------------------------
# 📝 見出し文＋本文（Bot と同じく、本文が見出しと同一なら重ねない）
# ------------------------------------------------------------
def _text_lines(ev: dict) -> list[str]:
    lines: list[str] = []
    headline, text = _s(ev.get("headline")), _s(ev.get("text"))
    if headline:
        lines.append(headline)
    if text and text != headline:
        lines.append(text)
    return lines


def _join_names(values) -> str:
    return "、".join(_s(v) for v in (values or []) if not isinstance(v, dict) and _s(v))


# ------------------------------------------------------------
# 🌊 flood
# ------------------------------------------------------------
def _flood_title(ev: dict) -> str:
    title = _s(ev.get("title")) or f"{_s(ev.get('river'))} {_s(ev.get('category'))}".strip()
    return f"{title}（解除）" if ev.get("cancelled") is True else title


def _flood_lines(ev: dict) -> list[str]:
    lines = _text_lines(ev)
    parts: list[str] = []
    rivers = _join_names(ev.get("rivers"))
    if rivers:
        parts.append(f"対象河川: {rivers}")
    if _s(ev.get("area")):
        parts.append(f"予報区域: {_s(ev.get('area'))}")
    if _s(ev.get("category")):
        parts.append(f"種別: {_s(ev.get('category'))}")
    if _s(ev.get("office")):
        parts.append(f"発表官署: {_s(ev.get('office'))}")
    if parts:
        lines.append(" / ".join(parts))
    stations = [s for s in (ev.get("stations") or []) if isinstance(s, dict)]
    if stations:
        shown = []
        for st in stations[:8]:
            seg = [_s(st.get("name"))]
            if _s(st.get("waterLevel")):
                seg.append(f"水位 {_s(st.get('waterLevel'))}m")
            if _s(st.get("condition")):
                seg.append(_s(st.get("condition")))
            shown.append(" / ".join(x for x in seg if x))
        rest = len(stations) - len(shown)
        lines.append(f"対象観測所の現況: {'、'.join(shown)}" + (f" ほか{rest}観測所" if rest > 0 else ""))
    return lines


# ------------------------------------------------------------
# 🏔️ sediment
# ------------------------------------------------------------
def _sediment_title(ev: dict) -> str:
    place = f"{_s(ev.get('prefName'))} {_s(ev.get('cityName'))}".strip()
    return f"土砂災害警戒情報 解除 {place}" if ev.get("released") is True else f"土砂災害警戒情報 {place}"


def _sediment_lines(ev: dict) -> list[str]:
    return [x for x in [_s(ev.get("headline"))] if x]


# ------------------------------------------------------------
# 🌪️ tornado / 🌧️ record-rain / linear-rain
# ------------------------------------------------------------
def _tornado_title(ev: dict) -> str:
    return "竜巻注意情報（目撃情報あり）" if ev.get("witnessed") is True else "竜巻注意情報"


def _tornado_lines(ev: dict) -> list[str]:
    lines = _text_lines(ev)
    parts: list[str] = []
    areas = _join_names(ev.get("areas"))
    if areas:
        parts.append(f"対象地域: {areas}")
    if _s(ev.get("office")):
        parts.append(f"発表官署: {_s(ev.get('office'))}")
    if _s(ev.get("validUntil")):
        parts.append(f"有効期限: {_s(ev.get('validUntil'))}")
    if parts:
        lines.append(" / ".join(parts))
    return lines


def _rainfall_type_label(t) -> str:
    return {"observed": "観測", "analysis": "解析雨量"}.get(_s(t), "")


def _record_rain_lines(ev: dict) -> list[str]:
    lines = _text_lines(ev)
    parts: list[str] = []
    if _s(ev.get("station")):
        parts.append(f"地点: {_s(ev.get('station'))}")
    if _s(ev.get("rainfallLabel")):
        t = _rainfall_type_label(ev.get("rainfallType"))
        parts.append(f"雨量（1時間）: {_s(ev.get('rainfallLabel'))}" + (f"（{t}）" if t else ""))
    areas = _join_names(ev.get("areas"))
    if areas:
        parts.append(f"対象地域: {areas}")
    if parts:
        lines.append(" / ".join(parts))
    return lines


def _linear_rain_title(ev: dict) -> str:
    return _s(ev.get("title")) or "顕著な大雨に関する情報"


def _linear_rain_lines(ev: dict) -> list[str]:
    lines = _text_lines(ev)
    parts: list[str] = []
    areas = _join_names(ev.get("areas"))
    if areas:
        parts.append(f"対象地域: {areas}")
    if _s(ev.get("office")):
        parts.append(f"発表官署: {_s(ev.get('office'))}")
    if parts:
        lines.append(" / ".join(parts))
    return lines


# ------------------------------------------------------------
# 🌋 volcano
# ------------------------------------------------------------
def _volcano_title(ev: dict) -> str:
    return f"{_s(ev.get('volcanoName'))} {_s(ev.get('category'))}".strip()


def _volcano_lines(ev: dict) -> list[str]:
    lines = _text_lines(ev)
    parts: list[str] = []
    level = _num(ev.get("level"))
    if level is not None:
        name = _s(ev.get("levelName"))
        parts.append(f"噴火警戒レベル: レベル{int(level)}" + (f"（{name}）" if name else ""))
    areas = _join_names(ev.get("areas"))
    if areas:
        parts.append(f"対象市町村: {areas}")
    eruption = ev.get("eruption") if isinstance(ev.get("eruption"), dict) else {}
    if _s(eruption.get("time")):
        parts.append(f"噴火時刻: {_s(eruption.get('time'))}")
    if _s(eruption.get("craterName")):
        parts.append(f"火口: {_s(eruption.get('craterName'))}")
    if parts:
        lines.append(" / ".join(parts))
    return lines


# ------------------------------------------------------------
# 🏞️ river / dam（観測系。値は速報値である旨を必ず併記する）
# ------------------------------------------------------------
def _river_title(ev: dict) -> str:
    return f"{_s(ev.get('riverName'))} {_s(ev.get('stationName'))}（{_s(ev.get('levelState'))}）".strip()


def _river_lines(ev: dict) -> list[str]:
    lines: list[str] = []
    parts: list[str] = []
    if _s(ev.get("systemName")):
        parts.append(f"水系: {_s(ev.get('systemName'))}")
    value = _num(ev.get("value"))
    if ev.get("metric") == "rain":
        if value is not None:
            parts.append(f"時間雨量: {value}mm")
        rain10 = _num(ev.get("rain10m"))
        if rain10 is not None:
            parts.append(f"10分雨量: {rain10}mm")
        if value is None and rain10 is None:
            parts.append("雨量: 欠測")
    else:
        parts.append(f"現在水位: {value}m" if value is not None else "現在水位: 欠測")
    if parts:
        lines.append(" / ".join(parts))
    thresholds = ev.get("thresholds") if isinstance(ev.get("thresholds"), dict) else {}
    tparts = []
    for key, label in (("standby", "水防団待機"), ("caution", "氾濫注意"),
                       ("refuge", "避難判断"), ("danger", "氾濫危険"), ("flood", "氾濫発生")):
        tv = _num(thresholds.get(key))
        if tv is not None:
            tparts.append(f"{label} {tv}m")
    if tparts:
        lines.append(f"基準水位: {' / '.join(tparts)}")
    lines.append("値は速報値（未精査）です。")
    return lines


def _dam_title(ev: dict) -> str:
    state = "放流中" if ev.get("discharging") is True else "放流停止"
    return f"{_s(ev.get('name'))}（{_s(ev.get('riverName'))}） {state}"


def _dam_lines(ev: dict) -> list[str]:
    def num(v, unit: str) -> str:
        n = _num(v)
        return f"{n}{unit}" if n is not None else "欠測"
    parts: list[str] = []
    if _s(ev.get("systemName")):
        parts.append(f"水系: {_s(ev.get('systemName'))}")
    parts.append(f"貯水率: {num(ev.get('storageRate'), '%')}")
    parts.append(f"貯水位: {num(ev.get('storageLevel'), 'm')}")
    parts.append(f"全流入量: {num(ev.get('inflow'), 'm³/s')}")
    parts.append(f"全放流量: {num(ev.get('outflow'), 'm³/s')}")
    return [" / ".join(parts), "値は速報値（未精査）です。"]


# ------------------------------------------------------------
# 🌡️ heat
# ------------------------------------------------------------
def _heat_title(ev: dict) -> str:
    return f"{_s(ev.get('levelName'))} {_s(ev.get('areaName'))}".strip()


def _heat_lines(ev: dict) -> list[str]:
    parts: list[str] = []
    if _s(ev.get("prefName")):
        parts.append(f"都道府県: {_s(ev.get('prefName'))}")
    targets = []
    for key, label in (("target1", "当日"), ("target2", "翌日")):
        t = ev.get(key) if isinstance(ev.get(key), dict) else {}
        flag = _num(t.get("flag"))
        if flag is not None and flag >= 1:
            targets.append(f"{label}（{_s(t.get('date'))}）")
    if targets:
        parts.append(f"対象日: {' / '.join(targets)}")
    wbgt = _num(ev.get("maxWbgt"))
    if wbgt is not None:
        station = _s(ev.get("maxWbgtStation"))
        parts.append(f"日最高WBGT: {wbgt}" + (f"（{station}）" if station else ""))
    return [" / ".join(parts)] if parts else []


# ------------------------------------------------------------
# 🏃 evacuation
# ------------------------------------------------------------
EVACUATION_DISTRICT_LIMIT = 10


def evacuation_district_lines(ev: dict, limit: int = EVACUATION_DISTRICT_LIMIT) -> list[str]:
    """対象地区の表示行（地区名＋区分名）。上限を超える分は切り捨てず、
    呼び出し側で「ほかN地区」と付記する（Bot の正典）。"""
    out: list[str] = []
    for d in (ev.get("districts") or [])[:limit]:
        if not isinstance(d, dict):
            continue
        name = _s(d.get("name"))
        if not name:
            continue
        out.append(f"{name}（{_s(d.get('category'))}）" if _s(d.get("category")) else name)
    return out


def _evacuation_title(ev: dict) -> str:
    place = f"{_s(ev.get('prefName'))}{_s(ev.get('cityName'))}"
    return f"避難情報 解除 {place}" if ev.get("status") == "lifted" else f"避難情報 {place}"


def _evacuation_lines(ev: dict) -> list[str]:
    lines: list[str] = []
    # ⚠️ 非公式ソースは公式発表と取り違えないよう本文で明示する（Bot の規則）
    if ev.get("official") is not True:
        lines.append("⚠️ 非公式ソース: この情報は公式ポータル由来ではありません。"
                     "避難の判断は自治体・都道府県の公式発表を確認してください")
    parts: list[str] = []
    level = _num(ev.get("maxLevel"))
    if ev.get("status") != "lifted" and level is not None:
        parts.append(f"警戒レベル: {evacuation_level_label(int(level))}")
    households, people = _num(ev.get("totalHouseholds")), _num(ev.get("totalPeople"))
    if households is not None:
        parts.append(f"対象世帯数: {int(households):,}世帯")
    if people is not None:
        parts.append(f"対象人数: {int(people):,}人")
    if parts:
        lines.append(" / ".join(parts))
    districts = [d for d in (ev.get("districts") or []) if isinstance(d, dict)]
    if districts:
        shown = evacuation_district_lines(ev)
        rest = len(districts) - len(shown)
        lines.append(f"対象地区（{len(districts)}地区）: {'、'.join(shown)}"
                     + (f" ほか{rest}地区" if rest > 0 else ""))
    if _s(ev.get("headline")):
        lines.append(_s(ev.get("headline")))
    return lines


# ------------------------------------------------------------
# 🌏 quake-advisory / 🌦️ weather-info / 🔌 power-outage / 📶 telecom-outage / 🛣️ road-closure
# ------------------------------------------------------------
QUAKE_ADVISORY_CATEGORY_LABELS = {
    "nankai-temporary": "南海トラフ地震臨時情報",
    "nankai-commentary": "南海トラフ地震関連解説情報",
    "hokkaido-sanriku": "北海道・三陸沖後発地震注意情報",
}


def _quake_advisory_severity(ev: dict) -> Severity:
    kw = _s(ev.get("keyword"))
    if kw == "巨大地震警戒":
        return Severity.CRITICAL
    if kw == "巨大地震注意" or ev.get("category") == "hokkaido-sanriku":
        return Severity.HIGH
    if kw == "調査終了":
        return Severity.INFO
    return Severity.MEDIUM


def _quake_advisory_color(ev: dict) -> str:
    kw = _s(ev.get("keyword"))
    if kw == "巨大地震警戒":
        return "#d32f2f"
    if kw == "巨大地震注意" or ev.get("category") == "hokkaido-sanriku":
        return "#ef6c00"
    return "#5e35b1"


def _quake_advisory_title(ev: dict) -> str:
    return _s(ev.get("title")) or QUAKE_ADVISORY_CATEGORY_LABELS.get(_s(ev.get("category")), KIND_LABELS["quake-advisory"])


def _quake_advisory_lines(ev: dict) -> list[str]:
    lines = _text_lines(ev)
    parts: list[str] = []
    cat = QUAKE_ADVISORY_CATEGORY_LABELS.get(_s(ev.get("category")))
    if cat:
        parts.append(f"分類: {cat}")
    if _s(ev.get("keyword")):
        parts.append(f"キーワード: {_s(ev.get('keyword'))}")
    if _s(ev.get("office")):
        parts.append(f"発表官署: {_s(ev.get('office'))}")
    if parts:
        lines.append(" / ".join(parts))
    return lines


def _weather_info_severity(ev: dict) -> Severity:
    if _s(ev.get("category")) in ("大雨", "大雪・暴風雪", "台風"):
        return Severity.HIGH
    if _s(ev.get("category")) == "早期天候":
        return Severity.LOW
    return Severity.MEDIUM


def _weather_info_color(ev: dict) -> str:
    if _s(ev.get("category")) in ("大雨", "大雪・暴風雪", "台風"):
        return "#ef6c00"
    if _s(ev.get("category")) in ("高温", "低温"):
        return "#e64a19"
    return "#42a5f5"


def _weather_info_title(ev: dict) -> str:
    return _s(ev.get("title")) or KIND_LABELS["weather-info"]


def _weather_info_lines(ev: dict) -> list[str]:
    lines = _text_lines(ev)
    parts: list[str] = []
    if _s(ev.get("category")):
        parts.append(f"分類: {_s(ev.get('category'))}")
    areas = _join_names(ev.get("areas"))
    if areas:
        parts.append(f"対象地域: {areas}")
    if _s(ev.get("office")):
        parts.append(f"発表官署: {_s(ev.get('office'))}")
    if parts:
        lines.append(" / ".join(parts))
    return lines


POWER_OUTAGE_TRANSITION_LABELS = {
    "occurred": "新規発生", "grew": "増加", "shrank": "減少（部分復旧）",
    "changed": "内訳変更", "recovered": "全復旧",
}
POWER_OUTAGE_MUNICIPALITY_LIMIT = 10


def _power_outage_severity(ev: dict) -> Severity:
    if ev.get("status") == "recovered":
        return Severity.INFO
    total = _num(ev.get("totalHouseholds"))
    if total is not None and total >= 1000:
        return Severity.HIGH
    return Severity.MEDIUM


def _power_outage_color(ev: dict) -> str:
    return "#43a047" if ev.get("status") == "recovered" else "#ef6c00"


def _power_outage_title(ev: dict) -> str:
    place = f"{_s(ev.get('prefName'))}".strip()
    state = "停電復旧" if ev.get("status") == "recovered" else "停電情報"
    utility = _s(ev.get("utilityName"))
    return f"{state} {place}（{utility}）" if utility else f"{state} {place}"


def power_outage_municipality_lines(ev: dict, limit: int = POWER_OUTAGE_MUNICIPALITY_LIMIT) -> list[str]:
    out: list[str] = []
    for m in (ev.get("municipalities") or [])[:limit]:
        if not isinstance(m, dict):
            continue
        name = _s(m.get("name"))
        if not name:
            continue
        seg = name
        if _s(m.get("householdsLabel")):
            seg += f" {_s(m.get('householdsLabel'))}"
        districts = [d for d in (m.get("districts") or []) if isinstance(d, dict)]
        if districts:
            dparts = []
            for d in districts:
                dseg = _s(d.get("name"))
                if _s(d.get("householdsLabel")):
                    dseg += f" {_s(d.get('householdsLabel'))}"
                if dseg:
                    dparts.append(dseg)
            if dparts:
                seg += f"（地区: {'、'.join(dparts)}）"
        out.append(seg)
    return out


def _power_outage_lines(ev: dict) -> list[str]:
    lines: list[str] = []
    parts: list[str] = []
    if _s(ev.get("utilityName")):
        parts.append(f"事業者: {_s(ev.get('utilityName'))}")
    if _s(ev.get("prefName")):
        parts.append(f"都道府県: {_s(ev.get('prefName'))}")
    parts.append("状態: 復旧" if ev.get("status") == "recovered" else "状態: 停電中")
    trans = POWER_OUTAGE_TRANSITION_LABELS.get(_s(ev.get("transition")))
    if trans:
        parts.append(f"遷移: {trans}")
    if _s(ev.get("totalHouseholdsLabel")):
        parts.append(f"合計: {_s(ev.get('totalHouseholdsLabel'))}")
    else:
        total = _num(ev.get("totalHouseholds"))
        if total is not None:
            parts.append(f"合計: {int(total):,}軒")
    if parts:
        lines.append(" / ".join(parts))
    municipalities = [m for m in (ev.get("municipalities") or []) if isinstance(m, dict)]
    if municipalities:
        shown = power_outage_municipality_lines(ev)
        rest = len(municipalities) - len(shown)
        lines.append(f"停電市区町村（{len(municipalities)}件）: {'、'.join(shown)}"
                     + (f" ほか{rest}市区町村" if rest > 0 else ""))
    if _s(ev.get("sourceUrl")):
        lines.append(f"出典URL: {_s(ev.get('sourceUrl'))}")
    return lines


TELECOM_OUTAGE_STATUS_LABELS = {
    "degraded": "利用しづらい", "down": "利用不可", "recovered": "復旧",
}
TELECOM_OUTAGE_AREA_LIMIT = 10


def _telecom_outage_severity(ev: dict) -> Severity:
    # 📶 down（利用不可）> degraded（利用しづらい）。復旧は締めの
    # 更新として INFO（停電情報の recovered と同じ扱い）
    if ev.get("status") == "recovered":
        return Severity.INFO
    if ev.get("status") == "down":
        return Severity.HIGH
    return Severity.MEDIUM


def _telecom_outage_color(ev: dict) -> str:
    # 🎨 Bot に通信障害の正典色はまだ無いため、同じライフライン系の
    # 停電情報のパレットに倣う（復旧は緑、利用不可は赤、利用しづらいは橙）
    if ev.get("status") == "recovered":
        return "#43a047"
    if ev.get("status") == "down":
        return "#d32f2f"
    return "#ef6c00"


def _telecom_outage_title(ev: dict) -> str:
    carrier = _s(ev.get("carrierName"))
    state = "通信復旧" if ev.get("status") == "recovered" else "通信障害情報"
    return f"{state} {carrier}" if carrier else state


def telecom_outage_area_lines(ev: dict, limit: int = TELECOM_OUTAGE_AREA_LIMIT) -> list[str]:
    """影響エリアの表示行。ドコモは県ごとの状態が付くため状態ラベルを
    併記し、それ以外（状態なし）はエリア名だけを出す。"""
    out: list[str] = []
    for a in (ev.get("areas") or [])[:limit]:
        if not isinstance(a, dict):
            continue
        name = _s(a.get("name"))
        if not name:
            continue
        label = TELECOM_OUTAGE_STATUS_LABELS.get(_s(a.get("status")))
        out.append(f"{name}（{label}）" if label else name)
    return out


def _telecom_outage_lines(ev: dict) -> list[str]:
    lines: list[str] = []
    parts: list[str] = []
    if _s(ev.get("carrierName")):
        parts.append(f"事業者: {_s(ev.get('carrierName'))}")
    status_label = TELECOM_OUTAGE_STATUS_LABELS.get(_s(ev.get("status")))
    if status_label:
        parts.append(f"状態: {status_label}")
    if parts:
        lines.append(" / ".join(parts))
    areas = [a for a in (ev.get("areas") or []) if isinstance(a, dict)]
    if areas:
        shown = telecom_outage_area_lines(ev)
        rest = len(areas) - len(shown)
        lines.append(f"影響エリア（{len(areas)}件）: {'、'.join(shown)}"
                     + (f" ほか{rest}件" if rest > 0 else ""))
    if _s(ev.get("detail")):
        lines.append(_s(ev.get("detail")))
    tparts: list[str] = []
    if _s(ev.get("endedAt")):
        tparts.append(f"復旧時刻: {_s(ev.get('endedAt'))}")
    if _s(ev.get("reportedAt")):
        tparts.append(f"出典時点: {_s(ev.get('reportedAt'))}")
    if tparts:
        lines.append(" / ".join(tparts))
    if _s(ev.get("sourceUrl")):
        lines.append(f"出典URL: {_s(ev.get('sourceUrl'))}")
    return lines


ROAD_CLOSURE_CATEGORY_LABELS = {
    "accident": "事故", "debris": "落下物", "vehicle": "故障車",
    "emergency-work": "緊急工事", "weather-disaster": "気象・災害",
    "planned-work": "計画工事", "other": "その他",
}


def _road_closure_severity(ev: dict) -> Severity:
    # 🛣️ 解除は締めの更新として INFO（停電情報の recovered・通信障害
    # 情報の復旧と同じ扱い）。実施中は一律 MEDIUM とする
    if ev.get("status") == "lifted":
        return Severity.INFO
    return Severity.MEDIUM


def _road_closure_color(ev: dict) -> str:
    # 🎨 Bot に道路規制情報の正典色はまだ無いため、同じライフライン系の
    # 停電情報のパレットに倣う（実施中は橙、解除は緑）
    return "#43a047" if ev.get("status") == "lifted" else "#ef6c00"


def _road_closure_title(ev: dict) -> str:
    # 📰 見出しは出典側で組み立て済み（MLIT は「<路線名> <区間>
    # 通行止（<原因>）」、RSS は発表タイトル）。解除は接頭辞で明示する
    title = _s(ev.get("title"))
    if ev.get("status") == "lifted":
        return f"通行止解除 {title}" if title else "通行止解除"
    return title or KIND_LABELS["road-closure"]


def _road_closure_lines(ev: dict) -> list[str]:
    lines: list[str] = []
    parts: list[str] = []
    if _s(ev.get("prefecture")):
        parts.append(f"都道府県: {_s(ev.get('prefecture'))}")
    if _s(ev.get("roadName")):
        road = _s(ev.get("roadName"))
        if _s(ev.get("routeCode")):
            road += f"（{_s(ev.get('routeCode'))}）"
        parts.append(f"路線: {road}")
    if _s(ev.get("section")):
        parts.append(f"区間: {_s(ev.get('section'))}")
    if _s(ev.get("direction")):
        parts.append(f"方向: {_s(ev.get('direction'))}")
    parts.append("状態: 解除" if ev.get("status") == "lifted" else "状態: 通行止")
    lines.append(" / ".join(parts))
    parts = []
    cause = _s(ev.get("causeText"))
    cat = ROAD_CLOSURE_CATEGORY_LABELS.get(_s(ev.get("category")))
    if cause and cat and cat not in cause:
        parts.append(f"原因: {cause}（{cat}）")
    elif cause:
        parts.append(f"原因: {cause}")
    elif cat:
        parts.append(f"原因: {cat}")
    if _s(ev.get("administrator")):
        parts.append(f"管理者: {_s(ev.get('administrator'))}")
    if parts:
        lines.append(" / ".join(parts))
    tparts: list[str] = []
    # 📢 発表時刻は RSS 由来のみ（MLIT は null）。規制開始は _time_of が
    # 代表時刻として出すため、ここでは発表・解除予定だけを出す
    if _s(ev.get("announcedAt")) and _s(ev.get("startedAt")):
        tparts.append(f"発表時刻: {_s(ev.get('announcedAt'))}")
    if _s(ev.get("liftPlannedAt")):
        tparts.append(f"解除予定: {_s(ev.get('liftPlannedAt'))}")
    if tparts:
        lines.append(" / ".join(tparts))
    extras: list[str] = []
    length = _num(ev.get("lengthKm"))
    if length is not None:
        extras.append(f"延長: {length}km")
    if ev.get("winter") is True:
        extras.append("冬期通行規制")
    if _s(ev.get("note")):
        extras.append(f"備考: {_s(ev.get('note'))}")
    if extras:
        lines.append(" / ".join(extras))
    if _s(ev.get("sourceUrl")):
        lines.append(f"出典URL: {_s(ev.get('sourceUrl'))}")
    return lines


def _evacuation_guide(ev: dict) -> str:
    if ev.get("status") == "lifted":
        return ""
    level = _num(ev.get("maxLevel"))
    if level is not None and level >= 5:
        return "直ちに安全な場所へ。命を守る行動を取る"
    if level is not None and level >= 4:
        return "危険な場所から全員避難する"
    if level is not None and level >= 3:
        return "高齢者等は避難を開始し、その他の人も避難の準備をする"
    return "自治体の発表を確認し、避難の準備をする"


# ------------------------------------------------------------
# 📋 種別仕様表（汎用レンダラーの差分だけをここに集める）
# ------------------------------------------------------------
@dataclass(frozen=True)
class KindSpec:
    label: str                                   # 種別名（KIND_LABELS と一致）
    color: Callable[[dict], str]                 # Bot 正典の色（hex）
    severity: Callable[[dict], Severity]         # 内部 Severity への写像
    title: Callable[[dict], str]
    lines: Callable[[dict], list[str]]           # 時刻行を除く本文行
    time_kind: str                               # "report"（発表時刻）| "observed"（観測時刻）| "reported"（情報時刻）| "started"（発生時刻）
    guide: str = ""                              # 既定の行動ガイド


KIND_SPECS: dict[str, KindSpec] = {
    "flood": KindSpec(KIND_LABELS["flood"], flood_color, _flood_severity,
                      _flood_title, _flood_lines, "report",
                      "氾濫の危険がある河川には近づかない。避難情報と合わせて確認"),
    "sediment": KindSpec(KIND_LABELS["sediment"], sediment_color, _sediment_severity,
                         _sediment_title, _sediment_lines, "report",
                         "崖や沢の近くから離れ、早めの避難を検討する"),
    "tornado": KindSpec(KIND_LABELS["tornado"], lambda ev: "#e64a19", _fixed(Severity.HIGH),
                        _tornado_title, _tornado_lines, "report",
                        "頑丈な建物の中へ移動し、窓から離れる"),
    "record-rain": KindSpec(KIND_LABELS["record-rain"], lambda ev: "#5e35b1", _fixed(Severity.HIGH),
                            lambda ev: "記録的短時間大雨情報", _record_rain_lines, "report",
                            "災害発生の危険が高まっている。自治体の避難情報を確認"),
    "linear-rain": KindSpec(KIND_LABELS["linear-rain"], lambda ev: "#5e35b1", _fixed(Severity.HIGH),
                            _linear_rain_title, _linear_rain_lines, "report",
                            "災害発生の危険が高まっている。自治体の避難情報を確認"),
    "volcano": KindSpec(KIND_LABELS["volcano"], volcano_color, _volcano_severity,
                        _volcano_title, _volcano_lines, "report",
                        "火口周辺には近づかない。自治体・気象庁の続報を確認"),
    "river": KindSpec(KIND_LABELS["river"], river_color, _river_severity,
                      _river_title, _river_lines, "observed",
                      "増水した河川には近づかない"),
    "dam": KindSpec(KIND_LABELS["dam"], dam_color, _dam_severity,
                    _dam_title, _dam_lines, "observed", ""),
    "heat": KindSpec(KIND_LABELS["heat"], heat_color, _heat_severity,
                     _heat_title, _heat_lines, "report",
                     "涼しい場所で過ごし、水分・塩分をこまめに取る。外出は控えめに"),
    "evacuation": KindSpec(KIND_LABELS["evacuation"], evacuation_color, _evacuation_severity,
                           _evacuation_title, _evacuation_lines, "report", ""),
    "quake-advisory": KindSpec(KIND_LABELS["quake-advisory"], _quake_advisory_color, _quake_advisory_severity,
                               _quake_advisory_title, _quake_advisory_lines, "report",
                               "気象庁の発表を確認し、地震への備えを見直す"),
    "weather-info": KindSpec(KIND_LABELS["weather-info"], _weather_info_color, _weather_info_severity,
                             _weather_info_title, _weather_info_lines, "report",
                             "今後の気象情報と警報・注意報を確認する"),
    "power-outage": KindSpec(KIND_LABELS["power-outage"], _power_outage_color, _power_outage_severity,
                             _power_outage_title, _power_outage_lines, "reported",
                             "復旧見込みは電力会社の発表を確認する。冷蔵庫の開閉を控え、懐中電灯を用意する"),
    "telecom-outage": KindSpec(KIND_LABELS["telecom-outage"], _telecom_outage_color, _telecom_outage_severity,
                               _telecom_outage_title, _telecom_outage_lines, "started",
                               "復旧見込みは通信事業者の公式発表を確認する"),
    "road-closure": KindSpec(KIND_LABELS["road-closure"], _road_closure_color, _road_closure_severity,
                             _road_closure_title, _road_closure_lines, "report",
                             "迂回路と最新の道路情報は道路管理者と道路情報提供システムで確認する"),
}


def _time_of(ev: dict, spec: KindSpec) -> tuple[str, str]:
    """(時刻ラベル, 時刻文字列) を返す。観測系は観測時刻、それ以外は
    発表時刻。避難情報の発表時刻は announcedAt（無ければ time）。"""
    if spec.time_kind == "observed":
        return "観測時刻", _s(ev.get("observedAt")) or _s(ev.get("time"))
    if spec.time_kind == "started":
        return "発生時刻", _s(ev.get("startedAt")) or _s(ev.get("time"))
    if spec.time_kind == "reported":
        return "情報時刻", _s(ev.get("reportedAt")) or _s(ev.get("time"))
    if ev.get("kind") == "evacuation":
        return "発表時刻", _s(ev.get("announcedAt")) or _s(ev.get("time"))
    if ev.get("kind") == "road-closure":
        # 🛣️ 代表時刻（time = startedAt ?? announcedAt ?? 取得時刻）の
        # 内実に合わせて名付ける（開始があるものは「規制開始」、
        # RSS 由来は「発表時刻」。発生時刻とは呼ばない）
        if _s(ev.get("startedAt")):
            return "規制開始", _s(ev.get("startedAt"))
        return "発表時刻", _s(ev.get("announcedAt")) or _s(ev.get("time"))
    return "発表時刻", _s(ev.get("reportDatetime")) or _s(ev.get("time"))


def advisory_to_event(ev: dict, source_label: str) -> Event | None:
    """A2S の汎用種別イベント1件を内部 Event へ変換する（純粋関数）。
    対象外の種別・形が崩れたものは None（呼び出し側で空扱い）。"""
    if not isinstance(ev, dict):
        return None
    spec = KIND_SPECS.get(_s(ev.get("kind")))
    if spec is None:
        return None
    kind = _s(ev.get("kind"))
    time_label, time_value = _time_of(ev, spec)
    body_lines = list(spec.lines(ev))
    if time_value:
        body_lines.append(f"{time_label}: {time_value}")
    # 🏃 避難情報の出典は公式／非公式で分ける（それ以外は共通ラベル）
    if kind == "evacuation":
        source = f"{source_label}／{evacuation_source_label(ev)}"
    else:
        source = f"{source_label}／{spec.label}"
    guide = _evacuation_guide(ev) if kind == "evacuation" else spec.guide
    raw = dict(ev)
    raw["color"] = spec.color(ev)
    out = Event(
        kind=kind,
        title=spec.title(ev),
        body="\n".join(body_lines),
        severity=spec.severity(ev),
        source=source,
        occurred_at=time_value,
        action_guide=guide,
        raw=raw,
    )
    # 🔁 同一視はハブの key。updatedAt があれば併せて使う（ハブの
    # 重複排除契約 key + updatedAt と同じ粒度で、続報の再通知を許す）
    key = _s(ev.get("key"))
    updated = _s(ev.get("updatedAt"))
    out.event_id = f"{key}@{updated}" if key and updated else key
    out.ensure_id()
    return out


def advisory_events(events, source_label: str) -> list[Event]:
    """汎用種別イベントのリストを Event リストへ変換する（純粋関数）。
    空の河川・ダム集合（イベント無し）はそのまま空リストになる。"""
    out: list[Event] = []
    for ev in events or []:
        converted = advisory_to_event(ev, source_label)
        if converted is not None:
            out.append(converted)
    return out
