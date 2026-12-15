"""Public doctor and clinic directories on Roobera."""

from __future__ import annotations

import json
import re
from typing import Annotated, TypeGuard

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from .http import SITE, fetch
from .registry import tool

API = f"{SITE}/api/v3"
MAX_PROFILE_ID = 9999999999
SLUG = r"^[a-z0-9][a-z0-9-]*$"
Page = Annotated[int, Field(ge=1, le=5000, description="Roobera page number, starting at 1.")]
Offset = Annotated[int, Field(ge=0, le=5000, description="Number of entries to skip within this page or clinic.")]
Limit = Annotated[int, Field(ge=1, le=40)]
Keyword = Annotated[str, Field(min_length=1, max_length=100, description="Persian name or search phrase.")]
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _text(value):
    return " ".join(str(value or "").translate(_DIGITS).split())


async def _page(url, params=None):
    raw = await fetch(url, params)
    m = re.search(r'<script\b[^>]*\bid="__NEXT_DATA__"[^>]*>(.*?)</script>', raw, re.S)
    if not m:
        raise ToolError("The page did not include its public data. Try again later.")
    try:
        props = json.loads(m[1])["props"]["pageProps"]
    except (ValueError, TypeError, KeyError) as exc:
        raise ToolError("The page returned unexpected data.") from exc
    if not isinstance(props, dict):
        raise ToolError("The page did not return a public data object.")
    return props


async def _api(route, params=None, query=None):
    body = None
    if query is not None:
        if not query.strip():
            raise ToolError("Enter a nonempty search term.")
        body = {"query": query.strip()}
    try:
        data = json.loads(await fetch(API + route, params, body=body))
    except ValueError as exc:
        raise ToolError("Roobera did not return valid JSON.") from exc
    if not isinstance(data, dict) or data.get("ok") is not True or "result" not in data:
        raise ToolError("Roobera could not complete this search.")
    return data["result"]


def _pagination(data, page):
    p = data.get("pagination")
    if not isinstance(p, dict) or str(p.get("current_page")) != str(page):
        raise ToolError("Roobera did not return the requested page.")
    return {"total": p.get("total"), "page": page, "last_page": p.get("last_page")}


@tool("Find cities on Roobera")
async def rb_cities(
    query: Annotated[str, Field(max_length=80, description="Optional Persian place name.")] = "", page: Page = 1
) -> dict:
    """Search Roobera's city picker for slugs and province names."""
    data = await _api("/geolocations", {"q": query.strip() or None, "type": 3, "page": page, "perPage": 50})
    if not isinstance(data, dict) or not isinstance(data.get("geolocations"), list):
        raise ToolError("The city index is unavailable.")
    return {
        **_pagination(data, page),
        "cities": [
            {"city": c["slug"], "name": _text(c.get("title")), "province": _text((c.get("parent") or {}).get("title"))}
            for c in data["geolocations"]
            if re.fullmatch(SLUG, c.get("slug") or "")
        ],
    }


@tool("Look up specialty slugs")
async def rb_specialties(
    query: Annotated[str, Field(max_length=80, description="Optional Persian name or slug fragment.")] = "",
) -> dict:
    """Find a Roobera specialty by its Persian name or Latin slug."""

    def norm(s):
        return re.sub(r"[\s\u200c-]", "", _text(s).lower().replace("ي", "ی").replace("ك", "ک"))

    data = await _api("/search/doctor-filters")
    if not isinstance(data, list):
        raise ToolError("The specialty index is unavailable.")
    needle = norm(query)
    return {
        "specialties": [
            {"specialty": x["slug"], "name": _text(x.get("title"))}
            for x in data
            if x.get("type") == "specialities"
            and re.fullmatch(SLUG, x.get("slug") or "")
            and (needle in norm(x.get("title")) or needle in norm(x["slug"]))
        ]
    }


def _specialties(row):
    return [s.replace("_", "-") for s in (row.get("specialities") or []) if isinstance(s, str)][:25]


def _has_profile_id(row: object) -> TypeGuard[dict]:
    return isinstance(row, dict) and type(row.get("id")) is int and 1 <= row["id"] <= MAX_PROFILE_ID


def _doctor_card(row):
    stat = row.get("statistic") or {}
    return {
        "doctor_id": row["id"],
        "name": _text(f"{row.get('firstname') or ''} {row.get('lastname') or ''}"),
        "city": _text((row.get("city") or {}).get("title")),
        "specialties": _specialties(row),
        "rating": stat.get("rates_average") or None,
        "review_count": stat.get("total_reviews"),
        "in_person": row.get("has_in_person_schedule"),
        "phone_visit": row.get("has_tele_visit_schedule"),
        "text_visit": row.get("has_text_visit_schedule"),
        "first_reported_time": row.get("first_available_schedule_start"),
        "url": f"{SITE}/dr/{row['id']}/",
    }


def _clinic_card(row):
    return {
        "clinic_id": row["id"],
        "name": _text(row.get("title")),
        "city": _text((row.get("city") or {}).get("title")),
        "address": _text(row.get("address"))[:360],
        "specialties": _specialties(row),
        "in_person": row.get("has_in_person_schedule"),
        "url": f"{SITE}/mc/{row['id']}/",
    }


def _listing(data, kind, page, offset, limit):
    if not isinstance(data, dict) or not isinstance(data.get(kind), list):
        raise ToolError("Unexpected Roobera listing.")
    rows = data[kind]
    convert = _doctor_card if kind == "doctors" else _clinic_card
    return {
        **_pagination(data, page),
        "offset": offset,
        "on_page": len(rows),
        kind: [convert(row) for row in rows[offset : offset + limit] if _has_profile_id(row)],
    }


@tool("Browse doctors by specialty and city")
async def rb_browse(
    specialty: Annotated[str, Field(pattern=SLUG, max_length=100, description="Slug from rb_specialties.")],
    city: Annotated[
        str | None, Field(pattern=SLUG, max_length=100, description="City slug from rb_cities or omit for all Iran.")
    ] = None,
    page: Page = 1,
    offset: Offset = 0,
    limit: Limit = 10,
) -> dict:
    """List doctors by specialty and optional city, preserving directory order."""
    location = f"geo-{city}/" if city else ""
    url = f"{SITE}/specialties/{specialty}/{location}"
    data = await _page(url, {"page": page} if page > 1 else None)
    return {
        "url": url + (f"?page={page}" if page > 1 else ""),
        **_listing(data.get("plpResult"), "doctors", page, offset, limit),
    }


@tool("Search doctors by keyword")
async def rb_doctors(query: Keyword, page: Page = 1, offset: Offset = 0, limit: Limit = 10) -> dict:
    """Search doctors by keyword. A match can include city, specialty or name."""
    data = await _api("/doctors/search/", {"page": page}, query)
    return _listing(data, "doctors", page, offset, limit)


@tool("Search medical centers")
async def rb_clinics(query: Keyword, page: Page = 1, offset: Offset = 0, limit: Limit = 10) -> dict:
    """Find clinics and hospitals by keyword, with their listed addresses."""
    data = await _api("/clinics/search/", {"page": page}, query)
    return _listing(data, "clinics", page, offset, limit)


@tool("Get a clinic and associated doctors")
async def rb_clinic(
    clinic_id: Annotated[int, Field(ge=1, le=MAX_PROFILE_ID, description="ID returned by rb_clinics.")],
    offset: Offset = 0,
    limit: Limit = 10,
) -> dict:
    """Read a clinic's public address, specialties and attached doctors."""
    data = await _page(f"{SITE}/mc/{clinic_id}/")
    center = data.get("clinicProfile")
    if not _has_profile_id(center) or center["id"] != clinic_id:
        raise ToolError("The page did not return the requested medical center.")
    doctors = center.get("doctors") or []
    return {
        **_clinic_card(center),
        "doctor_count": len(doctors),
        "offset": offset,
        "doctors": [_doctor_card(r) for r in doctors[offset : offset + limit] if _has_profile_id(r)],
    }


@tool("Get a public physician profile")
async def rb_doctor(
    doctor_id: Annotated[
        int, Field(ge=1, le=MAX_PROFILE_ID, description="ID returned by rb_doctors, rb_browse or rb_clinic.")
    ],
) -> dict:
    """Read a physician's public profile, practice address and aggregate ratings."""
    url = f"{SITE}/dr/{doctor_id}/"
    raw = await fetch(url)
    for block in re.findall(r'<script\b[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', raw, re.S):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if (
                not isinstance(item, dict)
                or item.get("@type") != "Physician"
                or not str(item.get("url")).startswith(url)
            ):
                continue
            address = item.get("address") or {}
            score = item.get("aggregateRating") or {}
            return {
                "doctor_id": doctor_id,
                "url": url,
                "name": _text(item.get("name")),
                "city": _text(address.get("addressLocality")),
                "address": _text(address.get("streetAddress"))[:360],
                "rating": score.get("ratingValue") or None,
                "rating_count": score.get("ratingCount"),
                "services": [
                    _text(x["name"])
                    for x in (item.get("makesOffer") or [])[:25]
                    if isinstance(x, dict) and x.get("name")
                ],
            }
    raise ToolError("The page did not include this physician's public profile.")
