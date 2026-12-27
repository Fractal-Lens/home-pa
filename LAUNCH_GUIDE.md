# Launch guide

This guide puts Home Personal Assistant online for your household: one small Linux server, HTTPS through Caddy, Google sign-in through Firebase, and a list of who's allowed in. It's the setup my household runs. Plan on about an hour the first time.

## How to use this guide

- **Do the steps in order.** Each one builds on the last.
- **Every step says where it runs:** a web console, or the server's terminal.
- **Paste one command at a time.** Each box holds exactly one command.
- **Check "You should see" before moving on.** If you don't see it, stop. Fix that step using its "If not" line, then run its check again. Don't skip ahead.

## Rules that never bend

1. **Never change `SESSION_SECRET` once anyone has used the app.** Each person's history is filed under an ID made from it. Change it and everyone's chats and lists are orphaned.
2. **Never share or commit `.env` or any `pa_chat.sqlite3*` file.** They hold your keys and your household's conversations.
3. **Back up before every update.** Step 12 says how, and it takes a minute.

## What you need

- An **OpenAI API key** with billing turned on, and a **monthly spending limit**. On OpenAI's [limits page](https://platform.openai.com/settings/organization/limits), under **Spend**, choose **Edit spend limit** and set a hard limit, like $10. If anything ever goes wrong, a month can't cost much more than that.
- A **Google account** for Google Cloud (the server) and Firebase (sign-in).
- The **email addresses** of everyone who should be able to sign in. They must be Google accounts.
- A **password manager** or another safe place for two secrets: your OpenAI key and the app's session secret.

Want to try it first? Run it on your own computer with the [README](README.md)'s "Try it on your computer in five minutes". Come back here when you're ready to put it online.

## Fixed names

The guide uses these names everywhere. Keep them as they are, so every command below works as written.

| What | Name |
| --- | --- |
| The app's user on the server | `skein` |
| The app's folder | `/opt/skein-harness` |
| The backups folder | `/opt/skein-backups` |
| The service | `skein` |
| Where the app listens | `127.0.0.1:8000` (Caddy is the only thing that talks to it) |

## Your values

Wherever you see one of these in angle brackets, replace it, brackets included. Write each one down as you get it.

| Placeholder | What it is | You get it in |
| --- | --- | --- |
| `<ip>` | The server's external IP address, like `203.0.113.7` | Step 1 |
| `<address>` | The app's web address, like `203-0-113-7.sslip.io` or `pa.example.com` | Step 2 |
| `<openai-key>` | Your OpenAI API key, starting `sk-` | What you need |
| `<release>` | The release to install, like `v0.2.0`: the newest one on the repo's Releases page | Step 6 |
| `<project>` | Your Firebase project ID | Step 7 |
| `<api-key>` and `<app-id>` | Your Firebase web app's API key and App ID | Step 7 |
| `<secret>` | A long random secret for `SESSION_SECRET` | Step 8 |
| `<emails>` | The allowed Google addresses, comma-separated with no spaces | Step 8 |
| `<session-id>` | A person's private session ID, starting `sess_u_` | Step 11 |

---

## Step 1. Create the server

**Where:** Google Cloud console, Compute Engine → VM instances → Create instance.

- Machine type: `e2-micro` (enough for a household of two).
- Boot disk: Ubuntu 24.04 LTS or newer.
- Firewall: tick both **Allow HTTP traffic** and **Allow HTTPS traffic**.
- Create it, then note its **External IP**. That's your `<ip>`.
- Make the IP permanent: VPC network → IP addresses, find `<ip>`, and choose **Promote to static IP address**. Otherwise it can change when the server restarts, and your address breaks.

**You should see:** the VM with a green check, and `<ip>` listed as Static.

**If not:** check the two firewall boxes in the VM's settings. Without them, step 9 can't get a certificate.

## Step 2. Choose the address

**Where:** a piece of paper or your notes.

- **No domain?** Write `<ip>` with dashes instead of dots and add `.sslip.io`. `203.0.113.7` becomes `203-0-113-7.sslip.io`. That's your `<address>`, and it works right away. sslip.io is someone else's free service, so you're trusting whoever runs it to keep pointing that name at your server. A domain of your own is safer.
- **Have a domain?** At your domain registrar, add an A record pointing a name like `pa.example.com` at `<ip>`. That name is your `<address>`.

You'll check it from the server in step 3.

## Step 3. Open the server's terminal

**Where:** Google Cloud console, VM instances, the **SSH** button on your VM.

A terminal window opens. Every step from here that says "server terminal" runs in this window.

- Check that `<address>` points at your server.

```bash
getent hosts <address>
```

**You should see:** `<ip>` followed by `<address>`.

**If not:** for sslip.io, check the dashes in `<address>`. For your own domain, wait 10 minutes for the A record to spread, then try again.

## Step 4. Add swap

**Where:** server terminal.

- Swap gives a 1 GB server room to breathe while installing.
- First see whether it already has swap.

```bash
swapon --show
```

- If that printed a line with `/swapfile`, skip to step 5. If it printed nothing, run the next five commands in order.

```bash
sudo fallocate -l 1G /swapfile
```

```bash
sudo chmod 600 /swapfile
```

```bash
sudo mkswap /swapfile
```

```bash
sudo swapon /swapfile
```

```bash
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

- Check it.

```bash
swapon --show
```

**You should see:** a line starting `/swapfile` with size `1024M`.

**If not:** stop. If `fallocate` failed, the disk may be full. This shows the free space:

```bash
df -h /
```

## Step 5. Install the tools

**Where:** server terminal.

- Install Python's virtual environments and git.

```bash
sudo apt update
```

```bash
sudo apt install -y python3-venv git
```

- Check Python's version.

```bash
python3 --version
```

**You should see:** `Python 3.12` or higher.

**If not:** stop. Your image's Python is too old. Recreate the server from step 1 with Ubuntu 24.04 LTS or newer.

- Install **Caddy**, the web server that handles HTTPS for you. Follow the **Debian, Ubuntu, Raspbian** commands at https://caddyserver.com/docs/install, one at a time. Then check it.

```bash
systemctl is-active caddy
```

**You should see:** `active`.

**If not:** rerun Caddy's install commands and watch for the first one that prints an error.

## Step 6. Install the app

**Where:** server terminal, then a browser for the release name.

- Work from `/opt`, a folder the app's user can read. Git and Python stop with "Permission denied" if you run them as that user from your own home folder.

```bash
cd /opt
```

- The app runs as its own user, `skein`, which can't log in and has no admin rights.

```bash
sudo useradd --system --no-create-home --shell /usr/sbin/nologin skein
```

```bash
sudo install -d -o skein -g skein -m 755 /opt/skein-harness
```

- Look up `<release>` on https://github.com/Fractal-Lens/home-pa/releases. Use the newest release, never a random commit.

```bash
sudo -u skein git clone --branch <release> https://github.com/Fractal-Lens/home-pa /opt/skein-harness
```

```bash
sudo -u skein python3 -m venv /opt/skein-harness/.venv
```

```bash
sudo -u skein /opt/skein-harness/.venv/bin/pip install --no-cache-dir -e /opt/skein-harness
```

- Check that it installed.

```bash
sudo -u skein /opt/skein-harness/.venv/bin/python -c "import skein; print('ok')"
```

**You should see:** `ok`. A warning from `pip` about a cache folder is harmless, and so is git's note about a "detached HEAD".

**If not:** stop. Scroll up to the first error in the `pip install` output. A `git clone` that says "already exists and is not an empty directory" means step 6 ran twice. On a first install only, before step 8, delete the folder and start step 6 again from the `install -d` line:

```bash
sudo rm -r /opt/skein-harness
```

## Step 7. Set up Google sign-in

**Where:** Firebase console at https://console.firebase.google.com, then the Google Cloud console.

1. **Create a project.** Its **Project ID** is your `<project>`.
2. **Authentication:** click **Get started** if it's your first visit. Then, under **Sign-in method**, turn on **Google**, pick a project support email, and save. Leave every other sign-in method off.
3. **Project settings → General → Your apps:** add a **Web app**. From the config it shows, write down `apiKey` as `<api-key>` and `appId` as `<app-id>`.
4. **Authentication → Settings → Authorized domains:** add `<address>`.
5. **Google Cloud console:** pick the Firebase project in the project menu at the top. Go to APIs & Services → Credentials, and open the OAuth client named **Web client (auto created by Google Service)**. Under **Authorized redirect URIs**, add this, then save:

```text
https://<address>/__/auth/handler
```

**You should see:** Google listed as Enabled, `<address>` in Authorized domains, and the redirect URI saved on the web client.

**If not:** for item 5, make sure the project menu shows the Firebase project, not the server's project. The web client only appears in the Firebase project.

This redirect, plus the Caddy rule in step 9, is what makes sign-in work from a phone's home screen.

## Step 8. Write the settings file

**Where:** server terminal.

- Make the secret.

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

- Copy the long line it prints into your password manager now. That's your `<secret>`. You'll need it if you ever rebuild the server.
- Create the settings file, readable only by the app.

```bash
sudo install -o skein -g skein -m 600 /dev/null /opt/skein-harness/.env
```

```bash
sudo nano /opt/skein-harness/.env
```

- Paste this, then replace every placeholder:

```ini
OPENAI_API_KEY=<openai-key>
ALLOWED_EMAILS=<emails>
ALLOWED_HOSTS=<address>
SESSION_SECRET=<secret>
FIREBASE_WEB_API_KEY=<api-key>
FIREBASE_PROJECT_ID=<project>
FIREBASE_APP_ID=<app-id>
FIREBASE_AUTH_DOMAIN=<address>
```

- Save with Ctrl+O, then Enter, and exit with Ctrl+X.
- Check that no placeholder is left.

```bash
sudo grep -c '<' /opt/skein-harness/.env
```

**You should see:** `0`.

- Check the file's lock.

```bash
sudo ls -l /opt/skein-harness/.env
```

**You should see:** a line starting `-rw-------` with `skein skein`.

**If not:** if the count isn't `0`, open the file again and replace what's left. If the line doesn't start `-rw-------` with `skein skein`, give it back to the app, lock it, and check again:

```bash
sudo chown skein:skein /opt/skein-harness/.env
```

```bash
sudo chmod 600 /opt/skein-harness/.env
```

## Step 9. Point Caddy at the app

**Where:** server terminal.

- Keep a copy of Caddy's original settings.

```bash
sudo cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.orig
```

```bash
sudo nano /etc/caddy/Caddyfile
```

- Delete everything in the file, paste this, and replace `<address>` and `<project>`:

```caddy
<address> {
	handle /__/auth/* {
		reverse_proxy https://<project>.firebaseapp.com {
			header_up Host {upstream_hostport}
		}
	}
	handle {
		reverse_proxy 127.0.0.1:8000
	}
}
```

- Save and exit, then check it.

```bash
sudo caddy validate --config /etc/caddy/Caddyfile
```

**You should see:** `Valid configuration` on the last line.

```bash
sudo systemctl reload caddy
```

- Check that HTTPS works. The app isn't running yet, so the right answer here is 502.

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://<address>/
```

**You should see:** `502`.

**If not:** if you see `000`, Caddy hasn't got its certificate. Wait a minute and run the `curl` again. Still `000`? Check step 1's firewall boxes, then read Caddy's reason:

```bash
sudo journalctl -u caddy -n 30 --no-pager
```

## Step 10. Run the app as a service

**Where:** server terminal.

```bash
sudo nano /etc/systemd/system/skein.service
```

- Paste this exactly:

```ini
[Unit]
Description=Home Personal Assistant
After=network-online.target
Wants=network-online.target

[Service]
User=skein
Group=skein
UMask=0077
WorkingDirectory=/opt/skein-harness
ExecStart=/opt/skein-harness/.venv/bin/python app.py --host 127.0.0.1 --port 8000 --require-auth
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

- `UMask=0077` keeps the database files the app creates readable by the app alone.
- Save and exit, then start it. `enable --now` also starts it after every reboot.

```bash
sudo systemctl daemon-reload
```

```bash
sudo systemctl enable --now skein
```

```bash
systemctl is-active skein
```

**You should see:** `active`.

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://<address>/
```

**You should see:** `200`.

**If not:** a `403` means `ALLOWED_HOSTS` doesn't match: it must be exactly `<address>`, with no `https://` and no slash. For anything else, read the app's reason.

```bash
sudo journalctl -u skein -n 30 --no-pager
```

The app refuses to start, and says why on a line starting `Error:`, when `OPENAI_API_KEY`, `ALLOWED_EMAILS` or `SESSION_SECRET` is missing, or the model isn't on its small-model list. It doesn't check the Firebase settings, so a mistake there shows up when you sign in (step 11). Fix `.env` (step 8), restart, and repeat this step's checks:

```bash
sudo systemctl restart skein
```

## Step 11. Check it end to end

**Where:** your browser, then your phone.

1. Open `https://<address>` and sign in with an allowed Google account.
   **You should see:** the chat, saying "Say hello to start chatting.", with a **Sign out** button.
2. Send `skein: diagnostic`.
   **You should see:** the model, the cartridge version, and your session ID starting `sess_u_`. Copy the session ID into your notes. The admin commands in step 14 need it.
3. Send `add milk to groceries`.
   **You should see:** a reply with a receipt saying what was saved.
4. Send `skein: notes`.
   **You should see:** groceries, with milk on it.
5. On your phone, open `https://<address>`, choose **Add to Home Screen**, then open the new icon and sign in again.
   **You should see:** the same chat you have in the browser.

**If not:** if sign-in fails anywhere, check `<address>` in Firebase's Authorized domains (step 7, item 4), the redirect URI (step 7, item 5), `FIREBASE_AUTH_DOMAIN` (step 8), the `handle /__/auth/*` block (step 9), and that the account's email is in `ALLOWED_EMAILS`. If you can sign in but replies fail, check `OPENAI_API_KEY` and that billing is on for your OpenAI account.

## Step 12. Take your first backup

**Where:** server terminal, in the app's folder.

Do this now, so you know backups work before you need one. The same commands are the backup routine for every update.

```bash
cd /opt/skein-harness
```

```bash
sudo install -d -o skein -g skein -m 700 /opt/skein-backups
```

- Stop the app, so the copy is taken from a quiet database.

```bash
sudo systemctl stop skein
```

```bash
sudo -u skein /opt/skein-harness/.venv/bin/python -c "import sqlite3, datetime as d; s=sqlite3.connect('file:/opt/skein-harness/pa_chat.sqlite3?mode=ro', uri=True); t=sqlite3.connect(f'/opt/skein-backups/pa_chat-{d.datetime.now():%Y-%m-%d-%H%M}.sqlite3'); s.backup(t); print(t.execute('pragma integrity_check').fetchone()[0]); t.close(); s.close()"
```

**You should see:** `ok`.

```bash
sudo systemctl start skein
```

```bash
systemctl is-active skein
```

**You should see:** `active`.

**If not:** don't delete anything. Run the backup command again. If it still doesn't print `ok`, start the app and open an issue with the message it printed. Your live database is untouched either way: the backup only reads it.

**Keep a copy off the server.** Every so often, bring the newest backup home:

```bash
sudo ls /opt/skein-backups
```

- Replace `<file>` with the newest name it listed.

```bash
sudo install -m 600 -o $USER /opt/skein-backups/<file> ~/pa_chat-backup.sqlite3
```

- Print the copy's full path. The download box needs it.

```bash
readlink -f ~/pa_chat-backup.sqlite3
```

- In the SSH window, choose **Download file** and paste that path. Then remove the copy from your home folder.

```bash
rm ~/pa_chat-backup.sqlite3
```

## Step 13. Update to a new release

**Where:** Google Cloud console for the snapshot, then the server terminal.

Never update over the running folder. You build the new release next to the old one, carry your data across, and swap, so the old release stays ready as a rollback. Read the release's notes on the Releases page before you start.

1. **Snapshot the disk.** Compute Engine → Snapshots → Create snapshot, of your VM's boot disk. Wait until it shows Ready.
2. **Stop the app and back up**, exactly as in step 12, from the `systemctl stop` through the `ok`. Leave the app stopped.
3. **Get the new release** into a fresh folder, working from `/opt`:

```bash
cd /opt
```

```bash
sudo install -d -o skein -g skein -m 755 /opt/skein-harness.new
```

```bash
sudo -u skein git clone --branch <release> https://github.com/Fractal-Lens/home-pa /opt/skein-harness.new
```

4. **Carry over your data and settings.** First list the database files. There may be one, or up to three with `-wal` and `-shm` on the end. All of them travel together.

```bash
ls -l /opt/skein-harness/pa_chat.sqlite3*
```

```bash
sudo cp -a /opt/skein-harness/pa_chat.sqlite3* /opt/skein-harness.new/
```

```bash
sudo cp -a /opt/skein-harness/.env /opt/skein-harness.new/
```

```bash
sudo cp -a /opt/skein-harness/.venv /opt/skein-harness.new/
```

```bash
ls -l /opt/skein-harness.new/pa_chat.sqlite3*
```

**You should see:** the same files with the same sizes as the first listing.

**If not:** the disk may be full. Nothing has changed yet, so delete the new folder, start the app again, and look at the free space. Once there's room, start again from part 2, so that the new folder gets the newest messages too.

```bash
sudo rm -r /opt/skein-harness.new
```

```bash
sudo systemctl start skein
```

```bash
df -h /
```

5. **Swap.** Replace `<date>` with today's date, like `2027-01-15`. `mv -T` refuses to run if that folder already exists, so a second update on the same day can't land inside the first one's folder. If it refuses, add the time to the date, like `2027-01-15-1430`.

```bash
sudo mv -T /opt/skein-harness /opt/skein-harness.prev-<date>
```

```bash
sudo mv -T /opt/skein-harness.new /opt/skein-harness
```

```bash
sudo -u skein /opt/skein-harness/.venv/bin/pip install --no-cache-dir -e /opt/skein-harness
```

```bash
sudo -u skein /opt/skein-harness/.venv/bin/python -c "import skein; print('ok')"
```

**You should see:** `ok`.

**If not:** see which folders you have. Don't use the roll-back steps until this says so.

```bash
ls -d /opt/skein-harness*
```

- **`/opt/skein-harness` and `/opt/skein-harness.new` are both there:** the swap didn't happen, and nothing has changed. Start part 5 again.
- **`/opt/skein-harness` is missing:** only the first move ran. Run the second move again, then carry on.
- **Only `/opt/skein-harness.new` is missing:** both moves ran, and the install failed. Run the `pip` line again, then the check. If it fails twice, roll back, as below.

6. **Start and check.**

```bash
sudo systemctl start skein
```

```bash
systemctl is-active skein
```

**You should see:** `active`.

```bash
sudo -u skein git -C /opt/skein-harness describe --tags --exact-match
```

**You should see:** `<release>`.

- In the app, send `skein: diagnostic`, then `skein: notes`, then one normal message. Your lists should be intact, and the reply should come back. The cartridge version in the diagnostic changes only when a release changes the cartridge.

**If not:** run part 5's `ls` line first. If `/opt/skein-harness` is missing, part 5's list says what to do. If it's there and `/opt/skein-harness.new` is too, the swap never happened, and this is still the old release. Delete the new folder and start again from part 2:

```bash
sudo rm -r /opt/skein-harness.new
```

Otherwise, roll back, as below.

7. **Clean up** once part 6's checks pass. The backup from part 2 covers the old database copies.

```bash
sudo rm /opt/skein-harness.prev-<date>/pa_chat.sqlite3*
```

Keep the `prev-<date>` folder for a week. Then, if nothing has gone wrong, delete it:

```bash
sudo rm -r /opt/skein-harness.prev-<date>
```

If a release changes the cartridge, it also bumps the cartridge's version. The app refuses to start on a changed cartridge with an old version number, which protects your existing history.

### Roll back if a check fails

1. Stop the app.

```bash
sudo systemctl stop skein
```

2. Copy the live data into the old release, so nothing written since the update is lost. Clear the old release's database files first, so no stale `-wal` file gets mixed in. The backup from part 2 still holds them. `-f` keeps `rm` quiet if part 7 already cleared them.

```bash
sudo rm -f /opt/skein-harness.prev-<date>/pa_chat.sqlite3*
```

```bash
sudo cp -a /opt/skein-harness/pa_chat.sqlite3* /opt/skein-harness.prev-<date>/
```

3. Swap back.

```bash
sudo mv -T /opt/skein-harness /opt/skein-harness.failed-<date>
```

```bash
sudo mv -T /opt/skein-harness.prev-<date> /opt/skein-harness
```

```bash
sudo systemctl start skein
```

4. Run part 6's checks again.

5. The `failed-<date>` folder still holds a copy of your database and your `.env`. Keep it until you know what went wrong, then delete it.

```bash
sudo rm -r /opt/skein-harness.failed-<date>
```

If the release notes say the release changes the database, the old release can't read the new data. In item 2, restore the backup from part 2 in place of the `cp`, with `<file>` the backup's name in `/opt/skein-backups`, and expect to lose anything written since the backup:

```bash
sudo install -o skein -g skein -m 600 /opt/skein-backups/<file> /opt/skein-harness.prev-<date>/pa_chat.sqlite3
```

### Bring your backup to a new server

Use this if the server is gone, or when you move to another one. You need a backup you kept off the server (step 12), and your two secrets from your password manager.

If the old server still runs, take a fresh backup there first. Do step 12 from `systemctl stop` through the `ok`, then its last part, **Keep a copy off the server**. Don't start that app again: anything written there after the backup won't come along.

1. **Set up the new server** with steps 1 to 10, with three differences:
   - In step 6, install the release the old server ran, or a newer one.
   - In step 7, keep the same Firebase project. Do only items 4 and 5, with the new `<address>`. The page in item 3 still shows your `<api-key>` and `<app-id>`.
   - In step 8, don't make a new secret. Use the old `<secret>`, because everyone's history is filed under it.
2. **Upload the backup.** In the SSH window, choose **Upload file** and pick it. It lands in your home folder. `<file>` below is its name.
3. **Put it in place.** Do this only on the new server: it deletes the empty database that step 10 made.

```bash
sudo systemctl stop skein
```

```bash
sudo rm -f /opt/skein-harness/pa_chat.sqlite3*
```

```bash
sudo install -o skein -g skein -m 600 ~/<file> /opt/skein-harness/pa_chat.sqlite3
```

```bash
sudo systemctl start skein
```

```bash
systemctl is-active skein
```

**You should see:** `active`.

**If not:** read the app's reason with step 10's `journalctl` line. Your backup is safe either way: this only made a copy of it.

4. **Check it.** Sign in at the new `<address>` and send `skein: notes`.

**You should see:** your lists, as they were when the backup was made.

**If not:** nothing is lost. If the lists are empty, either `SESSION_SECRET` isn't the old one or this is another Firebase project. Fix `.env` (step 8), restart the app, and check again.

5. **Delete the uploaded copy** from your home folder.

```bash
rm ~/<file>
```

## Step 14. Day-to-day admin

**Where:** server terminal, in the app's folder. Each command needs a session ID from `skein: diagnostic` (step 11).

```bash
cd /opt/skein-harness
```

- **What did it cost?** Tokens and estimated spend per day for the last 7 days. Use `--days 0` for all time.

```bash
sudo -u skein /opt/skein-harness/.venv/bin/python /opt/skein-harness/usage_report.py --db /opt/skein-harness/pa_chat.sqlite3 --session <session-id> --days 7
```

- **Forget something.** First find the turn:

```bash
sudo -u skein /opt/skein-harness/.venv/bin/python /opt/skein-harness/forget.py --db /opt/skein-harness/pa_chat.sqlite3 --session <session-id> --find "some phrase"
```

- Then see what forgetting turn `<n>` would change. This is a dry run and changes nothing.

```bash
sudo -u skein /opt/skein-harness/.venv/bin/python /opt/skein-harness/forget.py --db /opt/skein-harness/pa_chat.sqlite3 --session <session-id> --turn <n>
```

- If the dry run shows what you expect, erase it for real.

```bash
sudo -u skein /opt/skein-harness/.venv/bin/python /opt/skein-harness/forget.py --db /opt/skein-harness/pa_chat.sqlite3 --session <session-id> --turn <n> --yes
```

Backups taken before you forget something still hold it, and so can the `prev-<date>` and `failed-<date>` folders from step 13. Delete the old ones if that matters to you.

- **Change who can sign in.** Edit `ALLOWED_EMAILS`, then restart.

```bash
sudo nano /opt/skein-harness/.env
```

```bash
sudo systemctl restart skein
```

---

## Other models

Today the app talks to OpenAI only. A local model may work if its server speaks OpenAI's Responses API: set `OPENAI_API_BASE` to its address, both `OPENAI_MODEL` and `MODEL_OVERRIDE` to its name, and `OPENAI_API_KEY` to any placeholder if the server doesn't check keys. I haven't tested this, so if you do, open an issue and tell me how it went. To add another provider, see [CONTRIBUTING.md](CONTRIBUTING.md).
