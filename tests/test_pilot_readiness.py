"""Phase 5: quiet hours, the settings page and pilot accounts."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from conftest import box
from storm import __main__ as cli, alerts, events, web
from test_alerts import customer, run, storm  # noqa: F401  (storm is a fixture)
from test_storm import T0

client = TestClient(web.app)
NIGHT = datetime(2025, 4, 3, 4, 0, tzinfo=timezone.utc)  # 11 PM in Arkansas (CDT)
DAY = datetime(2025, 4, 3, 15, 0, tzinfo=timezone.utc)   # 10 AM


def test_quiet():
    assert alerts.quiet(22, 7, NIGHT) and not alerts.quiet(22, 7, DAY)  # wraps midnight
    assert alerts.quiet(9, 17, DAY) and not alerts.quiet(9, 17, NIGHT)
    assert not alerts.quiet(None, None, NIGHT) and not alerts.quiet(5, 5, NIGHT)


def test_quiet_hours_hold_texts_not_email(storm):
    customer(storm, ["72201"], quiet_start=22, quiet_end=7)
    events.build(storm, T0 + timedelta(hours=3))
    sent = []
    alerts.run(storm, send=lambda ch, to, subj, body: sent.append(ch), now=NIGHT)
    assert sent == ["email"]                          # text held overnight
    alerts.run(storm, send=lambda ch, to, subj, body: sent.append(ch), now=DAY)
    assert sent == ["email", "sms"]                   # and sent in the morning, once
    alerts.run(storm, send=lambda ch, to, subj, body: sent.append(ch), now=DAY)
    assert sent == ["email", "sms"]


@pytest.fixture
def counties(db):
    for i, (fips, name) in enumerate([("05119", "Pulaski"), ("05125", "Saline"), ("05045", "Faulkner"),
                                      ("05085", "Lonoke")]):
        db.execute(f"INSERT INTO county VALUES (%s, %s, {box(-92 + i, 34, -91 + i, 35)})", (fips, name))
        db.execute(f"INSERT INTO zip_area (zip, county_fips, geom) VALUES (%s, %s, {box(-92 + i, 34, -91 + i, 35)})",
                   (f"7210{i}", [fips]))
    return db


def test_add_pilot(counties):
    link = cli.add_pilot(counties, "Acme Roofing", "a@example.com", "501-555-0100", ["Pulaski", "saline county"])
    token = link.rsplit("/", 1)[1]
    assert counties.execute("SELECT plan, active, counties, zips, phone FROM customer WHERE token = %s", (token,)).fetchone() == (
        "pilot", True, ["05119", "05125"], ["72100", "72101"], "+15015550100")
    with pytest.raises(SystemExit, match="nowhere"):
        cli.add_pilot(counties, "X", "x@example.com", "", ["Nowhere"])


def test_settings_page_updates_area_and_thresholds(counties):
    token = cli.add_pilot(counties, "Acme", "a@example.com", "", ["Pulaski"]).rsplit("/", 1)[1]
    counties.execute("UPDATE customer SET plan = 'local' WHERE token = %s", (token,))
    assert "Pulaski" in client.get(f"/c/{token}/settings").text

    form = {"phone": "5015550199", "counties": ["05125", "05045"], "min_hail": "1.5", "min_wind": "70",
            "min_buildings": "25", "quiet_start": "21", "quiet_end": "6"}
    r = client.post(f"/c/{token}/settings", data=form, follow_redirects=False)
    assert r.headers["location"] == f"/c/{token}?saved=1"
    assert counties.execute("""SELECT counties, zips, phone, min_hail_in, min_wind_mph, min_buildings, quiet_start, quiet_end
                               FROM customer WHERE token = %s""", (token,)).fetchone() == (
        ["05045", "05125"], ["72101", "72102"], "+15015550199", 1.5, 70, 25, 21, 6)

    # Local plan allows 3 counties; half-set quiet hours are rejected; nothing changes on error.
    for bad in ({"counties": ["05119", "05125", "05045", "05085"]}, {"quiet_end": ""}):
        r = client.post(f"/c/{token}/settings", data={**form, **bad}, follow_redirects=False)
        assert "error=" in r.headers["location"]
    assert counties.execute("SELECT min_hail_in FROM customer").fetchone() == (1.5,)
    assert client.get("/c/nope/settings").status_code == 404
