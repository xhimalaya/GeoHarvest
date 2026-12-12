"""Project actions that GeoHarvest can answer directly from application state."""
import calendar
from datetime import date
import re

from backend.core.processing.workflows.ndsi import get_index_spec

_INDEX_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ndsi", re.compile(r"\b(?:ndsi|normali[sz]ed difference snow index|snow (?:index|cover) map)\b", re.I)),
    ("ndvi", re.compile(r"\b(?:ndvi|normali[sz]ed difference vegetation index|vegetation (?:health |index )?map)\b", re.I)),
    ("ndwi", re.compile(r"\b(?:ndwi|normali[sz]ed difference water index|(?:surface )?water (?:index )?map)\b", re.I)),
    ("nbr", re.compile(r"\b(?:nbr|normali[sz]ed burn ratio|burn (?:ratio|severity) map)\b", re.I)),
    ("ndbi", re.compile(r"\b(?:ndbi|normali[sz]ed difference built[\s-]?up index|(?:built[\s-]?up|urban) (?:index |footprint )?map)\b", re.I)),
    ("ndmi", re.compile(r"\b(?:ndmi|normali[sz]ed difference moisture index|(?:canopy |vegetation )?moisture (?:index )?map)\b", re.I)),
    ("evi", re.compile(r"\b(?:evi|enhanced vegetation index)\b", re.I)),
]
_ACTION = re.compile(
    r"\b(?:create|make|generate|build|calculate|compute|produce|run|map|plot|show|process|want|need|open|analyze|analyse)\b",
    re.I,
)
_EXPLANATION = re.compile(
    r"\b(?:how (?:do|can|would|should|to)|what is|explain|example|tutorial|"
    r"write (?:[\w#+.-]+\s+){0,3}(?:script|code|snippet|function)|do not|don't)\b",
    re.I,
)

_INTEL_PHENOMENON = re.compile(
    r"\b(?:snow\s*fall|how\s+much\s+snow|fresh\s+snow|blizzard|snow\s+forecast|snow\s+accumulation|"
    r"snow\s*melt|glacial\s+melt|flash\s+flood|overland\s+runoff|cloudburst|"
    r"gnn|neural\s+rag|parameter\s+effect)\b",
    re.I,
)
_INTEL_TRIGGER = re.compile(
    r"\b(?:how\s+much|will\s+happen|happen\s+on|predict|forecast|calculate|compute|estimate|simulate|"
    r"create|make|generate|build|show|map|plot|wms|effect|gnn|neural\s+rag)\b",
    re.I,
)

_ISO_DATE_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
_YEAR_MONTH_RE = re.compile(r"\b(20\d{2})-(\d{2})\b(?!-\d{2})")
_MONTH_NAMES = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
_MONTH_YEAR_RE = re.compile(
    r"\b(" + "|".join(_MONTH_NAMES.keys()) + r")\.?\s+(20\d{2})\b",
    re.I,
)


def requested_spectral_index(prompt: str) -> str | None:
    """Return the requested Sentinel-2 spectral index id (`ndsi`, `ndvi`, ...) if the user asks to compute/map it."""
    if not prompt or _EXPLANATION.search(prompt):
        return None
    stripped = prompt.strip(" .!?")
    has_action = bool(_ACTION.search(prompt))
    for index_id, pattern in _INDEX_PATTERNS:
        if pattern.search(prompt):
            if has_action or pattern.fullmatch(stripped):
                return index_id
    return None


def requests_ndsi(prompt: str) -> bool:
    return requested_spectral_index(prompt) == "ndsi"


def requests_intelligence_wms(prompt: str) -> bool:
    """Detect multi-parameter forecasting / GNN / Neural RAG / WMS parameter-effect requests."""
    if not prompt or requested_spectral_index(prompt) or _EXPLANATION.search(prompt):
        return False
    return bool(_INTEL_PHENOMENON.search(prompt) and _INTEL_TRIGGER.search(prompt))


def extract_prompt_date_range(prompt: str) -> tuple[str | None, str | None]:
    """Extract an optional (start_date, end_date) ISO date pair from a user prompt."""
    if not prompt:
        return None, None
    iso_matches: list[date] = []
    for y, m, d in _ISO_DATE_RE.findall(prompt):
        try:
            iso_matches.append(date(int(y), int(m), int(d)))
        except ValueError:
            continue
    if len(iso_matches) >= 2:
        start, end = sorted(iso_matches[:2])
        return start.isoformat(), end.isoformat()
    if len(iso_matches) == 1:
        single = iso_matches[0]
        return single.isoformat(), single.isoformat()

    ym_matches = _YEAR_MONTH_RE.findall(prompt)
    if ym_matches:
        y, m = int(ym_matches[0][0]), int(ym_matches[0][1])
        if 1 <= m <= 12:
            last_day = calendar.monthrange(y, m)[1]
            return date(y, m, 1).isoformat(), date(y, m, last_day).isoformat()

    my_matches = _MONTH_YEAR_RE.findall(prompt)
    if my_matches:
        month_num = _MONTH_NAMES[my_matches[0][0].lower()]
        year_num = int(my_matches[0][1])
        last_day = calendar.monthrange(year_num, month_num)[1]
        return date(year_num, month_num, 1).isoformat(), date(year_num, month_num, last_day).isoformat()

    return None, None


def catalog_reply(prompt: str, context: str) -> str | None:
    """Answer inventory lookups with the same bounded facts supplied to providers."""
    if not re.search(r"\b(?:show|list|display|inventory|what|details|check|summary|status)\b", prompt, re.I):
        return None
    if not re.search(r"\b(?:catalog(?:ue|e)?|downloaded (?:data|files|imagery|scenes)|local (?:data|files))\b", prompt, re.I):
        return None
    if re.search(r"\b(?:example|design|schema|code|how|why|tutorial|create)\b", prompt, re.I):
        return None
    inventory = context.split("\n", 1)[-1].split("- This is a bounded summary", 1)[0].strip()
    return f"**GeoHarvest project inventory**\n\n{inventory}"


def thematic_map_reply(
    index_type: str = "ndsi",
    start_date: str | None = None,
    end_date: str | None = None,
) -> str:
    spec = get_index_spec(index_type)
    code = spec["code"]
    name = spec["name"]
    formula = spec["formula"]
    date_note = (
        f" Pre-filled dates: **{start_date}** to **{end_date}** (editable in the toolbar)."
        if start_date and end_date
        else " Pick your start and end dates, compositing mode (`Daily`, `Monthly`, or `Clear Composite`), and `Max Cloud %`."
    )
    return (
        f"I’ve opened the **interactive {code} ({name}) map workspace** in the ATLAS spatial dock on the left.\n\n"
        f"1. **Define your AOI**: Draw a **Polygon** or **Rectangle** on the map, pick a **Saved AOI**, or **Upload** a GeoJSON or Shapefile (`.zip` or `.shp` + `.shx`, `.dbf`, `.prj`).\n"
        f"2. **Configure Time & Cloud Filter**:{date_note}\n"
        f"3. **Click Calculate {code}**: GeoHarvest fetches cloud-screened Sentinel-2 L2A scenes, automatically budgets large selections instead of failing, and computes `{formula}` Cloud-Optimized GeoTIFFs.\n\n"
        f"Once rendered, **click anywhere on the map** to inspect exact pixel `{code}` values, customize **per-date legends**, export GeoTIFFs, share a live URL, or click **Open in EE Python** to continue scripting with the same AOI."
    )


NDSI_REPLY = thematic_map_reply("ndsi")


def workbench_intent(prompt: str) -> str | None:
    if _EXPLANATION.search(prompt):
        return None
    if re.search(r"\b(?:lst|land surface temperature)\b", prompt, re.I) and re.search(r"anomal", prompt, re.I):
        return "lst_anomaly"
    if re.search(r"\b(?:elevation|surface height|dem|dsm)\b", prompt, re.I) and re.search(
        r"\b(?:summary|summarize|statistics|map|plot|mean|average|calculate|create|show)\b", prompt, re.I
    ):
        return "elevation_summary"
    return requested_spectral_index(prompt)


def workbench_followup(prompt: str) -> bool:
    return bool(re.fullmatch(r"\s*(?:run|calculate|start|retry)(?: (?:it|this|the analysis))?[.!]?\s*", prompt, re.I)
                or (extract_prompt_date_range(prompt)[0] and re.match(
                    r"^\s*(?:\d{4}|from\b|between\b|use\b|change the dates\b|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)",
                    prompt, re.I)))
