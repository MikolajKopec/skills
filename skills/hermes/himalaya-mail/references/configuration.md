# himalaya 3.x account configuration

File: `~/.config/himalaya/config.toml` (also read: `$XDG_CONFIG_HOME/himalaya/config.toml`, `~/.himalayarc`; override with `-c <path>`, repeat `-c` to merge files). There is no setup wizard in 3.x: one `[accounts.<name>]` table per account. Full list of keys: `config.sample.toml` in the pimalaya/himalaya repo.

Install: macOS `brew install himalaya`; Linux without sudo `curl -sSL https://raw.githubusercontent.com/pimalaya/himalaya/master/install.sh | PREFIX=~/.local sh` (then log in again so `~/.local/bin` is on PATH). `himalaya --version` must say v3.x.

Never put the password in the file (`password.raw`). Use `password.command`, which prints the password.

## Read-only agent mailbox (IMAP, no SMTP)

```toml
[accounts.agent]
default = true
email = "agent@example.com"
display-name = "Agent"

imap.server = "imaps://imap.example.com:993"   # implicit TLS; "imap://host:143" + imap.starttls = true for STARTTLS
imap.sasl.plain.username = "agent@example.com"
imap.sasl.plain.password.command = "cat ~/.config/himalaya/.password"

# No smtp.* keys: himalaya cannot send from this account.
```

Password file:

```bash
mkdir -p ~/.config/himalaya
printf '%s' 'THE-PASSWORD' > ~/.config/himalaya/.password   # type it yourself, do not let the agent see it
chmod 600 ~/.config/himalaya/.password ~/.config/himalaya/config.toml
himalaya account check
```

Other password sources (any command that prints the password works):

```toml
imap.sasl.plain.password.command = "security find-generic-password -s himalaya-agent -a agent@example.com -w"   # macOS Keychain
imap.sasl.plain.password.command = "secret-tool lookup service himalaya account agent"                          # Linux libsecret
imap.sasl.plain.password.command = "pass show email/agent"                                                       # pass
```

The macOS Keychain and libsecret need an unlocked desktop session. Over SSH, in launchd/systemd services and in cron they usually fail ("User interaction is not allowed"), so a background agent should use the `chmod 600` file or a headless secret manager.

## Providers

| Provider | imap.server | Login | Notes |
|---|---|---|---|
| Gmail / Google Workspace | `imaps://imap.gmail.com:993` | full address | app password (needs 2-step verification); system folders under `[Gmail]/`, alias them (below) |
| Hostinger | `imaps://imap.hostinger.com:993` | full address | folders under `INBOX.` (`INBOX.Drafts`, `INBOX.Sent`) |
| iCloud | `imaps://imap.mail.me.com:993` | name before `@icloud.com` | app-specific password |
| Fastmail | `imaps://imap.fastmail.com` | full address | app password |
| Microsoft 365 / Outlook.com | `imaps://outlook.office365.com:993` | full address | passwords refused: `imap.sasl.xoauth2.username` + `imap.sasl.xoauth2.token.command` (OAuth2 token, e.g. from the `ortie` tool) |
| Proton | Proton Bridge local IMAP | Bridge user | Bridge password, plus `tls.cert` with the Bridge certificate |
| Other (cPanel, OVH, home.pl, ...) | `imaps://<imap host>:993` | usually full address | check the provider's IMAP settings page |

## Folder aliases

Roles (`inbox`, `sent`, `drafts`, `trash`, `junk`) are detected from the server (RFC 6154). When detection fails, or to name your own folders, add aliases to the account:

```toml
mailbox.alias.sent = "[Gmail]/Sent Mail"
mailbox.alias.drafts = "[Gmail]/Drafts"
mailbox.alias.trash = "[Gmail]/Trash"
mailbox.alias.clients = "INBOX.Clients"     # then: himalaya envelope list -m clients
```

Use `mailbox.alias.X` (3.x). The 1.x forms `folder.aliases.X` and `folder.alias.X` are ignored.

## Several accounts

Add more `[accounts.<name>]` tables; exactly one has `default = true`. Pick another with `himalaya -a <name> ...`. Check all with `himalaya account list` and `himalaya -a <name> account check`.

## If the agent must send (not recommended)

```toml
smtp.server = "smtps://smtp.example.com:465"     # or "smtp://host:587" + smtp.starttls = true
smtp.sasl.plain.username = "agent@example.com"
smtp.sasl.plain.password.command = "cat ~/.config/himalaya/.password"
```

The himalaya-mail skill still never sends: it only writes drafts.
