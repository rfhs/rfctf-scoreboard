"""What only shows in a real browser. Uses Chrome if it is installed, otherwise
Playwright's own Chromium. Screenshots go to $SCREENSHOTS if that is set."""
import os
import re
import shutil

import pytest
from playwright.sync_api import expect, sync_playwright

from scoreboard import IMAGE, Browser, Scoreboard

CHROME = shutil.which("google-chrome-stable") or shutil.which("google-chrome")


@pytest.fixture(scope="module")
def site(aws):
    board = Scoreboard()
    try:
        board.run(IMAGE, *aws.options)
        board.seed()
        page = Browser(board.url, "admin", "admin-password").post("/admin/vms/settings", **aws.settings)
        assert "Settings saved." in page.text
        yield board
    finally:
        board.remove()


@pytest.fixture(scope="module")
def chrome():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome" if CHROME else None)
        yield browser
        browser.close()


@pytest.fixture
def login(site, chrome, request):
    contexts = []

    def login(name, password="player-password"):
        context = chrome.new_context(base_url=site.url, viewport={"width": 1280, "height": 1000})
        contexts.append(context)
        page = context.new_page()
        page.errors = []
        page.on("pageerror", lambda error: page.errors.append(str(error)))
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto("/login")
        page.fill("input[name=name]", name)
        page.fill("input[name=password]", password)
        page.click("input[type=submit], button[type=submit]")
        page.wait_for_url(re.compile("^(?!.*/login).*$"))
        return page

    yield login
    for index, context in enumerate(contexts):
        for page in context.pages:
            if os.environ.get("SCREENSHOTS"):
                page.screenshot(path=f"{os.environ['SCREENSHOTS']}/{request.node.name}-{index}.png")
        context.close()


def open_challenge(page, name):
    page.goto("/challenges")
    page.locator("button.challenge-button", has_text=name).click()
    expect(page.locator("#challenge-window")).to_contain_text("433 MHz")


def test_solving_a_first_blood_challenge(login):
    page = login("red-1")
    open_challenge(page, "unsolved blood")
    window = page.locator("#challenge-window")
    expect(window).to_contain_text("Bonus for 1st solve: 7")

    page.fill("#challenge-input", "wrong")
    page.click("#challenge-submit")
    expect(window).to_contain_text("Incorrect")
    page.fill("#challenge-input", "flag for unsolved blood")
    page.click("#challenge-submit")
    expect(window).to_contain_text("Correct")
    # Leaving while CTFd reloads the challenges would be an error of its own
    expect(page.locator("button.challenge-solved", has_text="unsolved blood")).to_have_count(1)
    assert page.errors == []

    # CTFd's own script on this page fails once before its data arrives, so
    # page.errors says nothing here
    page.goto("/team")
    expect(page.locator("main")).to_contain_text(re.compile("First Blood|1st", re.I))


def solves_tab(page):
    """What each row shows: medal color or None, name, bonus."""
    page.click(".challenge-solves")
    expect(page.locator("#challenge-solves-names tr").first).to_be_visible()
    return page.evaluate("""() => [...document.querySelectorAll("#challenge-solves-names tr")].map(row => {
        const cell = row.querySelector("td");
        const medal = getComputedStyle(cell, "::before"), bonus = getComputedStyle(cell, "::after");
        const shown = style => !["none", "normal"].includes(style.content);
        return [shown(medal) ? medal.color : null, cell.innerText.trim(), shown(bonus) ? bonus.content : null];
    })""")


def test_medals_on_the_solves_tab(login):
    page = login("red-1")
    open_challenge(page, "blood 1")
    # A hidden team solved it first, and there is no bonus for the 2nd place
    assert solves_tab(page) == [
        ["rgb(249, 173, 14)", "red", '"1st +30"'],
        [None, "blue", None],
        ["rgb(223, 126, 8)", "gr'een", '"3rd +10"'],
    ]
    if os.environ.get("SCREENSHOTS"):
        page.wait_for_timeout(500)
        for mode in ("light", "dark"):
            page.evaluate("mode => document.documentElement.setAttribute('data-bs-theme', mode)", mode)
            page.screenshot(path=f"{os.environ['SCREENSHOTS']}/medals-{mode}.png")
    page.keyboard.press("Escape")
    expect(page.locator("#challenge-window")).to_be_hidden()

    page.locator("button.challenge-button", has_text="dynamic 1").click()
    expect(page.locator("#challenge-window")).to_contain_text("About dynamic 1")
    assert solves_tab(page) == [[None, name, None] for name in ("red", "blue", "gr'een")]
    assert page.errors == []


def test_players_vm(login):
    page = login("red-2")
    page.goto("/scoreboard")
    page.click("a[href='/my-vm']")
    page.click("#vm-start")
    expect(page.locator("#vm-status")).to_contain_text("being created")
    for _ in range(40):
        if "is ready" in page.inner_text("#vm-status"):
            break
        page.wait_for_timeout(500)
        page.reload()
    expect(page.locator("#vm-status")).to_contain_text("is ready")
    expect(page.locator("table")).to_contain_text("-p 2204")
    expect(page.locator("#vm-password")).to_have_text(re.compile("^[a-z]+(-[a-z]+){2}$"))
    if os.environ.get("SCREENSHOTS"):
        page.screenshot(path=f"{os.environ['SCREENSHOTS']}/my-vm.png")
    with page.expect_download() as download:
        page.click("#vm-key")
    assert download.value.suggested_filename == "RFCTF_Key"
    page.click("#vm-restart")
    expect(page.locator("#vm-status")).to_contain_text(re.compile("restarting|is ready"))
    page.click("#vm-destroy")
    expect(page.locator("#vm-status")).to_contain_text("don't have a VM")
    assert page.errors == []


HOSTILE = "<img src=x onerror=hacked()>{{7*191}}"


def test_hostile_names_are_only_text(login, site):
    """What players choose, on the pages where admins and others see it."""
    admin = Browser(site.url, "admin", "admin-password")
    user = admin.api("POST", "/users", {
        "name": HOSTILE, "email": "hostile@example.com", "password": "player-password", "verified": True,
        "affiliation": HOSTILE, "website": "https://example.com/\"onmouseover=hacked()",
    }).json()["data"]
    team = admin.api("POST", "/teams", {
        "name": f"T{HOSTILE}", "email": "t@example.com", "password": "password", "affiliation": HOSTILE,
    }).json()["data"]
    assert admin.api("POST", f"/teams/{team['id']}/members", {"user_id": user["id"]}).ok
    award = admin.api("POST", "/awards", {"user_id": user["id"], "team_id": team["id"], "name": "x", "value": 1, "category": "x"})
    assert award.ok, award.text
    hostile = Browser(site.url, HOSTILE, "player-password")
    challenge = hostile.api("GET", "/challenges").json()["data"][0]["id"]
    hostile.api("POST", "/challenges/attempt", {"challenge_id": challenge, "submission": HOSTILE})
    assert hostile.post("/my-vm/start").ok

    page = login("admin", "admin-password")
    seen = 0
    try:
        for path in (
            "/admin/vms", "/admin/users", f"/admin/users/{user['id']}", "/admin/teams", f"/admin/teams/{team['id']}",
            "/admin/submissions", "/admin/submissions/incorrect", "/admin/scoreboard", "/admin/statistics",
            f"/admin/challenges/{challenge}", "/scoreboard", "/users", f"/users/{user['id']}", "/teams", f"/teams/{team['id']}",
        ):
            page.goto(path)
            page.wait_for_timeout(700)  # for what scripts add
            assert page.locator("img[src='x']").count() == 0, path
            assert "1337" not in page.inner_text("body"), path
            assert page.locator("[onmouseover]").count() == 0, path
            seen += HOSTILE in page.inner_text("body")
        assert seen >= 9
    finally:
        hostile.post("/my-vm/destroy")
        admin.api("DELETE", f"/teams/{team['id']}")
        admin.api("DELETE", f"/users/{user['id']}")


def test_admins_vms(login):
    page = login("admin", "admin-password")
    page.goto("/admin/vms")
    page.fill("input[name=user]", "teamless")
    page.click("#vm-start")
    row = page.locator("#vms tr", has_text="teamless")
    expect(row).to_be_visible()
    row.get_by_role("button", name="Destroy").click()
    expect(page.locator("#vms tr", has_text="teamless")).to_have_count(0)
    assert page.errors == []


def test_admin_changes_the_vm_settings(login):
    page = login("admin", "admin-password")
    page.goto("/admin/vms")
    domain = page.get_by_label("Domain")
    expect(domain).to_have_value("contestant.test")
    domain.fill("not a domain")
    page.click("#vm-save")
    expect(page.locator(".alert-danger").first).to_contain_text("Domain should look like")
    domain.fill("changed.test")
    page.get_by_label("SSH keys to import").fill("gh:one\nlp:two")
    page.click("#vm-save")
    expect(page.locator(".alert-info")).to_contain_text("Settings saved.")
    expect(page.get_by_label("SSH keys to import")).to_have_value("gh:one\nlp:two")

    page.fill("input[name=user]", "teamless")
    page.click("#vm-start")
    row = page.locator("#vms tr", has_text="teamless")
    for _ in range(30):
        if "ready" in row.inner_text():
            break
        page.wait_for_timeout(500)
        page.reload()
    expect(row).to_contain_text(".changed.test")
    expect(row.locator(".vm-boots")).to_have_text("1")
    expect(row.locator(".vm-expiry")).to_have_text(re.compile(r"^\s*(never|20\d\d-\d\d-\d\d \d\d:\d\d)\s*$"))
    if os.environ.get("SCREENSHOTS"):
        page.screenshot(path=f"{os.environ['SCREENSHOTS']}/vm-settings.png", full_page=True)
    row.get_by_role("button", name="Destroy").click()
    expect(row).to_have_count(0)
    domain.fill("contestant.test")
    page.click("#vm-save")
    expect(domain).to_have_value("contestant.test")
    assert page.errors == []


def test_admin_edits_first_blood_bonuses(login):
    page = login("admin", "admin-password")
    page.goto("/admin/challenges")
    page.click("a:has-text('blood 2')")
    bonus = page.locator("input[name='first_blood_bonus[0]']")
    expect(bonus).to_have_value("5")
    bonus.fill("6")
    page.get_by_role("button", name="Update").click()
    expect(page.locator("body")).to_contain_text("has been updated")
    page.reload()
    expect(bonus).to_have_value("6")


@pytest.mark.parametrize("action", ("hide-challenges", "wipe-scores", "wipe-notifications"))
def test_resetting_takes_two_clicks(login, action):
    page = login("admin", "admin-password")
    page.goto("/admin")
    page.get_by_role("link", name="Between games").click()
    expect(page.locator("#backup-warning")).to_be_visible()
    posts = []
    page.on("request", lambda request: posts.append(request.url) if request.method == "POST" else None)
    panel = page.locator(f"#{action}")
    confirm = panel.get_by_role("button", name=re.compile("^Yes, "))
    expect(confirm).to_be_hidden()
    panel.locator("summary").dblclick()
    expect(confirm).to_be_hidden()
    panel.locator("summary").click()
    expect(confirm).to_be_visible()
    expect(panel).to_contain_text("Have you made one?")
    if os.environ.get("SCREENSHOTS"):
        page.screenshot(path=f"{os.environ['SCREENSHOTS']}/{action}-confirm.png", full_page=True)
    assert posts == []
    # The other two would take away what the rest of this suite looks at
    if action == "wipe-notifications":
        confirm.click()
        expect(page.locator(".alert-info")).to_contain_text("Notifications deleted: ")
        assert len(posts) == 1
    assert page.errors == []


def in_sight(locator):
    """Nothing, such as the fixed navigation bar, covers it."""
    return locator.evaluate("""element => {
        const range = document.createRange();
        range.selectNodeContents(element);
        const box = range.getBoundingClientRect();
        const top = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
        return top === element;
    }""")


@pytest.mark.parametrize("header", ("ours", "none"))
def test_countdown_is_in_sight(login, site, header):
    page = login("blue-1")
    if header == "none":
        page.route(f"{site.url}/scoreboard", lambda route: route.fulfill(
            response=(response := route.fetch()),
            body=re.sub(r'<br><br><h3[^>]*id="gameend"></h3>', "", response.text()),
        ))
    page.goto("/scoreboard")
    expect(page.locator("#gameend")).to_contain_text("Game ends in")
    assert in_sight(page.locator("#gameend"))
    assert page.errors == []


def test_countdown_and_logo(login, site):
    page = login("blue-0")
    page.goto("/scoreboard")
    line = page.locator("#gameend")
    expect(line).to_contain_text(re.compile(r"Game ends in 0d 23h \d+m \d+s"))
    first = line.inner_text()
    expect(line).not_to_have_text(first)
    assert page.goto("/themes/rfhstheme/static/img/rfhstitle.svg").ok

    # The same page once the game is over, as if it had been left open
    page.goto("/scoreboard")
    page.clock.install()
    page.reload()
    page.clock.fast_forward("25:00:00")
    expect(line).to_have_text("CTF has ENDED")
