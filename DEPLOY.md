# Deploying the Prompt Manager on EC2 (Ubuntu)

Total time: about 45 minutes the first time.

**The result:** the Prompt Manager runs on our EC2 server on **port 8506** and opens at an address like
`https://prompts.<our-domain>` through our existing Load Balancer (ALB). Prompts are never stored on
the server. Every save goes straight to the `prompt_manger` repo on GitHub.

```
Browser ─► ALB (HTTPS) ─► EC2 port 8506 (Prompt Manager) ──Save──► GitHub: prompt_manger repo
```

Before you start, have these ready:

- [ ] Access to the EC2 server through the AWS console (EC2 → Connect)
- [ ] The **GitHub token** for the `prompt_manger` repo (Contents: Read and write)
- [ ] Access to the **AWS console** (EC2, Load Balancer, Route 53 or our DNS)
- [ ] The web address to use, e.g. `prompts.vigyanshaala.org`

---

## Part A: on the server

### Step 1. Open the server's terminal from the AWS website

1. Sign in to the **AWS console** in your browser.
2. Go to **EC2 → Instances** and tick our server.
3. Click **Connect** (top right).
4. Choose the **EC2 Instance Connect** tab, keep the username **`ubuntu`**, and click **Connect**.
   A black terminal window opens in the browser. That's the server.

   If that tab doesn't work, use the **Session Manager** tab → **Connect**. Then type this first, so you are the `ubuntu` user like in the rest of this guide:
   ```bash
   sudo su - ubuntu
   ```

Every command below is typed **in that browser terminal**.

**Tips for the browser terminal:**
- **Paste:** `Ctrl+Shift+V` (or right-click → Paste). Plain `Ctrl+V` often doesn't work.
- **Copy:** select the text with the mouse, then `Ctrl+Shift+C` (or right-click → Copy).
- If the window closes or times out, click **Connect** again. Everything you did is still on the server.
- For Step 7 you need **two** terminals: open a second browser tab and click **Connect** again.

### Step 2. Install the basic tools

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git
```

Check: `python3 --version` should print 3.10 or newer.

### Step 3. Create the folder

```bash
sudo mkdir -p /opt/prompt-manager
sudo chown ubuntu:ubuntu /opt/prompt-manager
```

The app will live in `/opt/prompt-manager`.

### Step 4. Download the code from GitHub

**If the `prompt_manager_app` repo is public**, run:

```bash
git clone https://github.com/VigyanShaala-Tech/prompt_manager_app.git /opt/prompt-manager
```

**If the repo is private** (most likely), give the server its own read-only key first. This is called a deploy key:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/prompt_manager_deploy -N ""
cat ~/.ssh/prompt_manager_deploy.pub
```

1. Copy the line that `cat` printed (it starts with `ssh-ed25519`).
2. On GitHub, open **prompt_manager_app → Settings → Deploy keys → Add deploy key**, paste the line, name it `ec2-server`, and **leave "Allow write access" unticked**. Then save.
3. Back on the server:

```bash
cat >> ~/.ssh/config <<'EOF'
Host github-prompt-manager
  HostName github.com
  User git
  IdentityFile ~/.ssh/prompt_manager_deploy
EOF
git clone git@github-prompt-manager:VigyanShaala-Tech/prompt_manager_app.git /opt/prompt-manager
```

If it asks "Are you sure you want to continue connecting?", type `yes`.

Check: `ls /opt/prompt-manager` lists `app.py`, `auth.py`, `requirements.txt` and other files.

### Step 5. Create the Python environment and install packages

```bash
cd /opt/prompt-manager
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
```

`.venv` is a private Python just for this app, so it can't clash with the other apps on the server.

### Step 6. Create the settings file (token + logins)

This file holds secrets, so it's created by hand and is **never** in GitHub.

```bash
nano /opt/prompt-manager/.streamlit/secrets.toml
```

Paste this, filling in the real token:

```toml
GITHUB_TOKEN = "github_pat_...paste the token..."
GITHUB_REPO = "VigyanShaala-Tech/prompt_manger"
GITHUB_BRANCH = "main"
PROMPTS_REFRESH_SECRET = "...paste the signing key, the same one every app has..."
```

Save with **Ctrl+O**, **Enter**, then exit with **Ctrl+X**.

Now create a login for each person who will use the app:

```bash
cd /opt/prompt-manager
.venv/bin/python auth.py
```

It asks for a username, name, email and password, then prints a block like this:

```
[users.priya]
name = "Priya ..."
email = "..."
password_hash = "pbkdf2_sha256$..."
```

Open the settings file again (`nano .streamlit/secrets.toml`) and paste that block **at the bottom**. Repeat for each person.

Lock the file so only our server user can read it:

```bash
chmod 600 /opt/prompt-manager/.streamlit/secrets.toml
```

#### Optional: Microsoft sign-in

To let the team sign in with their VigyanShaala Microsoft accounts, ask your Microsoft admin to:

1. Open **Azure portal → App registrations → New registration**.
2. Name it `Prompt Manager`, choose **Accounts in this organizational directory only**, and set the redirect URI to **Web** `https://prompts.<our-domain>/oauth2callback`.
3. From the **Overview** page, copy the **Application (client) ID** and the **Directory (tenant) ID**.
4. Under **Certificates & secrets → New client secret**, create one and copy its **Value** (shown only once).

Then add the `[auth]` and `[auth.microsoft]` sections from `.streamlit/secrets.toml.example` to the settings file.
Sign in once with a backup login, open **Team**, and add each person's email. Only listed emails can sign in.
The client secret expires (6 to 24 months): put a reminder in your calendar to make a new one.

### Step 7. Test run (by hand)

Check that port 8506 is free first. This command should print **nothing**:

```bash
sudo ss -ltnp | grep ':8506'
```

Start the app:

```bash
cd /opt/prompt-manager
.venv/bin/streamlit run app.py --server.port 8506 --server.address 0.0.0.0 --server.headless true
```

In a **second** SSH window, run:

```bash
curl http://localhost:8506/_stcore/health
```

It should print `ok`. Then go back to the first window and press **Ctrl+C** to stop the app.

### Step 8. Keep it running all the time (systemd service)

This makes the app start by itself after a reboot and restart itself if it crashes.

```bash
sudo cp /opt/prompt-manager/deploy/prompt-manager.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now prompt-manager
```

Check:

```bash
sudo systemctl status prompt-manager      # should say "active (running)"
curl http://localhost:8506/_stcore/health  # should print "ok"
```

To see the app's log: `sudo journalctl -u prompt-manager -f` (press Ctrl+C to exit).

---

## Part B: in the AWS console

### Step 9. Let the Load Balancer reach port 8506

1. Go to **EC2 → Instances**, click our server, open the **Security** tab and click its **security group**.
2. Click **Edit inbound rules → Add rule**:
   - Type: **Custom TCP**
   - Port: **8506**
   - Source: **the ALB's security group** (start typing `sg-` and pick the load balancer's group)
3. **Save rules**.

Never set the source to `0.0.0.0/0`. The app should only be reachable through the ALB, which provides HTTPS.

### Step 10. Create a target group for port 8506

1. Go to **EC2 → Target groups → Create target group**.
2. Target type: **Instances**.
3. Name: `prompt-manager-8506`.
4. Protocol: **HTTP**, Port: **8506**, VPC: the same one as our server.
5. Health check path: **`/_stcore/health`**.
6. Click **Next**, tick our EC2 server, click **Include as pending below**, then **Create target group**.

After a minute, the target should show as **healthy**.

### Step 11. Add a rule to the Load Balancer

1. Go to **EC2 → Load Balancers**, pick our ALB, and open the **Listeners** tab.
2. Click the **HTTPS : 443** listener, then **Manage rules → Add rule**.
3. Condition: **Host header** = `prompts.<our-domain>`, e.g. `prompts.vigyanshaala.org`.
4. Action: **Forward to** `prompt-manager-8506`.
5. Give it a priority number that isn't used yet, then **Save**.

If our ALB routes by path (e.g. `/app1`) rather than by host name, use path `/prompts*`. Then also edit
`deploy/prompt-manager.service` so the `ExecStart` line ends with `--server.baseUrlPath prompts`, and run
`sudo systemctl daemon-reload && sudo systemctl restart prompt-manager`.

### Step 12. Point the web address at the Load Balancer

In **Route 53** (or wherever our DNS is managed), add a record:

- Name: `prompts`
- Type: **A, Alias → our Application Load Balancer** (in Route 53). With other DNS providers, use a **CNAME** to the ALB's DNS name.

Make sure the ALB's HTTPS certificate covers this name (for example a `*.vigyanshaala.org` certificate).

---

## Part C: check it works

### Step 13. Test end to end

1. Open `https://prompts.<our-domain>`. The Prompt Manager login appears.
2. Log in with a username and password from Step 6.
3. Open **Cover letter → Grammar / System**, make a small change, write "test from EC2" and click **Save changes**.
4. Open the `prompt_manger` repo on GitHub, switch to the `staging` branch, and check that a new commit, "test from EC2", appears under your name.
5. Use **History → Restore** to undo the test change.

If all 5 work, the deployment is done. ✅

---

## Everyday tasks

**Update the app after new code is pushed to GitHub:**

```bash
cd /opt/prompt-manager
git pull
.venv/bin/pip install -r requirements.txt
sudo systemctl restart prompt-manager
```

**Add a person:** run `.venv/bin/python auth.py`, paste the block into `.streamlit/secrets.toml`, then run `sudo systemctl restart prompt-manager`.

**Remove a person:** delete their `[users.<name>]` block from `.streamlit/secrets.toml`, then run `sudo systemctl restart prompt-manager`.

**Change the GitHub token** (for example when it expires): edit `GITHUB_TOKEN` in `.streamlit/secrets.toml`, then run `sudo systemctl restart prompt-manager`.

Prompt changes **never** need a server update. They go straight to GitHub.

## If something goes wrong

| What you see | What to do |
|---|---|
| `systemctl status` says **failed** | Run `sudo journalctl -u prompt-manager -n 50` and read the last lines for the error |
| Target group says **unhealthy** | Check Step 9: port 8506 must be allowed from the ALB's security group. Run `curl localhost:8506/_stcore/health` on the server |
| Browser shows **502 / 503** | The app isn't running (Step 8) or the target is unhealthy (Step 10) |
| Page loads but stays blank or keeps spinning | With path-based routing, `--server.baseUrlPath` is missing (Step 11) |
| "Missing settings" on the page | `.streamlit/secrets.toml` is missing or in the wrong folder (Step 6) |
| "Can't open VigyanShaala-Tech/prompt_manger" | The token is wrong, expired, or lacks access to the repo |
| "No logins set up yet" | Add at least one `[users.…]` block (Step 6) |
| `git clone` says **Permission denied** | The deploy key wasn't added on GitHub (Step 4) |
