# Prompt Manager App

A simple web app where anyone on the team can edit the prompts our AI apps use. You don't need git or coding.

Prompts live in a separate GitHub repo: [VigyanShaala-Tech/prompt_manger](https://github.com/VigyanShaala-Tech/prompt_manger). This app edits that repo, and each save becomes a commit there.

## How it fits together

```
 Prompt Manager App (this repo)    the team edits prompts here
          │  Save    = commit to the "staging" branch, then a signed call to the app's staging copy
          │  Publish = copy to "main", then a signed call to the live app
          ▼
 Prompts repo (prompt_manger)      every prompt + full history; staging and main branches
          │  each app downloads its branch at startup and when called
          ▼
 AI apps (cover letter, ...)       staging copy reads "staging", live copy reads "main"
```

The call to an app is `POST <address>/api/prompts/refresh`, signed with `PROMPTS_REFRESH_SECRET` (headers `X-Prompts-Timestamp` and `X-Prompts-Signature: sha256=HMAC(secret, "<timestamp>.<body>")`). It carries no prompt text; it only tells the app to download its prompts again. Each app's two addresses are set on its page and stored in `<app>/app.json` on `main`.

## What's in this repo

| File | What it does |
|---|---|
| `app.py` | The Streamlit app: sign in, list, edit, create, publish, view history, restore prompts |
| `auth.py` | Creates logins (`python auth.py`) and checks passwords. Passwords are stored only as hashes |
| `assets/mark.png` | VigyanShaala logo used in the app |
| `.streamlit/config.toml` | Theme (VigyanShaala navy) and hides the developer menu |
| `prompt_client.py` | Copy into a Python AI app: `get_prompt()`, and `verify_refresh()` for the reload call |
| `requirements.txt` | Python packages |
| `.streamlit/secrets.toml.example` | Template for the settings file (token, repo, branch, signing key) |
| `DEPLOY.md`, `deploy/` | How to run it on our EC2 server |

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
- **Home** lists every AI app. Click **Open** on an app to see its prompts, listed by group.
- **Add app:** give the app a name (e.g. "Curie"), name its first prompt (e.g. "Career coach") and write the text.
- **Add prompt:** on an app's page, click **Add prompt**, name it, optionally give it a group, and write the text.
- **Edit:** open a prompt, change the text, say what changed and why, and click **Save changes**. It goes to staging, and the staging app reloads.
- **Publish:** on a prompt's Publish tab, or **Publish all** on the app page. The live app reloads.
- **App addresses and Re-sync:** on the app page. Set the staging and production addresses once; Re-sync tells an app to reload if it missed a call.
- **For developers:** every app and prompt page has a "connect this to the AI app" section with the exact `get_prompt(...)` line.
- Behind the scenes, names become files: "Curie" + group "Coach" + "Career coach" is stored as `curie/coach/career_coach.md`.
- **History:** pick an older version to see what's different, then click **Restore this version** (goes to staging) and publish to roll production back.
- If two people edit the same prompt at once, the second save is blocked instead of overwriting the first.

## Using prompts in an AI app

Give each deploy of the app these settings:

```
GITHUB_TOKEN=<read-only token for prompt_manger>
PROMPTS_REPO=VigyanShaala-Tech/prompt_manger
PROMPTS_BRANCH=staging        # the staging copy;  main for the live app
PROMPTS_REFRESH_SECRET=<same value as in the Prompt Manager>
```

- **Web apps** (Next.js, FastAPI, Flask): download the app's prompts at startup, keep them in memory, and add `POST /api/prompts/refresh`, which checks the signature and downloads them again. In Python, `prompt_client.verify_refresh()` checks the signature. Then set the app's two addresses on its page in the Prompt Manager.
- **Streamlit apps** can't receive that call. Copy `prompt_client.py` and use `get_prompt("cover-letter/grammar/system.md")`; it re-checks every 5 minutes.

If GitHub is down, apps keep using the prompts they have. Run `python prompt_client.py` to self-test the client.

## End-to-end tests

`tests/test_e2e.py` drives the real app and checks the real prompts repo. It runs on throwaway branches that are deleted afterwards, so live prompts are never touched.

```
pip install pytest
python -m pytest tests -v
```

It covers: login (wrong password, lockout, success), the staging branch being created, Add app, Add prompt with and without a group, edit and save (exact text, Unicode), publish one prompt and Publish all (one commit), discard, blocking a save when someone else saved first, restore, app addresses, the signed reload call reaching a test app after save, publish and Re-sync, and the Python client (per-branch prompts, 5-minute refresh, GitHub down).

## Deploy

**On our EC2 server (Ubuntu, behind the ALB): follow [DEPLOY.md](DEPLOY.md).** It covers every step, from creating the folder to the live URL.

Alternative:

On [Streamlit Community Cloud](https://share.streamlit.io): create a new app from this repo with `app.py` as the main file, then paste the contents of your `secrets.toml` into **Settings → Secrets**.
