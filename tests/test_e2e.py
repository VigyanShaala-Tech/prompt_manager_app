"""End-to-end tests: Prompt Manager -> prompts repo on GitHub (staging + production) -> AI app.

Runs against the REAL prompts repo, on throwaway branches that are deleted afterwards,
so the real `main` and `staging` prompts are never touched. A small fake app on 127.0.0.1
receives the signed "reload your prompts" calls.

    pip install pytest
    python -m pytest tests -v

Reads GITHUB_TOKEN and GITHUB_REPO from .streamlit/secrets.toml.
"""
import base64
import json
import os
import re
import sys
import threading
import tomllib
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import requests
import streamlit as st
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import prompt_client  # noqa: E402
from auth import hash_password  # noqa: E402

SECRETS = tomllib.load(open(ROOT / ".streamlit" / "secrets.toml", "rb"))
TOKEN, REPO = SECRETS["GITHUB_TOKEN"], SECRETS["GITHUB_REPO"]
RUN = uuid.uuid4().hex[:8]
PROD = f"e2e-{RUN}-production"       # stands in for main
STAGE = f"e2e-{RUN}-staging"         # stands in for staging; the app must create it by itself
HEADERS = {"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json"}
PASSWORD = "e2e-" + uuid.uuid4().hex
USERS = {"tester": {"name": "E2E Tester", "email": "e2e@prompt-manager.local", "password_hash": hash_password(PASSWORD)}}
SECRET = "e2e-" + uuid.uuid4().hex     # PROMPTS_REFRESH_SECRET shared by the Prompt Manager and the fake app

APP = "e2e_curie"                      # what "E2E Curie" becomes
COACH = f"{APP}/career_coach.md"        # what "Career Coach" becomes
INTERVIEW = f"{APP}/interview_questions.md"
GRAMMAR = f"{APP}/writing/grammar_check.md"   # "Grammar check" in group "Writing"
VALID_PATH = re.compile(r"^[a-z0-9_]+/([a-z0-9_]+/)?[a-z0-9_]+\.md$")


# ---------- Fake AI app: records every reload call it receives ----------
CALLS = []          # [{"path", "timestamp", "signature", "body"}]
REPLY = [200]       # status the fake app answers with; set to 500 to simulate a broken app


class FakeApp(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        CALLS.append({"path": self.path, "timestamp": self.headers.get("X-Prompts-Timestamp"),
                      "signature": self.headers.get("X-Prompts-Signature"), "body": body})
        self.send_response(REPLY[0])
        self.end_headers()

    def log_message(self, *args):
        pass


FAKE = HTTPServer(("127.0.0.1", 0), FakeApp)
threading.Thread(target=FAKE.serve_forever, daemon=True).start()
FAKE_URL = f"http://127.0.0.1:{FAKE.server_port}"


def one_call(expected_path):
    """Exactly one reload call arrived since the last check, at the right address, correctly signed."""
    calls = CALLS[:]
    CALLS.clear()
    assert len(calls) == 1, calls
    c = calls[0]
    assert c["path"] == expected_path, c
    assert prompt_client.verify_refresh(c["timestamp"], c["signature"], c["body"], SECRET), c
    assert not prompt_client.verify_refresh(c["timestamp"], c["signature"], c["body"], "wrong-secret")
    return json.loads(c["body"])


# ---------- GitHub helpers (independent of the app, to check what it really wrote) ----------
def gh(method, path, **kw):
    return requests.request(method, f"https://api.github.com/repos/{REPO}{path}", headers=HEADERS, timeout=20, **kw)


def repo_file(path, ref=STAGE):
    r = gh("GET", f"/contents/{path}", params={"ref": ref})
    return base64.b64decode(r.json()["content"]).decode("utf-8") if r.ok else None


def repo_commits(path, ref=STAGE):
    return gh("GET", "/commits", params={"path": path, "sha": ref}).json()


def put_file(path, text, branch=STAGE, message="external change"):
    sha = gh("GET", f"/contents/{path}", params={"ref": branch}).json().get("sha")
    body = {"message": message, "branch": branch, "content": base64.b64encode(text.encode()).decode()}
    if sha:
        body["sha"] = sha
    assert gh("PUT", f"/contents/{path}", json=body).status_code in (200, 201)
    st.cache_data.clear()   # the app caches GitHub reads for 60 s; pretend that time has passed


@pytest.fixture(scope="session", autouse=True)
def throwaway_branches():
    main_sha = gh("GET", "/git/ref/heads/main").json()["object"]["sha"]
    assert gh("POST", "/git/refs", json={"ref": f"refs/heads/{PROD}", "sha": main_sha}).status_code == 201
    os.environ.update(GITHUB_TOKEN=TOKEN, PROMPTS_REPO=REPO)
    yield
    for b in (PROD, STAGE):
        gh("DELETE", f"/git/refs/heads/{b}")


# ---------- App helpers ----------
def start(logged_in=True, microsoft=False):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    at.secrets["GITHUB_TOKEN"], at.secrets["GITHUB_REPO"] = TOKEN, REPO
    at.secrets["PRODUCTION_BRANCH"], at.secrets["STAGING_BRANCH"] = PROD, STAGE
    at.secrets["PROMPTS_REFRESH_SECRET"] = SECRET
    at.secrets["users"] = USERS
    if microsoft:  # fake Microsoft settings: enough to show the button and the Team page
        at.secrets["auth"] = {"redirect_uri": "http://localhost:8510/oauth2callback", "cookie_secret": "x" * 32,
                              "microsoft": {"client_id": "id", "client_secret": "s", "server_metadata_url":
                                            "https://login.microsoftonline.com/common/v2.0/.well-known/openid-configuration"}}
    if logged_in:
        at.session_state["user"] = "tester"
    return at.run()


def button(at, label=None, key=None):
    if key:
        return at.button(key=key)
    matches = [b for b in at.button if b.label == label]
    assert matches, f"no button {label!r}; have {[b.label for b in at.button]}"
    return matches[-1]  # main-area button wins over a same-named sidebar one


def field(at, label, kind="text_input"):
    matches = [w for w in getattr(at, kind) if w.label == label]
    assert matches, f"no {kind} {label!r}; have {[w.label for w in getattr(at, kind)]}"
    return matches[0]


def page_text(at):
    parts = ([m.value for m in at.markdown] + [e.value for e in at.error] + [s.value for s in at.success]
             + [i.value for i in at.info] + [c.value for c in at.caption])
    return "\n".join(str(p) for p in parts)


def no_exceptions(at):
    assert not at.exception, [e.value for e in at.exception]


def login(at, username, password):
    field(at, "Username").input(username)
    field(at, "Password").input(password)
    return button(at, "Sign in").click().run()


def open_prompt(path):
    at = button(start(), key=f"nav-{path.split('/')[0]}").click().run()
    return button(at, key=f"open-{path}").click().run()


# ---------- 1. Login ----------
def test_wrong_password_is_rejected():
    at = login(start(logged_in=False), "tester", "not-the-password")
    no_exceptions(at)
    assert "Wrong username or password." in page_text(at)
    assert "user" not in at.session_state


def test_five_wrong_attempts_lock_the_username():
    at = start(logged_in=False)
    for _ in range(5):
        at = login(at, "intruder", "guess")
    at = login(at, "intruder", "guess")
    assert "Too many wrong attempts" in page_text(at)


def test_correct_password_signs_in_and_shows_apps():
    at = login(start(logged_in=False), "tester", PASSWORD)
    no_exceptions(at)
    assert at.session_state["user"] == "tester"
    assert "Your AI apps" in page_text(at)


def test_staging_branch_is_created_automatically_from_production():
    stage = gh("GET", f"/git/ref/heads/{STAGE}")
    assert stage.status_code == 200
    assert stage.json()["object"]["sha"] == gh("GET", f"/git/ref/heads/{PROD}").json()["object"]["sha"]
    assert "Everything is published" in page_text(start())


# ---------- 2. Add app (goes to staging only) ----------
def test_add_app_validates_empty_form():
    at = button(start(), key="home-add").click().run()
    at = button(at, "Create app").click().run()
    assert "Please enter the app name." in page_text(at)


def test_add_app_writes_prompt_to_staging_in_proper_format():
    at = button(start(), key="home-add").click().run()
    field(at, "App name").input("E2E Curie")
    field(at, "First prompt name").input("Career Coach")
    field(at, "Prompt text", "text_area").input("You are a career coach for students.")
    at = button(at, "Create app").click().run()
    no_exceptions(at)

    assert "E2E Curie created in staging" in page_text(at)
    assert VALID_PATH.match(COACH)
    assert repo_file(COACH, STAGE) == "You are a career coach for students.\n"   # exact text, one trailing newline
    assert repo_file(COACH, PROD) is None                                       # NOT in production yet
    commit = repo_commits(COACH)[0]["commit"]
    assert commit["author"]["name"] == "E2E Tester"
    assert commit["message"] == "Add app E2E Curie with prompt Career Coach"
    assert "New, not in production" in page_text(at)


def test_add_app_blocks_duplicate_app():
    at = button(start(), key="home-add").click().run()
    field(at, "App name").input("e2e curie")
    field(at, "First prompt name").input("Other")
    field(at, "Prompt text", "text_area").input("x")
    at = button(at, "Create app").click().run()
    assert "already exists" in page_text(at)


# ---------- 3. Add prompt ----------
def test_add_prompt_to_existing_app_and_block_duplicate():
    at = button(start(), key=f"nav-{APP}").click().run()
    at = button(at, "Add prompt").click().run()

    field(at, "Prompt name").input("Career coach")                 # same name, different case
    field(at, "Prompt text", "text_area").input("dup")
    at = button(at, "Create prompt").click().run()
    assert "already has a prompt called Career coach" in page_text(at)

    field(at, "Prompt name").input("Interview Questions")
    field(at, "Prompt text", "text_area").input("You are an interviewer. Ask 3 questions.")
    at = button(at, "Create prompt").click().run()
    no_exceptions(at)
    assert repo_file(INTERVIEW) == "You are an interviewer. Ask 3 questions.\n"
    assert f'get_prompt("{INTERVIEW}")' in page_text(at)


def test_add_prompt_in_a_group():
    at = button(start(), key=f"nav-{APP}").click().run()
    at = button(at, "Add prompt").click().run()
    field(at, "Prompt name").input("Grammar check")
    field(at, "Group (optional)").input("Writing")
    field(at, "Prompt text", "text_area").input("Fix grammar only.")
    at = button(at, "Create prompt").click().run()
    no_exceptions(at)
    assert VALID_PATH.match(GRAMMAR)
    assert repo_file(GRAMMAR) == "Fix grammar only.\n"


def test_app_page_lists_its_prompts_by_group_with_status():
    at = button(start(), key=f"nav-{APP}").click().run()
    text = page_text(at)
    assert "Career coach" in text and "Interview questions" in text
    assert "#### Writing" in text and "Grammar check" in text
    assert "New, not in production" in text
    assert "3 prompts not published yet" in text


# ---------- 3b. App addresses: the Prompt Manager calls the app after changes ----------
def test_app_addresses_are_saved_on_production():
    at = button(start(), key=f"nav-{APP}").click().run()
    field(at, "Staging app address").input("ftp://nope")
    at = button(at, "Save addresses").click().run()
    assert "Addresses must start with https://" in page_text(at)

    field(at, "Staging app address").input(f"{FAKE_URL}/stg")
    field(at, "Production app address").input(f"{FAKE_URL}/prod")
    at = button(at, "Save addresses").click().run()
    no_exceptions(at)
    assert "Addresses saved." in page_text(at)
    saved = json.loads(repo_file(f"{APP}/app.json", PROD))
    assert saved["stagingUrl"] == f"{FAKE_URL}/stg" and saved["productionUrl"] == f"{FAKE_URL}/prod"


def test_resync_calls_the_app_and_reports_failures():
    CALLS.clear()
    at = button(start(), key=f"nav-{APP}").click().run()
    at = button(at, "Re-sync staging").click().run()
    assert one_call("/stg/api/prompts/refresh") == {"app": APP, "env": "staging"}
    assert "The staging app reloaded its prompts." in page_text(at)

    REPLY[0] = 500
    try:
        at = button(at, "Re-sync production").click().run()
        one_call("/prod/api/prompts/refresh")
        assert "answered 500 and didn't reload" in page_text(at)
    finally:
        REPLY[0] = 200


# ---------- 4. Publish ----------
def test_publish_new_prompt_to_production():
    CALLS.clear()
    at = open_prompt(COACH)
    at = button(at, "Publish to production").click().run()
    no_exceptions(at)

    assert "Published." in page_text(at)
    assert one_call("/prod/api/prompts/refresh")["env"] == "production"
    assert "The production app reloaded its prompts." in page_text(at)
    assert repo_file(COACH, PROD) == repo_file(COACH, STAGE)
    assert repo_commits(COACH, PROD)[0]["commit"]["author"]["name"] == "E2E Tester"
    assert "Production is up to date" in page_text(at)


def test_saved_edit_stays_in_staging_until_published():
    at = open_prompt(COACH)
    new_text = "You are a career coach for students.\nReply in English or हिन्दी.\nKeep it under 150 words."
    field(at, "Prompt text", "text_area").input(new_text)
    field(at, "What did you change, and why?").input("Add language rule")
    at = button(at.run(), "Save changes").click().run()  # typing reruns the page, which enables Save
    no_exceptions(at)

    assert "Saved to staging" in page_text(at)
    assert one_call("/stg/api/prompts/refresh")["env"] == "staging"         # staging app told to reload
    assert repo_file(COACH, STAGE) == new_text                       # exact text incl. Unicode
    assert "\r" not in repo_file(COACH, STAGE)
    assert repo_file(COACH, PROD) == "You are a career coach for students.\n"   # production unchanged
    commit = repo_commits(COACH)[0]["commit"]
    assert commit["message"] == "Add language rule" and commit["author"]["name"] == "E2E Tester"
    assert "Not published yet" in page_text(at)
    assert any("+Reply in English or हिन्दी." in c.value for c in at.code)   # publish preview shows the diff

    at = button(at, "Publish to production").click().run()
    assert repo_file(COACH, PROD) == new_text
    one_call("/prod/api/prompts/refresh")


def test_publish_all_copies_every_waiting_prompt_in_one_commit():
    CALLS.clear()
    prod_head = gh("GET", f"/git/ref/heads/{PROD}").json()["object"]["sha"]
    at = button(start(), key=f"nav-{APP}").click().run()
    at = button(at, "Publish all 2 to production").click().run()      # Interview questions + Writing / Grammar check
    no_exceptions(at)

    assert "Published 2 prompts." in page_text(at)
    assert repo_file(INTERVIEW, PROD) == repo_file(INTERVIEW, STAGE)
    assert repo_file(GRAMMAR, PROD) == "Fix grammar only.\n"
    commit = gh("GET", f"/commits/{PROD}").json()
    assert commit["parents"][0]["sha"] == prod_head                    # exactly one new commit on production
    assert commit["commit"]["message"] == "Publish 2 prompts of E2e curie to production"
    assert commit["commit"]["author"]["name"] == "E2E Tester"
    assert one_call("/prod/api/prompts/refresh")["env"] == "production"
    assert "Everything is published" in page_text(at)


def test_discard_staging_changes_goes_back_to_production():
    put_file(COACH, "Experimental text that should be thrown away\n")
    at = open_prompt(COACH)
    assert "Not published yet" in page_text(at)
    at = button(at, "Discard staging changes").click().run()
    no_exceptions(at)
    assert "Staging changes discarded" in page_text(at)
    assert repo_file(COACH, STAGE) == repo_file(COACH, PROD)


# ---------- 5. Conflicts and restore ----------
def test_save_is_blocked_if_someone_else_saved_first():
    at = open_prompt(COACH)
    field(at, "Prompt text", "text_area").input("My edit that would overwrite theirs")
    at = at.run()                                                 # typing reruns the page, which enables Save
    put_file(COACH, "Changed by someone else.\n")                 # another person saves in the meantime
    at = button(at, "Save changes").click().run()

    assert "Someone else saved this prompt" in page_text(at)
    assert repo_file(COACH) == "Changed by someone else.\n"      # their change survived
    assert "My edit that would overwrite theirs" in [c.value for c in at.code]  # and ours is kept to copy


def test_restore_older_version_goes_to_staging():
    at = open_prompt(COACH)
    commits = repo_commits(COACH)
    older_text = repo_file(COACH, ref=commits[1]["sha"])
    prod_before = repo_file(COACH, PROD)
    at.selectbox[0].select_index(1).run()
    at = button(at, "Restore this version").click().run()
    no_exceptions(at)

    assert "Restored in staging" in page_text(at)
    assert repo_file(COACH) == older_text
    assert repo_file(COACH, PROD) == prod_before                  # production untouched until published


# ---------- 6. AI app side (prompt_client) ----------
def test_ai_apps_get_exactly_their_version():
    prompt_client._cache.clear()
    assert prompt_client.get_prompt(COACH, branch=STAGE) == repo_file(COACH, STAGE)
    assert prompt_client.get_prompt(COACH, branch=PROD) == repo_file(COACH, PROD)


def test_production_app_never_sees_unpublished_prompt():
    put_file(f"{APP}/draft.md", "Draft only\n")                    # saved to staging, never published
    prompt_client._cache.clear()
    assert prompt_client.get_prompt(f"{APP}/draft.md", branch=STAGE) == "Draft only\n"
    with pytest.raises(requests.HTTPError):                         # not published -> not in production
        prompt_client.get_prompt(f"{APP}/draft.md", branch=PROD)


def test_ai_app_picks_up_change_after_cache_expires():
    prompt_client._cache.clear()
    key = (STAGE, INTERVIEW)
    before = prompt_client.get_prompt(INTERVIEW, branch=STAGE)
    put_file(INTERVIEW, "New interviewer prompt v2\n")
    assert prompt_client.get_prompt(INTERVIEW, branch=STAGE) == before   # within 5 min: still cached
    prompt_client._cache[key] = (before, 0)                             # pretend 5 minutes passed
    assert prompt_client.get_prompt(INTERVIEW, branch=STAGE) == "New interviewer prompt v2\n"


def test_ai_app_keeps_working_when_github_is_down(monkeypatch):
    prompt_client._cache.clear()
    good = prompt_client.get_prompt(INTERVIEW, branch=STAGE)
    prompt_client._cache[(STAGE, INTERVIEW)] = (good, 0)

    def down(*a, **kw):
        raise requests.ConnectionError("GitHub unreachable")

    monkeypatch.setattr(prompt_client.requests, "get", down)
    assert prompt_client.get_prompt(INTERVIEW, branch=STAGE) == good


def test_microsoft_button_shows_next_to_backup_login():
    at = start(logged_in=False, microsoft=True)
    no_exceptions(at)
    assert button(at, "Sign in with Microsoft")
    assert field(at, "Username")  # backup login still there


def test_team_page_adds_and_removes_emails_on_production():
    at = button(start(microsoft=True), key="nav-profile").click().run()
    before = json.loads(repo_file("team.json", PROD))["emails"] if gh("GET", f"/contents/team.json?ref={PROD}").ok else []
    field(at, "Email address").input("not-an-email")
    at = button(at, "Add to team").click().run()
    assert "doesn't look like an email" in page_text(at)

    field(at, "Email address").input("Asha@VigyanShaala.org ")
    at = button(at, "Add to team").click().run()
    no_exceptions(at)
    assert "Added asha@vigyanshaala.org" in page_text(at)
    assert json.loads(repo_file("team.json", PROD))["emails"] == sorted(before + ["asha@vigyanshaala.org"])

    at = button(at, key="rm-asha@vigyanshaala.org").click().run()
    assert "Removed asha@vigyanshaala.org" in page_text(at)
    assert json.loads(repo_file("team.json", PROD))["emails"] == sorted(before)


def test_two_saves_in_a_row_both_work():
    at = open_prompt(COACH)
    for i in range(2):
        field(at, "Prompt text", "text_area").input(f"Second-save check {i}")
        at = button(at.run(), "Save changes").click().run()
        assert "Saved to staging" in page_text(at), page_text(at)[-400:]
        assert repo_file(COACH) == f"Second-save check {i}"


def test_double_click_on_save_is_not_a_conflict():
    at = open_prompt(COACH)
    field(at, "Prompt text", "text_area").input("Double click text")
    at = at.run()
    put_file(COACH, "Double click text")                 # the first click already saved this exact text
    at = button(at, "Save changes").click().run()        # the second click still carries the old version id
    assert "Saved to staging" in page_text(at) and "Someone else saved" not in page_text(at)
