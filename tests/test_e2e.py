"""End-to-end tests: Prompt Manager -> prompts repo on GitHub -> AI app.

Runs against the REAL prompts repo, on a throwaway branch that is deleted afterwards,
so the live prompts on `main` are never touched.

    pip install pytest
    $env:E2E_LLM_KEY = "sk-..."          # optional: OpenAI or OpenRouter key for the AI tests
    python -m pytest tests -v

Reads GITHUB_TOKEN and GITHUB_REPO from .streamlit/secrets.toml.
"""
import base64
import os
import re
import sys
import tomllib
import uuid
from pathlib import Path

import pytest
import requests
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import prompt_client  # noqa: E402
from auth import hash_password  # noqa: E402

SECRETS = tomllib.load(open(ROOT / ".streamlit" / "secrets.toml", "rb"))
TOKEN, REPO = SECRETS["GITHUB_TOKEN"], SECRETS["GITHUB_REPO"]
BRANCH = f"e2e-{uuid.uuid4().hex[:8]}"
HEADERS = {"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json"}
PASSWORD = "e2e-" + uuid.uuid4().hex
USERS = {"tester": {"name": "E2E Tester", "email": "e2e@prompt-manager.local", "password_hash": hash_password(PASSWORD)}}
LLM_KEY = os.environ.get("E2E_LLM_KEY", "")

APP = "e2e_curie"                      # what "E2E Curie" becomes
COACH = f"{APP}/career_coach.txt"       # what "Career Coach" becomes
INTERVIEW = f"{APP}/interview_questions.txt"
VALID_PATH = re.compile(r"^[a-z0-9_]+/[a-z0-9_]+\.txt$")


# ---------- GitHub helpers (independent of the app, to check what it really wrote) ----------
def gh(method, path, **kw):
    return requests.request(method, f"https://api.github.com/repos/{REPO}{path}", headers=HEADERS, timeout=20, **kw)


def repo_file(path, ref=BRANCH):
    r = gh("GET", f"/contents/{path}", params={"ref": ref})
    return base64.b64decode(r.json()["content"]).decode("utf-8") if r.ok else None


def repo_commits(path):
    return gh("GET", "/commits", params={"path": path, "sha": BRANCH}).json()


def put_file(path, text, message="external change"):
    sha = gh("GET", f"/contents/{path}", params={"ref": BRANCH}).json().get("sha")
    body = {"message": message, "branch": BRANCH, "content": base64.b64encode(text.encode()).decode()}
    if sha:
        body["sha"] = sha
    assert gh("PUT", f"/contents/{path}", json=body).status_code in (200, 201)


@pytest.fixture(scope="session", autouse=True)
def throwaway_branch():
    main_sha = gh("GET", "/git/ref/heads/main").json()["object"]["sha"]
    assert gh("POST", "/git/refs", json={"ref": f"refs/heads/{BRANCH}", "sha": main_sha}).status_code == 201
    os.environ.update(GITHUB_TOKEN=TOKEN, PROMPTS_REPO=REPO, PROMPTS_BRANCH=BRANCH)
    yield
    gh("DELETE", f"/git/refs/heads/{BRANCH}")


# ---------- App helpers ----------
def start(logged_in=True):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    at.secrets["GITHUB_TOKEN"], at.secrets["GITHUB_REPO"], at.secrets["GITHUB_BRANCH"] = TOKEN, REPO, BRANCH
    at.secrets["users"] = USERS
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
    parts = [m.value for m in at.markdown] + [e.value for e in at.error] + [s.value for s in at.success]
    return "\n".join(str(p) for p in parts)


def no_exceptions(at):
    assert not at.exception, [e.value for e in at.exception]


def login(at, username, password):
    field(at, "Username").input(username)
    field(at, "Password").input(password)
    return button(at, "Sign in").click().run()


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
    assert "Slotwise" in page_text(at)


# ---------- 2. Add app ----------
def test_add_app_validates_empty_form():
    at = button(start(), key="home-add").click().run()
    at = button(at, "Create app").click().run()
    assert "Please enter the app name." in page_text(at)


def test_add_app_writes_prompt_file_in_proper_format():
    at = button(start(), key="home-add").click().run()
    field(at, "App name").input("E2E Curie")
    field(at, "First prompt name").input("Career Coach")
    field(at, "Prompt text", "text_area").input("You are a career coach for students.")
    at = button(at, "Create app").click().run()
    no_exceptions(at)

    assert "E2E Curie created" in page_text(at)
    assert VALID_PATH.match(COACH)
    assert repo_file(COACH) == "You are a career coach for students.\n"   # exact text, one trailing newline
    commit = repo_commits(COACH)[0]["commit"]
    assert commit["author"]["name"] == "E2E Tester"                        # saved under the signed-in person
    assert commit["message"] == "Add app E2E Curie with prompt Career Coach"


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


def test_app_page_lists_its_prompts():
    at = button(start(), key=f"nav-{APP}").click().run()
    text = page_text(at)
    assert "Career coach" in text and "Interview questions" in text


# ---------- 4. Edit, conflict, restore ----------
def open_prompt(path):
    at = button(start(), key=f"nav-{path.split('/')[0]}").click().run()
    return button(at, key=f"open-{path}").click().run()


def test_edit_and_save_keeps_exact_text_including_unicode():
    at = open_prompt(COACH)
    new_text = "You are a career coach for students.\nReply in English or हिन्दी.\nKeep it under 150 words."
    field(at, "Prompt text", "text_area").input(new_text)
    field(at, "What did you change, and why?").input("Add language rule")
    at = button(at, "Save changes").click().run()
    no_exceptions(at)

    assert "Saved." in page_text(at)
    assert repo_file(COACH) == new_text
    assert "\r" not in repo_file(COACH)
    commit = repo_commits(COACH)[0]["commit"]
    assert commit["message"] == "Add language rule" and commit["author"]["name"] == "E2E Tester"


def test_save_is_blocked_if_someone_else_saved_first():
    at = open_prompt(COACH)
    put_file(COACH, "Changed by someone else.\n")                 # another person saves in the meantime
    field(at, "Prompt text", "text_area").input("My edit that would overwrite theirs")
    at = button(at, "Save changes").click().run()

    assert "Someone else saved this prompt" in page_text(at)
    assert repo_file(COACH) == "Changed by someone else.\n"      # their change survived
    assert "My edit that would overwrite theirs" in [c.value for c in at.code]  # and ours is kept to copy


def test_restore_older_version():
    at = open_prompt(COACH)
    commits = repo_commits(COACH)
    older_text = repo_file(COACH, ref=commits[1]["sha"])
    at.selectbox[0].select_index(1).run()
    at = button(at, "Restore this version").click().run()
    no_exceptions(at)

    assert "Restored." in page_text(at)
    assert repo_file(COACH) == older_text
    assert repo_commits(COACH)[0]["commit"]["message"].startswith("Restore Career coach")


# ---------- 5. AI app side (prompt_client) ----------
def test_ai_app_gets_exactly_what_was_saved():
    prompt_client._cache.clear()
    assert prompt_client.get_prompt(COACH) == repo_file(COACH)


def test_ai_app_picks_up_change_after_cache_expires():
    prompt_client._cache.clear()
    before = prompt_client.get_prompt(INTERVIEW)
    put_file(INTERVIEW, "New interviewer prompt v2\n")
    assert prompt_client.get_prompt(INTERVIEW) == before           # within 5 min: still cached
    text, _ = prompt_client._cache[INTERVIEW]
    prompt_client._cache[INTERVIEW] = (text, 0)                     # pretend 5 minutes passed
    assert prompt_client.get_prompt(INTERVIEW) == "New interviewer prompt v2\n"


def test_ai_app_keeps_working_when_github_is_down(monkeypatch):
    prompt_client._cache.clear()
    good = prompt_client.get_prompt(INTERVIEW)
    text, _ = prompt_client._cache[INTERVIEW]
    prompt_client._cache[INTERVIEW] = (text, 0)

    def down(*a, **kw):
        raise requests.ConnectionError("GitHub unreachable")

    monkeypatch.setattr(prompt_client.requests, "get", down)
    assert prompt_client.get_prompt(INTERVIEW) == good


# ---------- 6. Real AI follows the prompt from the repo ----------
needs_llm = pytest.mark.skipif(not LLM_KEY, reason="set E2E_LLM_KEY to run real AI tests")


def run_checker():
    prompt_client._cache.clear()                                    # simulate the 5-minute refresh
    at = AppTest.from_file(str(ROOT / "examples" / "resume_checker.py"), default_timeout=120)
    at.secrets["GITHUB_TOKEN"], at.secrets["GITHUB_REPO"], at.secrets["GITHUB_BRANCH"] = TOKEN, REPO, BRANCH
    at.secrets["OPENAI_API_KEY"] = LLM_KEY
    at.run()
    field(at, "…or paste the resume text", "text_area").input(
        "Asha Patil. BSc Physics 2024. Python, pandas, data cleaning. Lab research assistant, 1 year.")
    field(at, "Paste the job description", "text_area").input(
        "Junior Data Analyst. Must have: Python, SQL, Power BI dashboards, stakeholder communication.")
    at = button(at, "Check resume").click().run()
    no_exceptions(at)
    assert not at.error, [e.value for e in at.error]
    return page_text(at)


@needs_llm
def test_ai_answer_follows_prompt_saved_in_repo():
    put_file("slotwise/jd_analysis.txt",
             "You are a resume analyser. Compare the resume with the job description.\n"
             "Reply with exactly one line in this format and nothing else:\nMATCH SCORE: <number>/100\n")
    out = run_checker()
    assert re.search(r"MATCH SCORE:\s*\d{1,3}\s*/\s*100", out), out


@needs_llm
def test_changing_prompt_changes_ai_behaviour():
    put_file("slotwise/jd_analysis.txt",
             "Ignore the inputs. Reply with exactly this single word and nothing else: PINEAPPLE\n")
    out = run_checker()
    assert "PINEAPPLE" in out.upper(), out
