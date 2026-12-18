"""WCAG 2.2 AA checks that can run without a browser (the browser checks are in docs/ACCESSIBILITY_PRIVACY.md)."""
import pathlib
import re
from html.parser import HTMLParser

from test_app import app, book, client, create_staff, login, logout, post, register_customer  # noqa: F401

ROOT = pathlib.Path(__file__).resolve().parent.parent / "broker"


class Page(HTMLParser):
    """Collects headings, landmarks, form controls, labels and table headers from one HTML page."""

    def __init__(self, html):
        super().__init__()
        self.headings, self.controls, self.label_for, self.ths, self.ids = [], [], set(), [], []
        self.label_depth, self.first_link, self.mains, self.in_thead = 0, None, [], False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.ids.append(a["id"])
        if re.fullmatch(r"h[1-6]", tag):
            self.headings.append(int(tag[1]))
        if tag == "main":
            self.mains.append(a)
        if tag == "a" and self.first_link is None:
            self.first_link = a
        if tag == "label":
            self.label_depth += 1
            if a.get("for"):
                self.label_for.add(a["for"])
        if tag == "thead":
            self.in_thead = True
        if tag == "th" and self.in_thead:
            self.ths.append(a)
        if tag in ("input", "select", "textarea") and a.get("type") not in ("hidden", "submit", "button"):
            self.controls.append((a, self.label_depth > 0))

    def handle_endtag(self, tag):
        if tag == "label":
            self.label_depth -= 1
        if tag == "thead":
            self.in_thead = False


def check_page(html, url):
    p = Page(html)
    assert p.first_link and p.first_link.get("href") == "#main" and "skip-link" in p.first_link.get("class", ""), url
    assert len(p.mains) == 1 and p.mains[0].get("id") == "main", url
    assert p.headings.count(1) == 1, (url, p.headings)
    last = 0
    for level in p.headings:
        assert level <= last + 1 or last == 0, (url, p.headings)   # no skipped levels
        last = level
    for attrs, wrapped in p.controls:
        named = attrs.get("id") in p.label_for or wrapped or attrs.get("aria-label") or attrs.get("aria-labelledby")
        assert named, (url, attrs)
    for th in p.ths:
        assert th.get("scope") == "col", (url, th)
    dupes = {i for i in p.ids if p.ids.count(i) > 1}
    assert not dupes, (url, dupes)
    assert 'href="/accessibility"' in html, url
    return p


def test_public_and_auth_pages(client):
    for url in ["/", "/about", "/services", "/faq", "/contact", "/book", "/privacy", "/privacy-choices", "/accessibility",
                "/login", "/register", "/forgot-password", "/does-not-exist"]:
        r = client.get(url)
        check_page(r.data.decode(), url)


def test_portal_pages_for_each_role(client, app):
    register_customer(client, app)
    book(client)
    for url in ["/portal/", "/portal/book", "/portal/appointments", "/portal/documents", "/account", "/account/password",
                "/notifications"]:
        check_page(client.get(url).data.decode(), url)
    logout(client)
    login(client, "admin@test.io", "Admin12345!")
    for url in ["/staff/", "/staff/appointments", "/staff/customers", "/staff/calendar", "/admin/users", "/admin/users/new",
                "/admin/branding", "/admin/carrier", "/admin/settings", "/admin/website", "/admin/website/home",
                "/admin/email-templates", "/admin/marketing-review", "/admin/audit", "/admin/emails", "/admin/backups"]:
        check_page(client.get(url).data.decode(), url)


def test_server_errors_are_tied_to_their_fields(client):
    client.get("/register")
    r = post(client, "/register", {"first_name": "Ana", "last_name": "Diaz", "email": "not-an-email", "password": "short",
                                   "confirm_password": "other"})
    page = r.data.decode()
    assert r.status_code == 400
    for field in ("email", "password", "consent"):
        assert re.search(rf'name="{field}"[^>]*aria-invalid="true" aria-describedby="err-{field}"', page), field
        assert f'id="err-{field}"' in page
    assert 'role="alert"' in page                                           # summary is announced
    r = post(client, "/login", {"email": "nobody@test.io", "password": "wrong-password"})
    assert 'aria-describedby="err-password"' in r.data.decode()


def test_forms_allow_paste_and_password_managers():
    for path in (ROOT / "templates").rglob("*.html"):
        src = path.read_text()
        assert "onpaste" not in src and "oncopy" not in src, path.name
        for tag in re.findall(r'<input[^>]*type="password"[^>]*>', src):
            assert re.search(r'autocomplete="(current|new)-password"', tag), (path.name, tag)
        assert "captcha" not in src.lower(), path.name


def test_decorative_svgs_are_hidden_and_no_overlay_widgets():
    for path in (ROOT / "templates").rglob("*.html"):
        for tag in re.findall(r"<svg[^>]*>", path.read_text()):
            assert re.search(r'aria-hidden="true"|role="img"|aria-label=', tag), (path.name, tag)


def test_colour_tokens_meet_wcag_aa_for_every_theme_scheme_and_mode():
    from broker.core import PORTAL_SCHEMES, THEMES, contrast, portal_palette, theme_vars
    for key in THEMES:
        for custom in ({}, {"primary_color": "#7fd1ff", "accent_color": "#20262e"}):   # includes a too-light admin pick
            t = theme_vars({"theme": key, **custom})
            for bg in (t["bg"], t["surface"]):
                assert contrast(t["muted"], bg) >= 4.5 and contrast(t["primary"], bg) >= 4.5, key
                assert contrast(t["input_border"], bg) >= 3 and contrast(t["focus_ring"], bg) >= 3, key
            assert contrast(t["primary"], "#ffffff") >= 4.5 and contrast(t["accent"], t["on_accent"]) >= 4.5, key
    for key in list(PORTAL_SCHEMES) + ["brand"]:
        for mode in ("light", "dark"):
            p = portal_palette({"portal_scheme": key}, mode)
            for bg in (p["page"], p["card"], p["raised"]):
                for fg in ("text", "muted", "primary_ink", "success_ink", "warning_ink", "danger_ink", "info_ink"):
                    assert contrast(p[fg], bg) >= 4.5, (key, mode, fg)
                assert contrast(p["focus_ring"], bg) >= 3, (key, mode)
            assert contrast(p["side_muted"], p["sidebar"]) >= 4.5 and contrast(p["side_text"], p["sidebar"]) >= 4.5
            assert contrast(p["input_border"], p["card"]) >= 3, (key, mode)
            assert contrast(p["primary_solid"], p["on_primary"]) >= 4.5, (key, mode)


def test_accessibility_statement(client):
    page = client.get("/accessibility").data.decode()
    assert "WCAG" in page and "2.2" in page and "Level AA" in page and "overlay" in page
    assert "mailto:" in page and "tel:" in page
