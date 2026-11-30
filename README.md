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
| `app.py` | The Streamlit app: list, edit, create, view history, restore prompts |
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
4. Start the app:
   ```
   streamlit run app.py
   ```
   It opens at http://localhost:8501.

## Using the app

- **Edit:** pick a prompt in the sidebar, change the text, say what changed, and click **Save to GitHub**.
- **New prompt:** in the sidebar, pick the app folder (or "+ New folder"), type a file name like `jd_analysis.txt`, and click **Create**.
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

## Deploy (optional)

On [Streamlit Community Cloud](https://share.streamlit.io): create a new app from this repo with `app.py` as the main file, then paste the contents of your `secrets.toml` into **Settings → Secrets**.
