import re

import pytest

from CTFd.models import Pages, db

from .conftest import make_challenge

pytestmark = pytest.mark.usefixtures("game", "aws")

PAGES = ("/", "/login", "/register", "/reset_password", "/scoreboard", "/users")
MEMBER_PAGES = ("/challenges", "/user", "/settings", "/notifications", "/my-vm")
ADMIN_PAGES = (
    "/admin/statistics",
    "/admin/config",
    "/admin/users",
    "/admin/challenges",
    "/admin/challenges/new",
    "/admin/vms",
)


def assets(html):
    return set(re.findall(r'(?:src|href)="(/(?:themes|plugins)/[^"]+)"', html))


def test_every_page_and_what_it_loads(admin, client, player):
    visitor = client()
    db.session.add(Pages(title="RFCTF", route="index", content="<h1>hi</h1>", draft=False))
    db.session.commit()
    make_challenge(admin, bonuses=[10])
    loaded = set()
    for browser, pages in ((visitor, PAGES), (player, PAGES[4:] + MEMBER_PAGES), (admin, ADMIN_PAGES)):
        for page in pages:
            response = browser.get(page)
            assert response.status_code == 200, page
            loaded |= assets(response.text)
    assert "/plugins/rfctf_countdown/assets/countdown.js" in loaded
    assert any(path.startswith("/themes/rfhstheme/") for path in loaded)
    for path in loaded:
        # Upstream's admin theme asks for a stylesheet it doesn't have
        if path.startswith("/themes/admin/static/css/codemirror"):
            continue
        assert visitor.get(path).status_code == 200, path


def test_the_logo_the_landing_page_uses(client):
    response = client().get("/themes/rfhstheme/static/img/rfhstitle.svg")
    assert response.status_code == 200
    assert response.data.startswith(b"<svg")


def test_the_vm_page_is_in_the_menus(admin, player):
    assert 'href="/my-vm"' in player.get("/scoreboard").text
    assert 'href="/admin/vms"' in admin.get("/admin/statistics").text


def test_challenge_editor_for_first_blood(admin):
    challenge_id = make_challenge(admin, bonuses=[30, 20])
    page = admin.get(f"/admin/challenges/{challenge_id}")
    assert page.status_code == 200
    assert 'name="first_blood_bonus[1]" value="20"' in page.text
