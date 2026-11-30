"""Prompt Manager: edit AI prompts stored in a GitHub repo. Every save is a commit."""
import base64
import difflib
import html
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import streamlit as st
from PIL import Image

from auth import verify_password

API = "https://api.github.com"
PROMPT_EXT = (".txt", ".md")
NEW_FOLDER = "+ New folder"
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
.block-container { padding-top: 2.25rem; max-width: 1080px; }
[data-testid="stSidebar"] { border-right: 1px solid #E3E8F0; }
h1, h2, h3 { color: #16233A; letter-spacing: -0.02em; }
.pm-title { font-size: 1.6rem; font-weight: 700; margin: 0 0 .25rem; letter-spacing: -0.02em; }
.pm-title span { color: #8796AD; font-weight: 500; }
.pm-meta { color: #55657E; font-size: .9rem; margin-bottom: 1rem; }
.pm-meta b { color: #16233A; font-weight: 600; }
.pm-dirty { color: #8A5A00; font-size: .875rem; font-weight: 600; }
.pm-brand { font-weight: 700; font-size: 1.05rem; line-height: 1.2; color: #16233A; }
.pm-sub { color: #55657E; font-size: .8rem; }
textarea { line-height: 1.6 !important; font-size: .975rem !important; }
:focus-visible { outline: 2px solid #1F3A68 !important; outline-offset: 2px; }
</style>
""", unsafe_allow_html=True)

# ---------- Settings ----------
try:
    TOKEN = st.secrets["GITHUB_TOKEN"]
    REPO = st.secrets["GITHUB_REPO"]
    BRANCH = st.secrets.get("GITHUB_BRANCH", "main")
    USERS = st.secrets.get("users", {})
except Exception:
    st.error("Missing settings. Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and fill it in.")
    st.stop()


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


if st.session_state.get("user") not in USERS:
    login_page()
    st.stop()

ME = USERS[st.session_state["user"]]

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


def list_prompts():
    tree = gh("GET", f"/git/trees/{BRANCH}", params={"recursive": 1})["tree"]
    return sorted(
        t["path"] for t in tree
        if t["type"] == "blob" and "/" in t["path"] and t["path"].endswith(PROMPT_EXT)
    )


def read(path, ref=None):
    d = gh("GET", f"/contents/{path}", params={"ref": ref or BRANCH})
    return base64.b64decode(d["content"]).decode("utf-8"), d["sha"]


def write(path, text, message, sha=None):
    body = {
        "message": message,
        "content": base64.b64encode(text.encode("utf-8")).decode(),
        "branch": BRANCH,
        "author": {"name": ME["name"], "email": ME.get("email") or f"{st.session_state['user']}@prompt-manager.local"},
    }
    if sha:
        body["sha"] = sha  # GitHub rejects the save (409) if the file changed since we read it
    gh("PUT", f"/contents/{path}", json=body)


def history(path):
    return gh("GET", "/commits", params={"path": path, "sha": BRANCH, "per_page": 30})


def ago(iso):
    secs = (datetime.now(timezone.utc) - datetime.fromisoformat(iso.replace("Z", "+00:00"))).total_seconds()
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if secs >= size:
            n = int(secs // size)
            return f"{n} {unit}{'s' if n > 1 else ''} ago"
    return "just now"


def flash(kind, msg):
    st.session_state["flash"] = (kind, msg)


def save(path, text, message, sha):
    try:
        write(path, text, message, sha)
        flash("success", "Saved. AI apps start using it within 5 minutes.")
    except GitHubError as e:
        if e.status in (409, 422):
            flash("error", "Someone else saved this prompt while you were editing. Copy your text, reload the page, and save again.")
        else:
            flash("error", f"Couldn't save. {e}")
    st.rerun()


def go_to(path):
    st.session_state["goto"] = path


# ---------- Load prompts ----------
try:
    prompts = list_prompts()
except GitHubError as e:
    if e.status == 409:
        st.error("The prompts repo is empty. Add a README on GitHub first, then reload.")
    elif e.status in (401, 403, 404):
        st.error(f"Can't open `{REPO}`. Check the repo name and that the token can read and write it. ({e})")
    else:
        st.error(str(e))
    st.stop()

folders = sorted({p.rsplit("/", 1)[0] for p in prompts})

if "goto" in st.session_state:
    app_name, _, file_name = st.session_state.pop("goto").rpartition("/")
    st.session_state["app_sel"], st.session_state["file_sel"] = app_name, file_name

# ---------- Sidebar ----------
with st.sidebar:
    logo, brand = st.columns([1, 3.2])
    logo.image(MARK, width=44)
    brand.markdown('<div class="pm-brand">Prompt Manager</div><div class="pm-sub">VigyanShaala AI apps</div>',
                   unsafe_allow_html=True)
    st.write("")

    path = None
    if folders:
        if st.session_state.get("app_sel") not in folders:
            st.session_state["app_sel"] = folders[0]
        app_sel = st.selectbox("App", folders, key="app_sel")
        files = [p.rsplit("/", 1)[1] for p in prompts if p.rsplit("/", 1)[0] == app_sel]
        if st.session_state.get("file_sel") not in files:
            st.session_state["file_sel"] = files[0]
        file_sel = st.radio("Prompt", files, key="file_sel")
        path = f"{app_sel}/{file_sel}"

    st.divider()
    with st.expander("New prompt", expanded=not prompts):
        with st.form("new_prompt", clear_on_submit=True):
            folder_pick = st.selectbox("App folder", folders + [NEW_FOLDER])
            new_folder = st.text_input("New folder name", placeholder="curie",
                                       help='Only needed if you picked "+ New folder".')
            file_name = st.text_input("File name", placeholder="career_coach.txt")
            if st.form_submit_button("Create prompt", use_container_width=True):
                app_name = new_folder.strip() if folder_pick == NEW_FOLDER else folder_pick
                file_name = file_name.strip()
                new_path = f"{app_name}/{file_name}"
                if folder_pick == NEW_FOLDER and not re.fullmatch(r"[a-z0-9_-]+", app_name):
                    st.error("Folder name: lowercase letters, numbers, - and _ only.")
                elif not re.fullmatch(r"[a-z0-9_-]+\.(txt|md)", file_name):
                    st.error("File name: lowercase letters, numbers, - and _, ending in .txt or .md.")
                elif new_path in prompts:
                    st.error("That prompt already exists.")
                else:
                    try:
                        write(new_path, "Write your prompt here.\n", f"Add {new_path}")
                        go_to(new_path)
                        flash("success", "Prompt created. Replace the placeholder text and save.")
                        st.rerun()
                    except GitHubError as e:
                        st.error(f"Couldn't create it. {e}")

    st.divider()
    st.caption(f"Signed in as **{ME['name']}**")
    st.caption(f"Repo `{REPO}` · `{BRANCH}`")
    if st.button("Sign out", use_container_width=True):
        st.session_state.clear()
        st.rerun()

# ---------- Main ----------
if "flash" in st.session_state:
    kind, msg = st.session_state.pop("flash")
    getattr(st, kind)(msg)

if not path:
    st.markdown('<div class="pm-title">No prompts yet</div>', unsafe_allow_html=True)
    st.write("Create the first one under **New prompt** in the sidebar. Pick a folder for the app "
             "(for example `slotwise`) and a file name (for example `jd_analysis.txt`).")
    st.stop()

current, sha = read(path)
commits = history(path)
last = commits[0]["commit"] if commits else None

app_name, file_name = path.rsplit("/", 1)
st.markdown(f'<div class="pm-title"><span>{html.escape(app_name)} /</span> {html.escape(file_name)}</div>',
            unsafe_allow_html=True)
if last:
    st.markdown(
        f'<div class="pm-meta">Live · changed {ago(last["author"]["date"])} by <b>{html.escape(last["author"]["name"])}</b>'
        f' · “{html.escape(last["message"].splitlines()[0])}”</div>',
        unsafe_allow_html=True)

edit_tab, history_tab = st.tabs(["Edit", f"History ({len(commits)})"])

with edit_tab:
    edited = st.text_area("Prompt text", current, height=420, key=f"edit-{path}-{sha}")
    dirty = edited != current
    words = len(edited.split())
    st.markdown(
        f'<span class="pm-dirty">Unsaved changes</span> · <span class="pm-sub">{words} words</span>' if dirty
        else f'<span class="pm-sub">No changes · {words} words</span>',
        unsafe_allow_html=True)
    message = st.text_input("What did you change?", placeholder="e.g. Ask for a score out of 100",
                            key=f"msg-{path}-{sha}", help="Shows in History so others know why it changed.")
    if st.button("Save to GitHub", type="primary", disabled=not dirty):
        save(path, edited, message.strip() or f"Update {path}", sha)

    with st.expander("Use this prompt in an AI app"):
        st.code(f'from prompt_client import get_prompt\n\nsystem_prompt = get_prompt("{path}")', language="python")
        st.caption("Apps pick up a saved change within 5 minutes. No redeploy needed.")

with history_tab:
    if not commits:
        st.info("No history yet.")
    else:
        def label(c):
            date = c["commit"]["author"]["date"][:16].replace("T", " ")
            title = c["commit"]["message"].splitlines()[0]
            return f'{date} · {c["commit"]["author"]["name"]} · {title}'

        pick = st.selectbox("Version", commits, format_func=label)
        if pick["sha"] == commits[0]["sha"]:
            st.caption("This is the live version.")
            st.code(current, language=None)
        else:
            old, _ = read(path, pick["sha"])
            diff = "\n".join(difflib.unified_diff(
                current.splitlines(), old.splitlines(), "live", "this version", lineterm=""))
            st.markdown("**What changes if you restore this version.** Lines with `-` are removed from the live prompt and lines with `+` are added.")
            st.code(diff or "No differences.", language="diff")
            with st.expander("Full text of this version"):
                st.code(old, language=None)
            if st.button("Restore this version", type="primary"):
                save(path, old, f"Restore {path} to version from {label(pick)[:16]}", sha)
