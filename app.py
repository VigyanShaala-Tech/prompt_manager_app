"""Prompt Manager: edit AI prompts stored in a GitHub repo. Every save is a commit.

Journey: Home (all apps) -> App (its prompts, by group) -> Prompt (edit, publish, history).
Repo layout behind the scenes: <app>/<group>/<prompt>.md or <app>/<prompt>.md, plus <app>/app.json
(on the production branch) with the app's staging and production addresses.
"""
import base64
import difflib
import hashlib
import hmac
import html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import requests
import streamlit as st
from PIL import Image

from auth import verify_password

API = "https://api.github.com"
PROMPT_EXT = (".txt", ".md")
MAX_FAILS, LOCK_SECONDS = 5, 300
MARK = Image.open(Path(__file__).parent / "assets" / "mark.png")

st.set_page_config(page_title="Prompt Manager · VigyanShaala", page_icon=MARK, layout="wide")

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Atkinson+Hyperlegible:wght@400;700&family=JetBrains+Mono&display=swap');
html, body, [data-testid="stAppViewContainer"], [data-testid="stSidebar"], textarea, input, button {
  font-family: 'Atkinson Hyperlegible', sans-serif !important;
}
pre, code { font-family: 'JetBrains Mono', monospace !important; font-size: .85rem !important; }
::selection { background: #FBE7A1; color: #16233A; }
.block-container { padding-top: 2rem; max-width: 980px; }
[data-testid="stSidebar"] { border-right: 1px solid #E3E8F0; }
h1, h2, h3 { color: #16233A; letter-spacing: -0.02em; }
.pm-title { font-size: 1.75rem; font-weight: 700; margin: .25rem 0 .2rem; color: #16233A; letter-spacing: -0.02em; }
.pm-lead { color: #55657E; font-size: 1rem; margin-bottom: 1.25rem; max-width: 62ch; }
.pm-meta { color: #55657E; font-size: .9rem; }
.pm-meta b { color: #16233A; }
.pm-row-title { font-weight: 700; font-size: 1.05rem; color: #16233A; }
.pm-dirty { color: #8A5A00; font-size: .875rem; font-weight: 700; }
.pm-brand { font-weight: 700; font-size: 1.05rem; line-height: 1.2; color: #16233A; }
.pm-sub { color: #55657E; font-size: .8rem; }
.pm-step { display: flex; gap: .75rem; margin: .6rem 0; color: #16233A; }
.pm-step b.n { flex: none; width: 1.6rem; height: 1.6rem; border-radius: 50%; background: #1F3A68; color: #fff;
  display: inline-flex; align-items: center; justify-content: center; font-size: .85rem; }
.pm-badge { display: inline-block; padding: .1rem .55rem; border-radius: 999px; font-size: .78rem; font-weight: 700; }
.pm-live { background: #E3F2E7; color: #1D5E30; }
.pm-changed { background: #FFF1CC; color: #6E4B00; }
.pm-new { background: #E4ECFA; color: #1F3A68; }
.pm-avatar { flex: none; width: 3.5rem; height: 3.5rem; border-radius: 50%; background: #1F3A68; color: #fff;
  display: inline-flex; align-items: center; justify-content: center; font-weight: 700; font-size: 1.25rem; }
.pm-profile { display: flex; gap: 1rem; align-items: center; }
.pm-section { font-weight: 700; color: #16233A; font-size: 1.1rem; margin: 1.5rem 0 .25rem; }
.pm-env { background: #FFF1CC; color: #6E4B00; border: 1px solid #F2D27A; border-radius: 8px;
  padding: .5rem .9rem; font-weight: 700; margin-bottom: 1rem; }
textarea { line-height: 1.6 !important; font-size: .975rem !important; }
:focus-visible { outline: 2px solid #1F3A68 !important; outline-offset: 2px; }
</style>
""", unsafe_allow_html=True)

# ---------- Settings ----------
try:
    TOKEN = st.secrets["GITHUB_TOKEN"]
    REPO = st.secrets["GITHUB_REPO"]
    # Two versions of every prompt: edits land in STAGE; production apps read PROD; "Publish" copies STAGE -> PROD.
    PROD = st.secrets.get("PRODUCTION_BRANCH") or st.secrets.get("GITHUB_BRANCH", "main")
    STAGE = st.secrets.get("STAGING_BRANCH", "staging")
    ENVIRONMENT = st.secrets.get("ENVIRONMENT", "")  # e.g. "STAGING" on the test copy of this website
    # Signs the "reload your prompts" call to each app. Same value in every app's PROMPTS_REFRESH_SECRET.
    REFRESH_SECRET = st.secrets.get("PROMPTS_REFRESH_SECRET", "")
    USERS = st.secrets.get("users", {})  # backup username/password logins
    # Microsoft sign-in is on when [auth] and [auth.microsoft] are in secrets.toml (see secrets.toml.example).
    MICROSOFT = "microsoft" in st.secrets.get("auth", {})
except Exception:
    st.error("Missing settings. Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and fill it in.")
    st.stop()

if ENVIRONMENT:
    st.markdown(f'<div class="pm-env">{html.escape(ENVIRONMENT)} website. For testing new features only; '
                f'it doesn\'t touch the real prompts.</div>', unsafe_allow_html=True)


# ---------- Login ----------
@st.cache_resource
def failed_logins():
    # ponytail: in-memory, per server process; resets on restart. Fine for one internal app instance.
    return {}


def login_page():
    _, mid, _ = st.columns([1, 1.1, 1])
    with mid:
        st.write("")
        st.image(MARK, width=56)
        st.markdown("## Prompt Manager")
        st.caption("Edit the prompts behind VigyanShaala's AI apps.")
        if MICROSOFT:
            st.button("Sign in with Microsoft", type="primary", use_container_width=True,
                      on_click=st.login, args=("microsoft",))
            if not USERS:
                return
            st.caption("Or use a backup login:")
        if not USERS:
            st.error("No logins set up yet. Run `python auth.py` and add the result to secrets.toml.")
            return
        with st.form("login"):
            username = st.text_input("Username", autocomplete="username")
            password = st.text_input("Password", type="password", autocomplete="current-password")
            submitted = st.form_submit_button("Sign in", type="primary", use_container_width=True)
        if not submitted:
            return
        key = username.strip().lower()
        record = failed_logins().get(key, {"fails": 0, "until": 0})
        if record["until"] > time.time():
            mins = int((record["until"] - time.time()) // 60) + 1
            st.error(f"Too many wrong attempts. Try again in {mins} min.")
            return
        user = USERS.get(key)
        if verify_password(password, user["password_hash"] if user else None):
            failed_logins().pop(key, None)
            st.session_state["user"] = key
            st.rerun()
        time.sleep(1)
        record["fails"] += 1
        if record["fails"] >= MAX_FAILS:
            record = {"fails": 0, "until": time.time() + LOCK_SECONDS}
        failed_logins()[key] = record
        st.error("Wrong username or password.")


# ---------- GitHub ----------
session = requests.Session()
session.headers.update({
    "Authorization": f"Bearer {TOKEN}",
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
})


class GitHubError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(f"GitHub {status}: {message}")
        self.status = status


def gh(method, path, **kw):
    r = session.request(method, f"{API}/repos/{REPO}{path}", timeout=15, **kw)
    if r.status_code >= 400:
        try:
            msg = r.json().get("message", r.text)
        except ValueError:
            msg = r.text
        raise GitHubError(r.status_code, msg)
    return r.json()


# Reads are cached for 60s to keep pages fast; every write clears the cache.
@st.cache_resource(show_spinner=False)
def ensure_staging_branch(stage, prod):
    """Create the staging branch from production the first time the app runs."""
    try:
        gh("GET", f"/git/ref/heads/{stage}")
        return
    except GitHubError as e:
        if e.status != 404:
            raise
    sha = gh("GET", f"/git/ref/heads/{prod}")["object"]["sha"]
    gh("POST", "/git/refs", json={"ref": f"refs/heads/{stage}", "sha": sha})


def _prompt_files(branch):
    """{path: blob sha} for every prompt on a branch. Same sha on two branches = same text."""
    tree = gh("GET", f"/git/trees/{branch}", params={"recursive": 1})["tree"]
    return {
        t["path"]: t["sha"] for t in tree
        if t["type"] == "blob" and t["path"].count("/") in (1, 2) and t["path"].endswith(PROMPT_EXT)
    }


@st.cache_data(ttl=60, show_spinner=False)
def both_branches(stage, prod):
    """Staging and production prompt lists, fetched at the same time."""
    with ThreadPoolExecutor(2) as pool:
        return tuple(pool.map(_prompt_files, (stage, prod)))


@st.cache_data(ttl=60, show_spinner=False)
def app_config(app):
    """<app>/app.json on production: {"name", "stagingUrl", "productionUrl"}. ({}, None) if it doesn't exist."""
    try:
        text, sha = read(f"{app}/app.json", PROD)
        return json.loads(text), sha
    except GitHubError as e:
        if e.status == 404:
            return {}, None
        raise


@st.cache_data(ttl=60, show_spinner=False)
def read(path, ref=None):
    d = gh("GET", f"/contents/{path}", params={"ref": ref or STAGE})
    return base64.b64decode(d["content"]).decode("utf-8"), d["sha"]


def _history(path):
    return gh("GET", "/commits", params={"path": path, "sha": STAGE, "per_page": 30})


@st.cache_data(ttl=60, show_spinner=False)
def histories(paths):
    """{path: commits} for many paths, fetched at the same time: 8 prompts take ~0.5 s instead of ~4 s."""
    with ThreadPoolExecutor(8) as pool:
        return dict(zip(paths, pool.map(_history, paths)))


def history(path):
    return histories((path,))[path]


def write(path, text, message, sha=None, branch=None):
    body = {
        "message": message,
        "content": base64.b64encode(text.encode("utf-8")).decode(),
        "branch": branch or STAGE,
        "author": {"name": ME["name"], "email": ME.get("email") or f"{ME['id']}@prompt-manager.local"},
    }
    if sha:
        body["sha"] = sha  # GitHub rejects the save (409) if the file changed since we read it
    try:
        gh("PUT", f"/contents/{path}", json=body)
    finally:
        st.cache_data.clear()


@st.cache_data(ttl=60, show_spinner=False)
def team():
    """team.json on production: the emails allowed to sign in with Microsoft. ([], None) until someone is added."""
    try:
        text, sha = read("team.json", PROD)
        return [e.lower() for e in json.loads(text).get("emails", [])], sha
    except GitHubError as e:
        if e.status == 404:
            return [], None
        raise


def microsoft_email():
    return (st.user.get("email") or st.user.get("preferred_username") or "").strip().lower()


def signed_in():
    """{"id", "name", "email"} of whoever is signed in, or None."""
    key = st.session_state.get("user")
    if key in USERS:
        return {"id": key, **USERS[key]}
    if MICROSOFT and st.user.get("is_logged_in") and microsoft_email() in team()[0]:
        email = microsoft_email()
        return {"id": email, "name": st.user.get("name") or email, "email": email}
    return None


ME = signed_in()
if not ME:
    if MICROSOFT and st.user.get("is_logged_in"):  # a real Microsoft account, but not on the team list
        _, mid, _ = st.columns([1, 1.1, 1])
        with mid:
            st.markdown("## Not on the team yet")
            st.write(f"You're signed in as **{microsoft_email() or 'an account with no email'}**, but that email "
                     "isn't on the Prompt Manager team. Ask a team member to add it on the **Team** page.")
            st.button("Sign out", on_click=st.logout)
    else:
        login_page()
    st.stop()


# ---------- Helpers ----------
def slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")


def nice(name):
    """cover-letter -> Cover letter, app/jd_analysis.txt -> Jd analysis, app/grammar/system.md -> Grammar / System"""
    parts = name.split("/")
    words = [p.rsplit(".", 1)[0].replace("_", " ").replace("-", " ") for p in (parts[1:] or parts)]
    return " / ".join(w[:1].upper() + w[1:] for w in words)


def group_of(path):
    parts = path.split("/")
    return parts[1] if len(parts) == 3 else ""


def sign(secret, timestamp, body):
    """HMAC-SHA256 of "<timestamp>.<body>". prompt_client.verify_refresh() checks it on the app side."""
    return "sha256=" + hmac.new(secret.encode(), f"{timestamp}.{body}".encode(), hashlib.sha256).hexdigest()


def notify(app, env):
    """Tell one deploy of an app to reload its prompts. Returns a sentence for the message shown after a save."""
    url = app_config(app)[0].get("stagingUrl" if env == "staging" else "productionUrl", "").strip()
    if not url:
        return f"No {env} address is set for {nice(app)}, so it picks up the change on its own schedule."
    if not REFRESH_SECRET:
        return f"PROMPTS_REFRESH_SECRET isn't set, so the {env} app wasn't told to reload."
    body = json.dumps({"app": app, "env": env})
    ts = str(int(time.time()))
    try:
        r = requests.post(url.rstrip("/") + "/api/prompts/refresh", data=body, timeout=10, headers={
            "Content-Type": "application/json", "X-Prompts-Timestamp": ts,
            "X-Prompts-Signature": sign(REFRESH_SECRET, ts, body)})
        if r.ok:
            return f"The {env} app reloaded its prompts."
        return f"The {env} app answered {r.status_code} and didn't reload. Use Re-sync on the app page to try again."
    except requests.RequestException:
        return f"The {env} app didn't respond, so it may still use the old prompt. Use Re-sync on the app page."


def valid_url(url):
    return not url or re.match(r"^(https://[^\s/]+|http://(localhost|127\.0\.0\.1)(:\d+)?)(/\S*)?$", url)


def ago(iso):
    secs = (datetime.now(timezone.utc) - datetime.fromisoformat(iso.replace("Z", "+00:00"))).total_seconds()
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if secs >= size:
            n = int(secs // size)
            return f"{n} {unit}{'s' if n > 1 else ''} ago"
    return "just now"


def changed_line(commits):
    if not commits:
        return "No changes yet"
    c = commits[0]["commit"]["author"]
    return f"Changed {ago(c['date'])} by <b>{html.escape(c['name'])}</b>"


def esc(s):
    return html.escape(s)


def title(text, lead=None):
    st.markdown(f'<div class="pm-title">{esc(text)}</div>', unsafe_allow_html=True)
    if lead:
        st.markdown(f'<div class="pm-lead">{lead}</div>', unsafe_allow_html=True)


EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def save_team(emails, sha, message):
    try:
        write("team.json", json.dumps({"emails": sorted(emails)}, indent=2) + "\n", message, sha, branch=PROD)
        return True
    except GitHubError as e:
        flash("error", f"Couldn't save the team list. Reload and try again. ({e})")
        return False


def add_member(emails, sha):
    email = st.session_state.get("new-member", "").strip().lower()
    if not EMAIL.fullmatch(email):
        flash("error", "That doesn't look like an email address.")
    elif email in emails:
        flash("info", f"{email} is already on the team.")
    elif save_team(emails + [email], sha, f"Add {email} to the Prompt Manager team"):
        st.session_state["new-member"] = ""
        flash("success", f"Added {email}. They can now sign in with Microsoft.")


def remove_member(emails, sha, email):
    if save_team([e for e in emails if e != email], sha, f"Remove {email} from the Prompt Manager team"):
        flash("success", f"Removed {email}. They can't sign in any more.")


def sign_out():
    microsoft = MICROSOFT and st.user.get("is_logged_in")
    st.session_state.clear()
    if microsoft:
        st.logout()


@st.cache_data(ttl=60, show_spinner=False)
def my_changes(email):
    """Your last 10 saves and publishes, newest first."""
    commits = []
    for branch in (STAGE, PROD):
        commits += gh("GET", "/commits", params={"author": email, "sha": branch, "per_page": 10})
    seen, out = set(), []
    for c in sorted(commits, key=lambda c: c["commit"]["author"]["date"], reverse=True):
        if c["sha"] not in seen:
            seen.add(c["sha"]); out.append(c)
    return out[:10]


def go(view, app=None, prompt=None):
    st.session_state.update(view=view, app=app, prompt=prompt)


def flash(kind, msg):
    st.session_state["flash"] = (kind, msg)


# Save/restore run as button callbacks: they finish before the page redraws, so no st.rerun() is needed.
def save_prompt(path, sha, text_key, msg_key):
    text = st.session_state[text_key]
    message = st.session_state.get(msg_key, "").strip() or f"Update {nice(path)}"
    try:
        write(path, text, message, sha)
        flash("success", "Saved to staging. " + notify(path.split("/")[0], "staging")
              + " Test it there, then publish it from the Publish tab.")
    except GitHubError as e:
        if e.status in (409, 422) and read(path)[0] == text:  # e.g. Save clicked twice: the first click saved it
            flash("success", "Saved to staging. Test it there, then publish it from the Publish tab.")
        elif e.status in (409, 422):
            st.session_state["lost_draft"] = text
            flash("error", "Someone else saved this prompt while you were editing, so your change wasn't saved. "
                           "Their version is shown now; your text is kept below so you can re-apply it.")
        else:
            flash("error", f"Couldn't save. {e}")


def restore_prompt(path, text, message, sha):
    try:
        write(path, text, message, sha)
        flash("success", "Restored in staging. " + notify(path.split("/")[0], "staging") + " Publish it to make it live.")
    except GitHubError as e:
        flash("error", f"Couldn't restore. {e}")


def publish_prompt(path, text, prod_sha):
    try:
        write(path, text, f"Publish {nice(path)} ({nice(path.split('/')[0])}) to production", prod_sha, branch=PROD)
        flash("success", "Published. " + notify(path.split("/")[0], "production"))
    except GitHubError as e:
        flash("error", "Production changed while you were looking. Reload the page and publish again."
              if e.status in (409, 422) else f"Couldn't publish. {e}")


def publish_app(app, paths):
    """Copy every unpublished prompt of one app from staging to production in ONE commit.
    Blobs are shared between branches, so production just points at staging's file versions."""
    try:
        head = gh("GET", f"/git/ref/heads/{PROD}")["object"]["sha"]
        base_tree = gh("GET", f"/git/commits/{head}")["tree"]["sha"]
        tree = gh("POST", "/git/trees", json={"base_tree": base_tree, "tree": [
            {"path": p, "mode": "100644", "type": "blob", "sha": stage_files[p]} for p in paths]})["sha"]
        who = {"name": ME["name"], "email": ME.get("email") or f"{ME['id']}@prompt-manager.local"}
        commit = gh("POST", "/git/commits", json={
            "message": f"Publish {len(paths)} prompt{'s' if len(paths) != 1 else ''} of {nice(app)} to production",
            "tree": tree, "parents": [head], "author": who})["sha"]
        gh("PATCH", f"/git/refs/heads/{PROD}", json={"sha": commit, "force": False})  # fails if production moved
        flash("success", f"Published {len(paths)} prompt{'s' if len(paths) != 1 else ''}. "
              + notify(app, "production"))
    except GitHubError as e:
        flash("error", "Production changed while you were looking. Reload the page and publish again."
              if e.status in (409, 422) else f"Couldn't publish. {e}")
    finally:
        st.cache_data.clear()


def resync(app, env):
    flash("info", notify(app, env))


def save_addresses(app, cfg, sha):
    new = {"name": cfg.get("name") or nice(app),
           "stagingUrl": st.session_state[f"url-stg-{app}"].strip(),
           "productionUrl": st.session_state[f"url-prod-{app}"].strip()}
    if not all(valid_url(u) for u in (new["stagingUrl"], new["productionUrl"])):
        flash("error", "Addresses must start with https:// (or http://localhost for testing).")
        return
    try:
        write(f"{app}/app.json", json.dumps(new, indent=2) + "\n", f"Set the app addresses of {nice(app)}",
              sha, branch=PROD)
        flash("success", "Addresses saved.")
    except GitHubError as e:
        flash("error", f"Couldn't save the addresses. {e}")


def discard_staging(path, prod_text, stage_sha):
    try:
        write(path, prod_text, f"Discard staging changes to {nice(path)}", stage_sha)
        flash("success", "Staging changes discarded. Staging now matches production. "
              + notify(path.split("/")[0], "staging"))
    except GitHubError as e:
        flash("error", f"Couldn't discard. {e}")


def status(path):
    """live = staging matches production; changed = staging has unpublished edits; new = not in production yet."""
    if path not in prod_files:
        return "new"
    return "live" if prod_files[path] == stage_files[path] else "changed"


BADGE = {"live": ("pm-live", "Live"), "changed": ("pm-changed", "Not published yet"),
         "new": ("pm-new", "New, not in production")}


def badge(path):
    css, text = BADGE[status(path)]
    return f'<span class="pm-badge {css}">{text}</span>'


def check_name(label, name, max_len=40):
    if not name.strip():
        return f"Please enter the {label}."
    if len(name) > max_len:
        return f"{label.capitalize()} is too long (max {max_len} characters)."
    if not slug(name):
        return f"{label.capitalize()} needs at least one letter or number."
    return None


def developer_box(app, path=None):
    cfg = app_config(app)[0]
    linked = [env for env, key in (("staging", "stagingUrl"), ("live", "productionUrl")) if cfg.get(key)]
    with st.expander("For developers: connect this to the AI app"):
        if linked:
            st.success(f"Connected: Save tells the staging app to reload, Publish tells the live app. "
                       f"Changes show up within seconds ({' and '.join(linked)} address set).")
        else:
            st.info("No app address yet, so the app isn't told when prompts change. "
                    "Add its addresses under **App addresses and Re-sync** on the app's page.")
        owner, repo_name = REPO.split("/")
        target = path or f"{app}/<group>/<prompt>.md"
        st.markdown(f"""
**Step 1. Make a read-only GitHub token** (once per app, about 2 minutes)

1. Sign in to GitHub.
2. Open [github.com/settings/personal-access-tokens/new](https://github.com/settings/personal-access-tokens/new).
3. **Token name:** the app's name, e.g. `{app} prompts`.
4. **Resource owner:** `{owner}`.
5. **Expiration:** 1 year.
6. **Repository access:** choose **Only select repositories**, then pick `{repo_name}`.
7. **Permissions → Repository permissions → Contents:** choose **Read-only**.
8. Click **Generate token**.
9. Copy the token now (it starts with `github_pat_`). GitHub shows it only once.
10. If GitHub says the token needs approval, ask a `{owner}` owner to approve it.

**Step 2. Add 4 settings to the app's hosting** (Elestio: open the app → **Environment variables**)

1. `GITHUB_TOKEN` = the token from step 1.
2. `PROMPTS_REPO` = `{REPO}`
3. `PROMPTS_BRANCH` = `{STAGE}` on the staging copy of the app, `{PROD}` on the live app.
4. `PROMPTS_REFRESH_SECRET` = ask the Prompt Manager admin (the same value as on the Prompt Manager server).
5. Save, then restart the app.

**Step 3. Read the prompt in the app's code** (developer, once)

1. The prompt is the file `{target}` in the `{REPO}` repo.
2. Next.js app: copy these two files from the `{owner}/cover_letter_builder` repo:
   `lib/prompts.ts` and `app/api/prompts/refresh/route.ts`.
3. Where the app calls the AI, use `await getPrompt("<group>/<prompt>", "<prompt text as fallback>")`.

**Step 4. Connect it here**

1. On this app's page, open **App addresses and Re-sync**.
2. Fill in the staging and live web addresses, e.g. `https://staging-{app}.vigyanshaala.com`.
3. Click **Save addresses**, then **Re-sync staging** to check it works.
""")
        st.caption("Only for Streamlit apps, which can't receive that call: use `get_prompt()` from "
                   "[prompt_client.py](https://github.com/VigyanShaala-Tech/prompt_manager_app/blob/main/prompt_client.py) "
                   "instead. It checks GitHub for changes every 5 minutes.")


# ---------- Load data ----------
try:
    with st.spinner("Loading prompts from GitHub…"):
        ensure_staging_branch(STAGE, PROD)
        stage_files, prod_files = both_branches(STAGE, PROD)
    prompts = sorted(stage_files)
except GitHubError as e:
    if e.status == 409:
        st.error("The prompts repo is empty. Add a README on GitHub first, then reload.")
    elif e.status in (401, 403, 404):
        st.error(f"Can't open `{REPO}`. Check the repo name and that the token can read and write it. ({e})")
    else:
        st.error(str(e))
    st.stop()

apps = {}
for p in prompts:
    apps.setdefault(p.split("/")[0], []).append(p)

st.session_state.setdefault("view", "home")
view, cur_app, cur_prompt = st.session_state["view"], st.session_state.get("app"), st.session_state.get("prompt")
if (view in ("app", "new_prompt") and cur_app not in apps) or (view == "prompt" and cur_prompt not in prompts):
    view = "home"

# ---------- Sidebar ----------
with st.sidebar:
    logo, brand = st.columns([1, 3.2])
    logo.image(MARK, width=44)
    brand.markdown('<div class="pm-brand">Prompt Manager</div><div class="pm-sub">VigyanShaala AI apps</div>',
                   unsafe_allow_html=True)
    st.write("")
    st.button("All apps", on_click=go, args=("home",), use_container_width=True,
              type="primary" if view == "home" else "secondary")
    for a in apps:
        st.button(nice(a), key=f"nav-{a}", on_click=go, args=("app", a), use_container_width=True,
                  type="primary" if cur_app == a and view in ("app", "prompt", "new_prompt") else "secondary")
    st.button("Add app", on_click=go, args=("new_app",), use_container_width=True,
              type="primary" if view == "new_app" else "secondary")
    st.divider()
    waiting = sum(status(p) != "live" for p in prompts)
    st.caption(f"{waiting} change{'s' if waiting != 1 else ''} waiting to publish" if waiting
               else "Everything is published")
    st.button(f"{ME['name']} · Profile", key="nav-profile", on_click=go, args=("profile",), icon=":material/person:",
              use_container_width=True, type="primary" if view == "profile" else "secondary")

# ---------- Main ----------
if "flash" in st.session_state:
    kind, msg = st.session_state.pop("flash")
    getattr(st, kind)(msg)

if view == "home":
    head, action = st.columns([4, 1])
    with head:
        title("Your AI apps", "Each app has its own prompts. Edits are saved to <b>staging</b> first so you can "
                              "test them. When a prompt is ready, <b>publish</b> it and the live app uses it.")
    action.write("")
    action.button("Add app", type="primary", on_click=go, args=("new_app",), use_container_width=True, key="home-add")

    if not apps:
        st.markdown("**Get started in three steps**")
        for n, step in enumerate([
            "Add an app, e.g. <b>Cover letter</b>, and write its first prompt.",
            "Edit and <b>Save</b>: the change goes to staging, where you can test it safely.",
            "<b>Publish</b> when it's ready: the live app starts using it. Every version is kept.",
        ], 1):
            st.markdown(f'<div class="pm-step"><b class="n">{n}</b><span>{step}</span></div>', unsafe_allow_html=True)
    with st.spinner("Loading…"):
        hist = histories(tuple(apps))
    for a, paths in apps.items():
        with st.container(border=True):
            info, btn = st.columns([5, 1])
            count = f"{len(paths)} prompt{'s' if len(paths) != 1 else ''}"
            pending = sum(status(p) != "live" for p in paths)
            flag = (f' · <span class="pm-badge pm-changed">{pending} not published</span>' if pending
                    else ' · <span class="pm-badge pm-live">All live</span>')
            info.markdown(f'<div class="pm-row-title">{esc(nice(a))}</div>'
                          f'<div class="pm-meta">{count}{flag} · {changed_line(hist[a])}</div>', unsafe_allow_html=True)
            btn.button("Open", key=f"open-{a}", on_click=go, args=("app", a), use_container_width=True)

elif view == "app":
    st.button("Back to all apps", on_click=go, args=("home",))
    head, action = st.columns([4, 1])
    with head:
        title(nice(cur_app), f"Prompts used by the {esc(nice(cur_app))} app. Open one to edit it.")
    action.write("")
    action.button("Add prompt", type="primary", on_click=go, args=("new_prompt", cur_app),
                  use_container_width=True)
    waiting = [p for p in apps[cur_app] if status(p) != "live"]
    if waiting:
        with st.container(border=True):
            st.markdown(f"**{len(waiting)} prompt{'s' if len(waiting) != 1 else ''} not published yet:** "
                        + ", ".join(esc(nice(p)) for p in waiting))
            st.button(f"Publish all {len(waiting)} to production", type="primary", key=f"publish-all-{cur_app}",
                      on_click=publish_app, args=(cur_app, waiting),
                      help="Copies every unpublished prompt of this app to production in one step.")

    with st.spinner("Loading…"):
        hist = histories(tuple(apps[cur_app]))
    groups = {}
    for p in apps[cur_app]:
        groups.setdefault(group_of(p), []).append(p)
    for g in sorted(groups, key=lambda g: (g != "", g)):  # prompts without a group first
        if g:
            st.markdown(f"#### {esc(nice('x/' + g))}")
        for p in groups[g]:
            with st.container(border=True):
                info, btn = st.columns([5, 1])
                info.markdown(f'<div class="pm-row-title">{esc(nice(p).rsplit(" / ", 1)[-1])}</div>'
                              f'<div class="pm-meta">{badge(p)} · {changed_line(hist[p])}</div>', unsafe_allow_html=True)
                btn.button("Open", key=f"open-{p}", on_click=go, args=("prompt", cur_app, p), use_container_width=True)

    cfg, cfg_sha = app_config(cur_app)
    with st.expander("App addresses and Re-sync"):
        st.caption("After a save, the Prompt Manager tells the staging app to reload its prompts; after a publish, "
                   "the production app. Leave an address empty if that app checks for changes on its own.")
        st.text_input("Staging app address", cfg.get("stagingUrl", ""), key=f"url-stg-{cur_app}",
                      placeholder="https://staging.example.org")
        st.text_input("Production app address", cfg.get("productionUrl", ""), key=f"url-prod-{cur_app}",
                      placeholder="https://example.org")
        save_col, stg_col, prod_col = st.columns(3)
        save_col.button("Save addresses", on_click=save_addresses, args=(cur_app, cfg, cfg_sha),
                        use_container_width=True)
        stg_col.button("Re-sync staging", on_click=resync, args=(cur_app, "staging"), use_container_width=True,
                       help="Tell the staging app to reload its prompts now.")
        prod_col.button("Re-sync production", on_click=resync, args=(cur_app, "production"),
                        use_container_width=True, help="Tell the production app to reload its prompts now.")
    developer_box(cur_app)

elif view == "prompt":
    app_name = cur_prompt.split("/")[0]
    st.button(f"Back to {nice(app_name)}", on_click=go, args=("app", app_name))
    with st.spinner("Loading prompt…"):
        current, sha = read(cur_prompt)
        commits = history(cur_prompt)
    state = status(cur_prompt)
    title(nice(cur_prompt), f"{esc(nice(app_name))} · {badge(cur_prompt)} · {changed_line(commits)}")

    edit_tab, publish_tab, history_tab = st.tabs([
        "Edit (staging)",
        "Publish" if state == "live" else "Publish (1 change waiting)",
        f"History ({len(commits)} version{'s' if len(commits) != 1 else ''})",
    ])

    with publish_tab:
        if state == "live":
            st.success("Production is up to date. The live app uses exactly what you see in staging.")
        else:
            if state == "new":
                prod_text, prod_sha = "", None
                st.markdown("**This prompt isn't in production yet.** Publishing adds it, so the live app can use it.")
                st.code(current, language=None)
            else:
                prod_text, prod_sha = read(cur_prompt, PROD)
                st.markdown("**Staging has changes that production doesn't have yet.** Lines starting with `-` "
                            "are what production uses now; lines starting with `+` replace them when you publish.")
                st.code("\n".join(difflib.unified_diff(prod_text.splitlines(), current.splitlines(),
                                                       "production (live)", "staging", lineterm="")),
                        language="diff")
            st.caption("Tested it in the staging app? Publishing makes the live app use it.")
            pub, disc = st.columns(2)
            pub.button("Publish to production", type="primary", use_container_width=True,
                       on_click=publish_prompt, args=(cur_prompt, current, prod_sha))
            if state == "changed":
                disc.button("Discard staging changes", use_container_width=True,
                            help="Throw away the unpublished edits and go back to what production uses.",
                            on_click=discard_staging, args=(cur_prompt, prod_text, sha))

    with edit_tab:
        st.caption("You're editing the staging version. The live app keeps using the published version "
                   "until you publish from the Publish tab.")
        edited = st.text_area("Prompt text", current, height=400, key=f"edit-{cur_prompt}-{sha}",
                              help="This is the exact text the AI receives as its instructions.")
        dirty = edited != current
        words = len(edited.split())
        st.markdown(
            f'<span class="pm-dirty">Unsaved changes</span> · <span class="pm-sub">{words} words</span>' if dirty
            else f'<span class="pm-sub">No changes · {words} words</span>',
            unsafe_allow_html=True)
        message = st.text_input("What did you change, and why?", placeholder="e.g. Ask for a score out of 100",
                                key=f"msg-{cur_prompt}-{sha}", help="Shown in History so the team knows why it changed.")
        st.button("Save changes", type="primary", disabled=not dirty, on_click=save_prompt,
                  args=(cur_prompt, sha, f"edit-{cur_prompt}-{sha}", f"msg-{cur_prompt}-{sha}"))
        if st.session_state.get("lost_draft"):
            with st.expander("Your unsaved text (copy it, then paste it above and save again)", expanded=True):
                st.code(st.session_state.pop("lost_draft"), language=None)

    with history_tab:
        def label(c):
            a = c["commit"]["author"]
            return (f'{a["date"][:16].replace("T", " ")} · {a["name"]} · '
                    f'{c["commit"]["message"].splitlines()[0]} ({c["sha"][:7]})')

        labels = [label(c) for c in commits]  # plain strings: unique thanks to the short commit id
        pick = commits[labels.index(st.selectbox("Pick a version", labels))]
        if pick["sha"] == commits[0]["sha"]:
            st.caption("This is the current staging version.")
            st.code(current, language=None)
        else:
            old, _ = read(cur_prompt, pick["sha"])
            diff = "\n".join(difflib.unified_diff(
                current.splitlines(), old.splitlines(), "live", "this version", lineterm=""))
            st.markdown("**What changes if you restore this version.** Lines starting with `-` are removed "
                        "from the current staging text, and lines starting with `+` are added back. "
                        "Restoring goes to staging; publish afterwards to make it live.")
            st.code(diff or "No differences.", language="diff")
            with st.expander("Full text of this version"):
                st.code(old, language=None)
            st.button("Restore this version", type="primary", on_click=restore_prompt,
                      args=(cur_prompt, old, f"Restore {nice(cur_prompt)} to version from {label(pick)[:16]}", sha))

    developer_box(app_name, cur_prompt)

elif view == "profile":
    initials = "".join(w[0] for w in ME["name"].split()[:2]).upper() or "?"
    method = "Microsoft account" if ME["id"] not in USERS else "Backup login"
    with st.container(border=True):
        card, out = st.columns([5, 1])
        card.markdown(f'<div class="pm-profile"><span class="pm-avatar">{esc(initials)}</span><div>'
                      f'<div class="pm-title" style="margin:0">{esc(ME["name"])}</div>'
                      f'<div class="pm-meta">{esc(ME.get("email") or ME["id"])} · Signed in with {method}</div>'
                      f'</div></div>', unsafe_allow_html=True)
        out.write("")
        out.button("Sign out", on_click=sign_out, use_container_width=True)

    if ME.get("email"):
        st.markdown('<div class="pm-section">Your recent changes</div>', unsafe_allow_html=True)
        with st.spinner("Loading…"):
            mine = my_changes(ME["email"])
        if not mine:
            st.caption("Nothing yet. Your saves and publishes will show here.")
        for c in mine:
            st.markdown(f'<div class="pm-meta">{ago(c["commit"]["author"]["date"])} · '
                        f'{esc(c["commit"]["message"].splitlines()[0])}</div>', unsafe_allow_html=True)

    if MICROSOFT:
        st.markdown('<div class="pm-section">Team</div>', unsafe_allow_html=True)
        st.caption("People on this list can sign in with their VigyanShaala Microsoft account. "
                   "Anyone on the team can add or remove people.")
        emails, team_sha = team()
        with st.form("add-member", border=False):
            field_col, add_col = st.columns([4, 1], vertical_alignment="bottom")
            field_col.text_input("Email address", key="new-member", placeholder="name@vigyanshaala.com")
            add_col.form_submit_button("Add to team", type="primary", on_click=add_member, args=(emails, team_sha),
                                       use_container_width=True)
        if not emails:
            st.info("Nobody is on the team yet. Add the first email above.")
        for email in emails:
            with st.container(border=True):
                who, btn = st.columns([5, 1], vertical_alignment="center")
                me = email == (ME.get("email") or "").lower()
                who.markdown(f'<div class="pm-row-title">{esc(email)}</div>'
                             + ('<div class="pm-meta">You</div>' if me else ""), unsafe_allow_html=True)
                if not me:  # can't lock yourself out
                    btn.button("Remove", key=f"rm-{email}", on_click=remove_member, args=(emails, team_sha, email),
                               use_container_width=True)

elif view == "new_app":
    st.button("Back to all apps", on_click=go, args=("home",))
    title("Add an app", "An app is one of our AI products, like the cover letter writer or Curie. "
                        "Give it a name and write its first prompt. You can add more prompts later.")
    with st.form("new_app"):
        app_label = st.text_input("App name", placeholder="Curie")
        prompt_label = st.text_input("First prompt name", placeholder="Career coach",
                                     help="A short name for what this prompt does.")
        text = st.text_area("Prompt text", height=260,
                            placeholder="You are a friendly career coach for students. ...",
                            help="The instructions the AI follows. You can change this any time.")
        submitted = st.form_submit_button("Create app", type="primary")
    if submitted:
        err = check_name("app name", app_label) or check_name("prompt name", prompt_label, 60)
        new_path = f"{slug(app_label)}/{slug(prompt_label)}.md"
        if not err and slug(app_label) in apps:
            err = f"An app called {nice(slug(app_label))} already exists. Open it from the sidebar to add prompts."
        if not err and not text.strip():
            err = "Please write the prompt text."
        if err:
            st.error(err)
        else:
            try:
                write(new_path, text.strip() + "\n", f"Add app {app_label.strip()} with prompt {prompt_label.strip()}")
                go("prompt", slug(app_label), new_path)
                flash("success", f"{app_label.strip()} created in staging. Test it, then publish it from the Publish tab. "
                                 "Share the developer steps below with whoever builds the app.")
                st.rerun()
            except GitHubError as e:
                st.error(f"Couldn't create the app. {e}")

elif view == "new_prompt":
    st.button(f"Back to {nice(cur_app)}", on_click=go, args=("app", cur_app))
    title(f"Add a prompt to {nice(cur_app)}", "Give the prompt a short name and write what the AI should do.")
    existing_groups = sorted({group_of(p) for p in apps[cur_app]} - {""})
    with st.form("new_prompt"):
        prompt_label = st.text_input("Prompt name", placeholder="Interview questions",
                                     help="A short name for what this prompt does.")
        group_label = st.text_input("Group (optional)", placeholder=", ".join(existing_groups) or "e.g. Grammar",
                                    help="Prompts in the same group are listed together. Type an existing group "
                                         "name to add to it, or a new one to create it.")
        text = st.text_area("Prompt text", height=260, placeholder="You are an interviewer. ...",
                            help="The instructions the AI follows. You can change this any time.")
        submitted = st.form_submit_button("Create prompt", type="primary")
    if submitted:
        err = check_name("prompt name", prompt_label, 60) or (
            group_label.strip() and check_name("group name", group_label))
        folder = f"{cur_app}/{slug(group_label)}" if group_label.strip() else cur_app
        new_path = f"{folder}/{slug(prompt_label)}.md"
        if not err and any(p.rsplit(".", 1)[0] == new_path.rsplit(".", 1)[0] for p in prompts):
            err = f"{nice(cur_app)} already has a prompt called {nice(new_path)}."
        if not err and not text.strip():
            err = "Please write the prompt text."
        if err:
            st.error(err)
        else:
            try:
                write(new_path, text.strip() + "\n", f"Add prompt {prompt_label.strip()} to {nice(cur_app)}")
                go("prompt", cur_app, new_path)
                flash("success", f"Prompt created in staging. {notify(cur_app, 'staging')} Publish it when it's ready. "
                                 f"A developer can load it with get_prompt(\"{new_path}\").")
                st.rerun()
            except GitHubError as e:
                st.error(f"Couldn't create the prompt. {e}")
