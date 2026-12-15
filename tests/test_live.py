import pytest

pytestmark = [pytest.mark.live, pytest.mark.anyio]


async def test_live_specialty_and_doctor(client):
    cities = (await client.call_tool("rb_cities", {"query": "تهران"})).structured_content
    city = next(x["city"] for x in cities["cities"] if x["city"] == "tehran")
    specialties = (await client.call_tool("rb_specialties", {"query": "اطفال"})).structured_content
    specialty = next(x["specialty"] for x in specialties["specialties"] if x["specialty"] == "pediatrics")
    cards = (await client.call_tool("rb_browse", {"specialty": specialty, "city": city})).structured_content
    assert cards["total"] >= 1 and cards["page"] == 1
    doctor_id = cards["doctors"][0]["doctor_id"]
    doctor = (await client.call_tool("rb_doctor", {"doctor_id": doctor_id})).structured_content
    assert doctor["doctor_id"] == doctor_id and doctor["name"]


async def test_live_keyword_and_clinic(client):
    doctors = (await client.call_tool("rb_doctors", {"query": "اشرفی", "page": 2})).structured_content
    assert doctors["doctors"] and doctors["page"] == 2
    clinics = (await client.call_tool("rb_clinics", {"query": "آلرژی"})).structured_content
    card = clinics["clinics"][0]
    clinic = (await client.call_tool("rb_clinic", {"clinic_id": card["clinic_id"]})).structured_content
    assert clinic["name"] == card["name"] and clinic["city"] == card["city"]
