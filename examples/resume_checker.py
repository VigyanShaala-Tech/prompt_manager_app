"""Demo AI app: a resume checker that loads its prompt from GitHub via prompt_client.

Shows the full loop: edit the prompt in Prompt Manager -> this app picks it up -> the AI uses it.

Run from the repo root (it reuses .streamlit/secrets.toml):
    pip install -r examples/requirements.txt
    streamlit run examples/resume_checker.py --server.port 8520
Needs in secrets.toml: GITHUB_TOKEN, GITHUB_REPO, and OPENAI_API_KEY (OpenAI or OpenRouter key;
optional: OPENAI_MODEL, OPENAI_BASE_URL). OPENAI_API_KEY can also come from the environment.
"""
import os
import sys
import time
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import prompt_client  # noqa: E402
from prompt_client import get_prompt  # noqa: E402

PROMPT_PATH = "slotwise/jd_analysis.txt"

st.set_page_config(page_title="Resume Checker (demo)", layout="wide")

# prompt_client reads env vars; in this demo they come from secrets.toml
os.environ.setdefault("GITHUB_TOKEN", st.secrets.get("GITHUB_TOKEN", ""))
os.environ.setdefault("PROMPTS_REPO", st.secrets.get("GITHUB_REPO", ""))
PROD_BRANCH = st.secrets.get("PRODUCTION_BRANCH") or st.secrets.get("GITHUB_BRANCH", "main")
STAGE_BRANCH = st.secrets.get("STAGING_BRANCH", "staging")


def setting(name):
    """secrets.toml first, then environment; ignores 'sk-your...' placeholders."""
    for v in (st.secrets.get(name, ""), os.environ.get(name, "")):
        if v and not v.startswith("sk-your"):
            return v
    return ""


# Works with OpenAI keys (sk-...) and OpenRouter keys (sk-or-...).
OPENAI_KEY = setting("OPENAI_API_KEY")
OPENROUTER = OPENAI_KEY.startswith("sk-or-")
BASE_URL = setting("OPENAI_BASE_URL") or ("https://openrouter.ai/api/v1" if OPENROUTER else None)
MODEL = setting("OPENAI_MODEL") or ("openai/gpt-4o-mini" if OPENROUTER else "gpt-4o-mini")

st.title("Resume Checker")
st.caption("Demo AI app. Its instructions come from the Prompt Manager, not from this code.")

# ---------- Which version of the prompt ----------
# A real app has this fixed by its PROMPTS_BRANCH setting; the demo lets you switch to compare.
env = st.radio("Run as", ["Production app", "Staging app"], horizontal=True,
               help="Production uses only published prompts. Staging also sees saved, unpublished changes.")
branch = STAGE_BRANCH if env == "Staging app" else PROD_BRANCH
key = (branch, PROMPT_PATH)

# ---------- Prompt in use ----------
try:
    system_prompt = get_prompt(PROMPT_PATH, branch=branch)
except Exception as e:
    st.error(f"Couldn't load the prompt `{PROMPT_PATH}` ({branch}) from GitHub: {e}")
    st.stop()

fetched_at = prompt_client._cache[key][1]
age = int(time.time() - fetched_at)
next_check = max(prompt_client.TTL - age, 0)

with st.container(border=True):
    left, right = st.columns([4, 1])
    left.markdown(f"**Prompt in use:** `{PROMPT_PATH}` · version: **{branch}**  \n"
                  f"Downloaded from GitHub {age} s ago. Checks again for changes in {next_check // 60} min {next_check % 60} s.")
    if right.button("Fetch latest now", use_container_width=True,
                    help="Demo only: skip the 5-minute wait. Real apps just wait."):
        prompt_client._cache.pop(key, None)
        st.rerun()
    with st.expander("Show the prompt the AI will receive"):
        st.code(system_prompt, language=None)

# ---------- Inputs ----------
c1, c2 = st.columns(2)
with c1:
    st.subheader("Resume")
    upload = st.file_uploader("Upload a PDF", type=["pdf"])
    resume_text = st.text_area("…or paste the resume text", height=220)
with c2:
    st.subheader("Job description")
    jd_text = st.text_area("Paste the job description", height=300)


def pdf_to_text(file):
    from pypdf import PdfReader
    return "\n".join(page.extract_text() or "" for page in PdfReader(file).pages)


if st.button("Check resume", type="primary"):
    resume = pdf_to_text(upload) if upload else resume_text
    if not resume.strip() or not jd_text.strip():
        st.error("Add both a resume and a job description.")
        st.stop()
    if not OPENAI_KEY:
        st.warning("Add an OpenAI or OpenRouter key to `.streamlit/secrets.toml` as `OPENAI_API_KEY = \"sk-...\"` "
                   "to run the AI. The prompt above is what it would send.")
        st.stop()

    from openai import OpenAI
    with st.spinner("Asking the AI…"):
        try:
            reply = OpenAI(api_key=OPENAI_KEY, base_url=BASE_URL).chat.completions.create(
                model=MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"RESUME:\n{resume[:20000]}\n\nJOB DESCRIPTION:\n{jd_text[:10000]}"},
                ],
            )
        except Exception as e:
            st.error(f"The AI call failed: {e}")
            st.stop()
    st.subheader("Result")
    st.markdown(reply.choices[0].message.content)
    st.caption(f"Model: {MODEL} · Prompt: {PROMPT_PATH} ({branch})")
