import json

import httpx
import pytest
from conftest import fixture
from mcp.server.mcpserver.exceptions import ToolError

from roobera_mcp import directory

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("props", ["null", "[]"])
async def test_invalid_page_props(site, props):
    site["/page"] = '<script id="__NEXT_DATA__">{"props":{"pageProps":' + props + "}}</script>"
    with pytest.raises(ToolError):
        await directory._page(directory.SITE + "/page")


async def test_filters(client, site):
    site["/api/v3/geolocations"] = fixture("cities.json")
    site["/api/v3/search/doctor-filters"] = fixture("filters.json")
    cities = (await client.call_tool("rb_cities", {"query": "تهران"})).structured_content
    assert cities["cities"] == [{"city": "tehran", "name": "تهران", "province": "تهران"}]
    assert dict(site.calls[0].url.params) == {"q": "تهران", "type": "3", "page": "1", "perPage": "50"}
    specialties = (await client.call_tool("rb_specialties", {})).structured_content["specialties"]
    assert [s["specialty"] for s in specialties] == ["pediatrics", "cardiology"]
    match = (await client.call_tool("rb_specialties", {"query": "قلب"})).structured_content
    assert match["specialties"] == [specialties[1]]


async def test_filtered_page_and_offset(client, site):
    site["/specialties/pediatrics/geo-tehran/"] = fixture("browse.html")
    args = {"specialty": "pediatrics", "city": "tehran", "limit": 1}
    first = (await client.call_tool("rb_browse", args)).structured_content
    assert first["total"] == 1619 and first["page"] == 1 and first["last_page"] == 41
    assert first["doctors"][0]["doctor_id"] == 3684
    assert first["doctors"][0]["in_person"] is True
    second = (await client.call_tool("rb_browse", dict(args, offset=1))).structured_content
    assert second["doctors"][0]["doctor_id"] == 16863
    assert len(site.calls) == 1


async def test_keyword_search_and_cache_key(client, site):
    site["/api/v3/doctors/search/"] = fixture("doctors.json")
    args = {"query": "  اشرفی  "}
    result = (await client.call_tool("rb_doctors", args)).structured_content
    assert result["total"] == 98 and result["doctors"][0]["doctor_id"] == 55745
    assert result["doctors"][0]["specialties"] == ["obstetrics-and-gynecology"]
    assert site.calls[0].method == "POST" and json.loads(site.calls[0].content) == {"query": "اشرفی"}
    await client.call_tool("rb_doctors", {"query": "آزادی"})
    site["/api/v3/doctors/search/"] = fixture("doctors.json").replace('"current_page": 1', '"current_page": 2')
    second = (await client.call_tool("rb_doctors", dict(args, page=2))).structured_content
    assert second["page"] == 2
    assert len(site.calls) == 3
    assert site.calls[-1].url.params["page"] == "2"


@pytest.mark.parametrize(
    "path,body,tool,args",
    [
        ("/api/v3/geolocations", "cities.json", "rb_cities", {}),
        (
            "/specialties/pediatrics/geo-tehran/",
            "browse.html",
            "rb_browse",
            {"specialty": "pediatrics", "city": "tehran"},
        ),
        ("/api/v3/doctors/search/", "doctors.json", "rb_doctors", {"query": "اشرفی"}),
        ("/api/v3/clinics/search/", "clinics.json", "rb_clinics", {"query": "آلرژی"}),
    ],
)
async def test_reject_substituted_page(client, site, path, body, tool, args):
    site[path] = fixture(body)
    result = await client.call_tool(tool, dict(args, page=2))
    assert result.is_error and "requested page" in result.content[0].text


async def test_clinic_search_and_profile(client, site):
    site["/api/v3/clinics/search/"] = fixture("clinics.json")
    site["/mc/1321/"] = fixture("clinic.html")
    search = (await client.call_tool("rb_clinics", {"query": "آلرژی"})).structured_content
    assert search["clinics"][0]["clinic_id"] == 1321
    assert json.loads(site.calls[0].content) == {"query": "آلرژی"}
    profile = (await client.call_tool("rb_clinic", {"clinic_id": 1321, "offset": 1})).structured_content
    assert profile["city"] == "تهران" and profile["doctor_count"] == 2
    assert profile["doctors"][0]["doctor_id"] == 2147


@pytest.mark.parametrize("kind", ["doctors", "clinics"])
async def test_listing_omits_unusable_profile_ids(client, site, kind):
    body = json.loads(fixture(kind + ".json"))
    rows = body["result"][kind]
    rows[:0] = [dict(rows[0], id=i) for i in (0, True, 10000000000)]
    site[f"/api/v3/{kind}/search/"] = json.dumps(body)
    result = await client.call_tool("rb_" + kind, {"query": "نمونه"})
    assert len(result.structured_content[kind]) == len(rows) - 3


async def test_clinic_omits_unusable_doctor_ids(client, site):
    site["/mc/1321/"] = fixture("clinic.html").replace('"id": 2147', '"id": -1')
    result = await client.call_tool("rb_clinic", {"clinic_id": 1321})
    assert [row["doctor_id"] for row in result.structured_content["doctors"]] == [1321]


async def test_true_is_not_clinic_one(client, site):
    site["/mc/1/"] = fixture("clinic.html").replace('"id": 1321', '"id": true', 1)
    assert (await client.call_tool("rb_clinic", {"clinic_id": 1})).is_error


async def test_profile_after_same_site_redirect(client, site):
    site["/dr/16198/"] = lambda _: httpx.Response(301, headers={"Location": "/dr/16198/example/"})
    site["/dr/16198/example/"] = fixture("doctor.html").replace('"name":', '"telephone":"private","name":')
    result = await client.call_tool("rb_doctor", {"doctor_id": 16198})
    assert "private" not in result.content[0].text
    profile = result.structured_content
    assert profile["rating"] == 4.46 and profile["rating_count"] == 1556
    assert profile["city"] == "تهران" and profile["services"] == ["مغز و اعصاب کودکان"]
    assert len(site.calls) == 2


@pytest.mark.parametrize(
    "tool,args",
    [
        ("rb_browse", {"specialty": "../private"}),
        ("rb_browse", {"specialty": "pediatrics", "city": "//host"}),
        ("rb_doctors", {"query": "  "}),
        ("rb_clinics", {"query": "clinic", "page": 0}),
        ("rb_doctor", {"doctor_id": 0}),
        ("rb_clinic", {"clinic_id": -2}),
    ],
)
async def test_bad_args(client, site, tool, args):
    assert (await client.call_tool(tool, args)).is_error
    assert not site.calls


@pytest.mark.parametrize(
    "path,body,tool,args",
    [
        ("/api/v3/doctors/search/", "broken", "rb_doctors", {"query": "name"}),
        ("/api/v3/clinics/search/", '{"ok":false}', "rb_clinics", {"query": "clinic"}),
        ("/dr/123/", fixture("doctor.html"), "rb_doctor", {"doctor_id": 123}),
        ("/mc/123/", fixture("clinic.html"), "rb_clinic", {"clinic_id": 123}),
    ],
)
async def test_bad_response(client, site, path, body, tool, args):
    site[path] = body
    assert (await client.call_tool(tool, args)).is_error
