# Prompt Manager App

A simple web app where anyone on the team can edit the prompts our AI apps use. You don't need git or coding.

Prompts live in a separate GitHub repo: [VigyanShaala-Tech/prompt_manger](https://github.com/VigyanShaala-Tech/prompt_manger). This app edits that repo, and each save becomes a commit there.

## How it fits together

```
 Prompt Manager App (this repo)    the team edits prompts here
          │  Save = commit (GitHub API)
          ▼
 Prompts repo (prompt_manger)      stores every prompt + full history
          │  get_prompt() downloads at most every 5 min
          ▼
 AI apps (Slotwise, Curie, ...)    send the prompt + user data to the LLM
```

## What's in this repo

| File | What it does |
|---|---|
| `app.py` | The Streamlit app: sign in, list, edit, create, view history, restore prompts |
| `auth.py` | Creates logins (`python auth.py`) and checks passwords. Passwords are stored only as hashes |
| `assets/mark.png` | VigyanShaala logo used in the app |
| `.streamlit/config.toml` | Theme (VigyanShaala navy) and hides the developer menu |
| `prompt_client.py` | Copy into each AI app; `get_prompt("app/file.txt")` returns the live prompt |
| `requirements.txt` | Python packages |
| `.streamlit/secrets.toml.example` | Template for the settings file (token, repo, branch) |

## Run it on your computer

1. Install the packages:
   ```
   pip install -r requirements.txt
   ```
2. Create a GitHub token at https://github.com/settings/personal-access-tokens/new
   - **Resource owner:** VigyanShaala-Tech
   - **Repository access:** Only select repositories → `prompt_manger`
   - **Permissions → Contents:** Read and write
   - An org admin may need to approve it.
3. Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and paste in your token.
   This file is in `.gitignore`. Never commit it.
4. Create a login for each person:
   ```
   python auth.py
   ```
   It asks for a username, name, email and password, then prints a `[users.<name>]` block. Paste that block into `secrets.toml`.
5. Start the app:
   ```
   streamlit run app.py
   ```
   It opens at http://localhost:8501.

## Using the app

- **Sign in** with the username and password an admin gave you. Five wrong tries lock that username for 5 minutes. Refreshing the page signs you out.
- **Who changed what:** each save is recorded on GitHub under the signed-in person's name, so History shows who made every change.
- **Remove someone's access:** delete their `[users.<name>]` block from the secrets.
- **Home** lists every AI app (Slotwise, Curie, ...). Click **Open** on an app to see its prompts.
- **Add app:** give the app a name (e.g. "Curie"), name its first prompt (e.g. "Career coach") and write the text.
- **Add prompt:** on an app's page, click **Add prompt**, then name it and write the text.
- **Edit:** open a prompt, change the text, say what changed and why, and click **Save changes**.
- **For developers:** every app and prompt page has a "connect this to the AI app" section with the exact `get_prompt(...)` line.
- Behind the scenes, names become files: "Curie" + "Career coach" is stored as `curie/career_coach.txt`.
- **History:** pick an older version to see what's different, then click **Restore this version** to roll back.
- If two people edit the same prompt at once, the second save is blocked instead of overwriting the first.

## Using prompts in an AI app

1. Copy `prompt_client.py` into the AI app.
2. Set these environment variables in that app:
   ```
   GITHUB_TOKEN=<token with read access to prompt_manger>
   PROMPTS_REPO=VigyanShaala-Tech/prompt_manger
   PROMPTS_BRANCH=main
   ```
3. Use it where you call the LLM:
   ```python
   from prompt_client import get_prompt

   system_prompt = get_prompt("slotwise/jd_analysis.txt")
   ```

Each running copy of the app downloads a prompt at most once every 5 minutes, however many users it has. If GitHub is down, it keeps using the last prompt it got. Run `python prompt_client.py` to self-test this behaviour.

## Demo AI app: Resume Checker

`examples/resume_checker.py` is a small AI app that loads `slotwise/jd_analysis.txt` with `get_prompt()` and sends it to the AI with a resume and job description. Use it to see a prompt change reach a real app.

```
pip install -r examples/requirements.txt
streamlit run examples/resume_checker.py --server.port 8520
```

Add `OPENAI_API_KEY` to `.streamlit/secrets.toml`, above any `[users.` section. An OpenAI key (`sk-...`) or an OpenRouter key (`sk-or-...`) both work.

## End-to-end tests

`tests/test_e2e.py` drives the real app and checks the real prompts repo. It runs on a throwaway branch that is deleted afterwards, so live prompts are never touched.

```
pip install pytest
$env:E2E_LLM_KEY = "sk-..."    # optional, enables the 2 real-AI tests
python -m pytest tests -v
```

It covers: login (wrong password, lockout, success), Add app (validation, file format, author, duplicates), Add prompt, edit and save (exact text, Unicode), blocking a save when someone else saved first, restore, the AI app getting exactly the saved text, the 5-minute refresh, still working when GitHub is down, and the real AI following the prompt (including changing behaviour when the prompt changes).

## Deploy

**On our EC2 server (Ubuntu, behind the ALB): follow [DEPLOY.md](DEPLOY.md).** It covers every step, from creating the folder to the live URL.

Alternative:

On [Streamlit Community Cloud](https://share.streamlit.io): create a new app from this repo with `app.py` as the main file, then paste the contents of your `secrets.toml` into **Settings → Secrets**.
