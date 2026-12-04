"""Public website pages, all editable from the admin CMS."""
from flask import Blueprint, abort, g, redirect, render_template, url_for

from ..core import get_page

bp = Blueprint("public", __name__)


def _page(slug):
    page = get_page(slug)
    if not page:
        abort(404)
    return page


@bp.route("/")
def home():
    return render_template("public/home.html", page=_page("home"), services=_page("services"))


@bp.route("/about")
def about():
    return render_template("public/about.html", page=_page("about"))


@bp.route("/services")
def services():
    return render_template("public/services.html", page=_page("services"))


@bp.route("/faq")
def faq():
    return render_template("public/faq.html", page=_page("faq"))


@bp.route("/contact")
def contact():
    return render_template("public/contact.html", page=_page("contact"))


@bp.route("/book")
def book():
    if g.user and g.user["role"] == "customer":
        return redirect(url_for("customer.book"))
    return render_template("public/book.html", page=_page("booking"))


@bp.route("/healthz")
def healthz():
    return {"status": "ok"}
