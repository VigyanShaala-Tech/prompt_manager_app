"""Prompt Manager: edit AI prompts stored in a GitHub repo. Every save is a commit."""
import base64
import difflib
import re

import requests
import streamlit as st

API = "https://api.github.com"
PROMPT_EXT = (".txt", ".md")

st.set_page_config(page_title="Prompt Manager", layout="wide")

try:
    TOKEN = st.secrets["GITHUB_TOKEN"]
    REPO = st.secrets["GITHUB_REPO"]
    BRANCH = st.secrets.get("GITHUB_BRANCH", "main")
except Exception:
    st.error("Missing settings. Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and fill it in.")
    st.stop()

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
        if t["type"] == "blob" and t["path"].endswith(PROMPT_EXT)
        and not t["path"].lower().startswith("readme")
    )


def read(path, ref=None):
    d = gh("GET", f"/contents/{path}", params={"ref": ref or BRANCH})
    return base64.b64decode(d["content"]).decode("utf-8"), d["sha"]


def write(path, text, message, sha=None):
    body = {"message": message, "content": base64.b64encode(text.encode("utf-8")).decode(), "branch": BRANCH}
    if sha:
        body["sha"] = sha  # GitHub rejects the save (409) if the file changed since we read it
    gh("PUT", f"/contents/{path}", json=body)


def history(path):
    return gh("GET", "/commits", params={"path": path, "sha": BRANCH, "per_page": 30})


def flash(kind, msg):
    st.session_state["flash"] = (kind, msg)


def save(path, text, message, sha):
    try:
        write(path, text, message, sha)
        flash("success", f"Saved `{path}`. Apps pick it up within 5 minutes.")
    except GitHubError as e:
        if e.status in (409, 422):
            flash("error", "Someone changed this file in GitHub after you opened it. Copy your edit, reload, and save again.")
        else:
            flash("error", str(e))
    st.rerun()


# ---------- Sidebar ----------
st.sidebar.title("Prompt Manager")
st.sidebar.caption(f"`{REPO}` · branch `{BRANCH}`")

try:
    prompts = list_prompts()
except GitHubError as e:
    if e.status == 409:
        st.error("The repo is empty. Add any file (e.g. a README) on GitHub first, then reload.")
    elif e.status in (401, 403, 404):
        st.error(f"Can't open `{REPO}`. Check the repo name and that the token can read and write its contents. ({e})")
    else:
        st.error(str(e))
    st.stop()

NEW_FOLDER = "+ New folder"
folders = sorted({p.rsplit("/", 1)[0] for p in prompts if "/" in p})

with st.sidebar.form("new_prompt", clear_on_submit=True):
    st.markdown("**New prompt**")
    folder_pick = st.selectbox("App folder", folders + [NEW_FOLDER])
    new_folder = st.text_input("New folder name (only if you picked \"+ New folder\")", placeholder="curie")
    file_name = st.text_input("File name", placeholder="jd_analysis.txt")
    if st.form_submit_button("Create"):
        app_name = new_folder.strip() if folder_pick == NEW_FOLDER else folder_pick
        new_path = f"{app_name}/{file_name.strip()}"
        if folder_pick == NEW_FOLDER and not re.fullmatch(r"[a-z0-9_-]+", app_name):
            st.error("App folder: lowercase letters, numbers, - and _ only.")
        elif not re.fullmatch(r"[a-z0-9_-]+\.(txt|md)", file_name.strip()):
            st.error("File name: lowercase, ending in .txt or .md.")
        elif new_path in prompts:
            st.error("That prompt already exists.")
        else:
            try:
                write(new_path, "Write your prompt here.\n", f"Add {new_path}")
                st.session_state["goto"] = new_path
                flash("success", f"Created `{new_path}`.")
                st.rerun()
            except GitHubError as e:
                st.error(str(e))

if not prompts:
    st.info("No prompts yet. Create one in the sidebar.")
    st.stop()

if "goto" in st.session_state:
    st.session_state["selected"] = st.session_state.pop("goto")
if st.session_state.get("selected") not in prompts:
    st.session_state["selected"] = prompts[0]

path = st.sidebar.radio("Prompts", prompts, key="selected")

# ---------- Main ----------
if "flash" in st.session_state:
    kind, msg = st.session_state.pop("flash")
    getattr(st, kind)(msg)

st.header(path)
st.caption(f'AI app reads it with: `get_prompt("{path}")`')

edit_tab, history_tab = st.tabs(["Edit", "History"])

with edit_tab:
    current, sha = read(path)
    edited = st.text_area("Prompt", current, height=450, key=f"edit-{path}-{sha}")
    message = st.text_input("What changed?", placeholder="e.g. Ask for a score out of 100", key=f"msg-{path}-{sha}")
    if st.button("Save to GitHub", type="primary", disabled=edited == current):
        save(path, edited, message.strip() or f"Update {path}", sha)

with history_tab:
    commits = history(path)

    def label(c):
        date = c["commit"]["author"]["date"][:16].replace("T", " ")
        title = c["commit"]["message"].splitlines()[0]
        return f'{date} · {c["commit"]["author"]["name"]} · {title} ({c["sha"][:7]})'

    pick = st.selectbox("Version", commits, format_func=label)
    if pick["sha"] == commits[0]["sha"]:
        st.caption("This is the live version.")
        st.code(current, language=None)
    else:
        old, _ = read(path, pick["sha"])
        diff = "\n".join(difflib.unified_diff(
            current.splitlines(), old.splitlines(), "live", pick["sha"][:7], lineterm=""))
        st.markdown("**Changes if you restore this version** (`-` live, `+` this version)")
        st.code(diff or "No differences.", language="diff")
        with st.expander("Full text of this version"):
            st.code(old, language=None)
        if st.button("Restore this version", type="primary"):
            save(path, old, f"Restore {path} to {pick['sha'][:7]}", sha)
