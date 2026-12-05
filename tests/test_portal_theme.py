"""Dashboard colour schemes, dark mode and their contrast guarantees."""
import pytest

from broker.core import PORTAL_SCHEMES, contrast, portal_palette
from test_app import app, client, db, login, post  # noqa: F401

ALL = list(PORTAL_SCHEMES) + ["brand"]


@pytest.mark.parametrize("key", ALL)
@pytest.mark.parametrize("mode", ["light", "dark"])
def test_every_scheme_meets_wcag_aa(key, mode):
    c = portal_palette({"portal_scheme": key, "theme": "corporate_blue"}, mode)
    assert contrast(c["text"], c["card"]) >= 7          # body text
    assert contrast(c["muted"], c["card"]) >= 4.5       # secondary text
    assert contrast(c["on_primary"], c["primary_solid"]) >= 4.5   # primary buttons
    assert contrast(c["side_active_text"], c["primary_solid"]) >= 4.5
    assert contrast(c["side_text"], c["sidebar"]) >= 4.5


def test_unknown_scheme_falls_back_to_default():
    assert portal_palette({"portal_scheme": "nope"})["sidebar"] == portal_palette({})["sidebar"]


def test_admin_picks_scheme_and_portal_uses_it(client, app):
    login(client, "admin@test.io", "Admin12345!")
    page = client.get("/staff/").data.decode()
    assert "js/mode.js" in page and "data-mode-toggle" in page
    assert 'html[data-mode="dark"] body.portal' in page
    assert f"--side-bg: {PORTAL_SCHEMES['adminlte']['light']['sidebar']}" in page

    branding = client.get("/admin/branding").data.decode()
    assert branding.count('name="portal_scheme"') == len(ALL)

    post(client, "/admin/branding", {"agency_name": "Test Agency", "theme": "corporate_blue", "portal_scheme": "tabler"})
    page = client.get("/staff/").data.decode()
    assert f"--side-bg: {PORTAL_SCHEMES['tabler']['light']['sidebar']}" in page
    assert db(app, "SELECT COUNT(*) FROM audit_log WHERE action='dashboard_scheme_changed'", one=True)[0] == 1

    # A bad value is ignored and the current scheme is kept
    post(client, "/admin/branding", {"agency_name": "Test Agency", "theme": "corporate_blue",
                                     "portal_scheme": "</style><script>"})
    page = client.get("/staff/").data.decode()
    assert f"--side-bg: {PORTAL_SCHEMES['tabler']['light']['sidebar']}" in page and "</style><script>" not in page


def test_public_site_keeps_its_own_theme(client):
    page = client.get("/").data.decode()
    assert "mode.js" not in page and "--side-bg" not in page
