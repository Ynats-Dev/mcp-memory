# MCP Memory — MCP server + web interface

[Français](README.fr.md) · **English**

A central source of context shared between Claude (Claude Desktop, Claude Code),
VS Code (Copilot) and any MCP client on the **local network**, with a web interface.
By default, nothing is exposed to the Internet (claude.ai on the web and on mobile then has no access).
The assistants read the context and keep it up to date themselves through the MCP tools.

| Service | Port | Access |
|---|---|---|
| MCP server (Streamable HTTP) | 8765 | `http://SERVER_IP:8765/mcp` (or `https://mcp.example.com/mcp` behind a reverse proxy): `Authorization: Bearer <MCP_TOKEN>` token, or OAuth (claude.ai connector) |
| Web interface | 8766 | `http://SERVER_IP:8766` (or `https://mcp.example.com`), sign-in page (account created the first time it is opened) |

Below, `SERVER_IP` is the machine on the local network that hosts the containers, and
`mcp.example.com` is the name your reverse proxy may give the service. Replace them with
your own values.

The code, its identifiers and the paths it uses are in French (`vue_ensemble`, `rechercher`,
`/admin/memoire`…); the interface and the text sent to Claude are available in French and English
(see *Language*).

## Preview

Screenshots taken with made-up data (Hélianthe Industries, an imaginary small company). To take them again
after an interface change: `LANGUE=en scripts/captures/captures.sh` (Node.js and Chromium for Playwright, see
the script's header); without `LANGUE=en`, it takes the French ones used by the French README.

| | |
|---|---|
| ![Home: projects, memory health and directives](docs/captures/en/accueil.png) | ![A project's summary sheet, with a reported contradiction](docs/captures/en/document.png) |
| **Home**: projects, things to check, directives | **Document**: Markdown rendering, reported contradiction |
| ![Administration › Health: contradictions and tips](docs/captures/en/sante.png) | ![Editor in side-by-side mode](docs/captures/en/editeur.png) |
| **Health**: contradictions, documents to re-check | **Editor**: text and preview side by side |
| ![⌘K command palette](docs/captures/en/palette.png) | ![Claude › Hooks: ready-made rules](docs/captures/en/hooks.png) |
| **⌘K palette**: go to a project or a document | **Hooks**: rules enforced by Claude Code |

<details>
<summary>Dark theme</summary>

![Home in the dark theme](docs/captures/en/accueil-sombre.png)

</details>

## Interface layout

The sidebar gives access to the documents and to three spaces, each split into tabs
(one address per tab):

| Space | Tabs |
|---|---|
| **Context** | Home and search; tree of projects and sub-projects (project page: Documents · Sub-projects · Summary sheet · Import / Export · Settings) |
| **Claude** (`/claude`) | Directives · Procedures · Hooks (Ready-made rules · My rules · Advanced · Test) |
| **Connections** (`/clients`) | Claude Code · Claude Desktop · claude.ai · Claude project · Token |
| **Administration** (`/admin`) | Memory (Overview · Health · Usage by Claude) · History · Log · Backup · Update (Version · Reference repository · Log) · Account |

The old addresses (`/memoire`, `/historique`, `/mise-a-jour`, `/compte`, `/regles`)
redirect to the matching tabs.

- **Health**: sidebar entry, with the number of issues to fix (red) or of tips; leads to
  **Administration › Memory › Health**. The home page also shows a “To check in the memory” card.
- **Shortcuts**: `/` puts the cursor in the search field; `⌘K` (`Ctrl+K`) opens the command palette
  (documents, projects, pages, actions; `⌘↵` opens in a new tab); `⌘S` saves in the editor.
- **Editor**: Text, Side by side (live preview) and Preview modes; leaving the page with unsaved
  changes asks for confirmation.
- **Theme**: light or dark, following the system setting.
- **Language**: French or English. The interface follows the browser's language; **Administration › Account**
  (or the links on the sign-in page) forces one, remembered in that browser. Without a recognised preference:
  the `LANGUE` language (see *Language*).
- Confirmations, notifications, tooltips and drop-down lists are the application's own, not the browser's.

## Language

The `LANGUE` variable in `.env` (`fr` by default, or `en`) sets:

- the language of the text meant for Claude: the MCP server's instructions, the tool descriptions, the replies and
  warnings (contradictions, documents to re-check);
- the language of the commit messages written by the server (“Update of …”, decision log);
- the default language of the web interface, when the browser asks for neither of the two.

Documents themselves are never translated. After a change: `docker compose up -d`.
Adding a language: an `app/locales/<code>.py` file (`CATALOGUE = {"French text": "translation"}`, modelled on
`en.py`) and its code in `LANGUES` (`app/i18n.py`); `tests/test_i18n.py` reports missing texts.

## How it works

- Each document is a Markdown file (`resume`, `home/network`, `home/nas/procedures`…)
  stored in the `mcp-memory_contexte-data` Docker volume.
- That volume is a **Git** repository: every change (by an LLM or on the web) creates a commit
  with its author. History, diffs and restoring a version are available in the web interface
  and through the MCP tools.
- Both containers share the volume; a file lock serialises writes.
- An open page checks every 10 seconds (when its tab is visible) whether the context has changed and
  then offers to reload; it never reloads on its own.
- **Administration › Log**: errors, warnings, responses taking more than one second and start-ups
  of both services (`<DATA_DIR>/.journal/`, 30 days, outside the Git repository; never any document content).
- Backup: every night (and on demand, **Administration › Backup**), the context's Git repository is pushed to an **empty** remote repository (`GIT_REMOTE`, `GIT_REMOTE_USER`, `GIT_REMOTE_TOKEN`, `SAUVEGARDE_HEURE`). The token goes through an HTTP header, never through `.git/config`. If the container cannot resolve the repository's name (local network DNS): `GIT_REMOTE_HOST` and `GIT_REMOTE_HOST_IP`.

### Projects

A **project** groups the documents about one subject: its identifier is used as a prefix
(`home/nas-server`) and as the scope of the project file for Claude. It is described
by `contexte/<project>/.projet.yml` (title, description) and exists even when empty.
Web interface: create, edit, rename (moves all its documents), delete (if it is
empty), reorder in the sidebar (**Reorder projects** button, then drag and drop); on a document, **Move**
puts it in another project or sub-project. The history follows the document when it is
moved.

### Sub-projects

When a project grows (one document per machine, with its log…), **sub-projects**
split it, on a single level: `home/nas`, described by `contexte/home/nas/.projet.yml`.

- Their documents have `home/nas/<name>` paths; each can have its own
  `home/nas/resume` sheet.
- In a project's index, a sub-project takes up only **one line** (title, description,
  number of documents): `vue_ensemble(projet="home")` stays short, and
  `vue_ensemble(projet="home/nas")` loads only the NAS's sheet and documents.
- `rechercher(projet="home")` includes the sub-projects; `projet="home/nas"` is limited to the NAS.
- A sub-project document requires a declared sub-project (no implicit creation), and the
  same name cannot designate both a document and a sub-project.
- Web interface: **Sub-projects** (or **Settings**) tab of a project's page. The sidebar
  shows the sub-projects under their project; a project's page shows them as cards
  (documents, start-up cost, missing summary sheet). Renaming, deleting (if it is
  empty), importing and exporting work as for a project.
- Reserved names (segments of the interface's addresses): `modifier`, `supprimer`, `importer`, `export`.

Claude can also create a project or a sub-project with the `creer_projet` tool (see
*MCP tools*): it suggests it first, then waits for your approval.

### Global directives

The `directives` document (at the root, without a project) gathers the instructions that apply to
**every** conversation: answer language, Git rules (“never push without approval”,
“commits under my name”), habits to have… The server adds it to its MCP instructions on
every connection: every client (Claude Code, Claude Desktop, claude.ai, VS Code)
receives it without a tool call, and a change applies from the next session.

- Access: **Claude › Directives** (the home page offers to create it if it is missing).
- Keep it short: it is loaded into every conversation. Beyond about 2,000 tokens, only
  a pointer to the document is sent.
- These are instructions, not locks: to **enforce** a rule in Claude Code, see
  *Recommended instructions for Claude* (hooks and settings).

### Procedures

The `procedures` project holds reusable procedures (“Home DNS troubleshooting”,
“Publish a release”…). The **title** of each document is listed in the server's
instructions; Claude reads the procedure (`lire_document`) before carrying out the task it covers.
Create the `procedures` project like any other project, and use explicit titles:
Claude decides whether to open a procedure based on them.

### Contradictions between documents

The server spots machine information that contradicts itself from one document to another:

- names are learned from pairs such as `` `file-server` / `10.20.0.12` `` and from the label of their table row
  (`` | File server | `file-server` / `10.20.0.12` | ``: “File server” designates `file-server`);
- **machine**: the same name followed by two addresses in the same /24 network (“File server 10.20.0.13” elsewhere).
  Addresses in two networks (LAN and VPN) are normal;
- **address**: the same IP declared for two host names. An address followed by a port (`10.20.0.12:8080`)
  designates a service and is not counted.

Contradictions are shown in **Administration › Health**, at the end of `vue_ensemble` (limited to the requested
project), at the top of `lire_document` and `plan_document` for a document concerned, and in the reply of a write
tool that touches it. Archives are not checked. The analysis is only run again when the context changes.

- **Claude asks**: if the conversation relies on the fact in question, it asks a short question quoting
  the values, then fixes the wrong document. It asks only once, and not for a document it only skimmed.
- **This is not an error**: if both values are correct (two separate machines, for example), the button
  of that name in **Health**, or the `ignorer_contradiction` tool, marks it as normal. It is no longer reported,
  in the interface or to Claude, unless another value appears; a new value brings it back.
  Contradictions marked as normal are listed under the section (**Report again** to undo) and stored in
  `contexte/.contradictions-normales.yml`, versioned with everything else.

### Documents to re-check

A document that has been **neither changed nor confirmed** for more than 180 days (`DELAI_VERIFICATION_JOURS`) is
flagged “to re-check”: in **Administration › Health**, on its page (badge), in its line in
`vue_ensemble`, and at the top of `lire_document` and `plan_document`. Claude thus knows when to be wary of a
piece of information before building a diagnosis on it.

- **Claude asks**: if the conversation relies on that document, it asks you to confirm the facts it
  uses (one short question, quoting them), then calls `marquer_verifie` or fixes them.
- **Confirm without changing**: **More › Mark as verified** button on the document's page, or the
  `marquer_verifie` tool. The date is stored in the document's header
  (`verifie`) and creates a version; the content and the modification date do not change.
- A change also counts as a confirmation, even if it only touches one section.
- Not concerned: archives, decision logs (`decisions`) and the global directives.

### Hooks (rules enforced by Claude Code)

The **Claude › Hooks** tab manages rules evaluated **before every action** of Claude Code:
refuse, ask for confirmation, allow without asking, or add an instruction for Claude.
Examples: confirm every `git push`, refuse a commit signed by Claude, remind an instruction
before any write to a `.env`.

- **Simple mode** (default), without any regular expression:
  - **ready-made rules**, switched on with a toggle: never a commit or PR
    signed by Claude, commit messages always in my language (a message in English is refused),
    ask me before every `git push`, block force pushes, ask me
    before deleting files, changing a `.env` or installing packages;
  - a **sentence builder**: “When Claude wants to [push code / run a command
    containing… / change a file whose path contains… / use an MCP tool…]
    then [block it / ask me / allow it / remind it of an instruction]”. The text
    entered is taken as is;
  - your rules, shown as sentences.
- **Advanced mode**: each rule targets a **tool** (regular expression: `Bash`,
  `Write|Edit`, `mcp__.*`), a **field** (command, file path, written text, or the whole
  input) and a **pattern** (regular expression, case-insensitive). **Test** shows what
  the hook would answer for an action, without running anything. A simple rule edited
  here becomes an advanced rule.
- If several rules match, the strictest decision wins (refuse >
  ask > allow).
- A hook only sees the command, not the content of commits already made. “Never push
  to GitHub on Claude's behalf” therefore becomes “Never a commit or PR signed by
  Claude”: what is signed by Claude can no longer be created, so can no longer be pushed.
- Rules are stored in `contexte/.regles.yml` and versioned with everything else
  (history, backup).
- **Installation, once per computer** (**Connections › Claude Code**: the easiest way is to copy from there the
  sentence to give Claude; otherwise, the *Manually: enable the hooks* box): a single
  `PreToolUse` hook of type `mcp_tool`, which calls the server's `controler_action` tool before
  every action. After that, every change in the interface applies immediately, without
  touching the computers.
  1. **Server name**: `claude mcp list`; the name is what comes before the colon
     (`mcp-memory: https://…/mcp (HTTP) - ✔ Connected`). Enter it on the page: the block is
     updated (`server` field).
  2. **Scope**: `claude mcp get <name>` must show `Scope: User config`. Otherwise,
     register it again with `--scope user` (see *Claude Code (global access, a single command)*):
     in other projects, the hook would not find the server and would let everything through.
  3. **Copy the block** and merge it into `~/.claude/settings.json`, next to the existing
     hooks.
  4. **Check**: `/hooks` in Claude Code lists the hook; with the “Ask me before every
     git push” rule enabled, ask Claude to run `echo git push` (harmless): a
     confirmation request must appear.

  The block never changes (`"matcher": "*"`): the server is consulted before every action (one
  network round trip, a few milliseconds on a local network), and any rule added
  applies without copying anything again.
- `onFailure: "continue"` (default): if the server is unreachable, the action goes through the
  normal permission flow. For critical rules, also keep a setting or a
  local hook (see *Enforcing a rule in Claude Code*).
- Hooks only exist in Claude Code; for claude.ai and Claude Desktop, use the
  *Global directives*.

### MCP tools
`vue_ensemble` (call it first), `lister_projets`, `lister_documents`, `plan_document`,
`lire_document`, `rechercher`, `ecrire_document`, `ajouter_au_document`, `remplacer_texte`,
`deplacer_document`, `marquer_verifie`, `ignorer_contradiction`, `enregistrer_decision`, `creer_projet`, `historique`, `lire_version`, and
`controler_action`, reserved for the **Claude › Hooks** hook.
`creer_projet` creates a project, or a sub-project with `parent`. The instructions ask
Claude to suggest it (identifier, title, documents to move into it) and to call the tool
only after your approval. In Claude Code, do not add it to the always-allowed tools: the
permission request then serves as the confirmation.
`lire_version` reads an old version again (identifier given by `historique`) without changing anything.
Renaming and deleting a project, deleting a document, restoring a version:
web interface only.

**Saving tokens.** Long documents are not returned in full:
- the index (`vue_ensemble`, can be filtered by `projet`) shows the estimated size of each document;
- `plan_document` gives the numbered table of contents, with the size of each section;
- `lire_document(chemin, section="2.3")` (or a title, even partial) returns only that
  section. Without `section`, a document of more than about 4,000 tokens returns its outline, unless
  `complet=true`;
- `rechercher` (can be filtered by `projet`) sorts by relevance and gives the useful sections, with their size;
  titles count as much as the text, a term only matches a whole word (“nas” does not find
  “dynasty”), simple plurals are ignored, and if no document contains
  all the words, those containing at least half of them are offered as partial results;
- `remplacer_texte` accepts a `remplacements` list: several fixes to one document in a single
  version, all applied or none;
- `enregistrer_decision` writes to `<project>/decisions` if `projet` is given, otherwise to `decisions`;
- `ajouter_au_document(…, section=…)` inserts at the end of a section without reading the document again;
- each project has a `<project>/resume` sheet (~500 tokens, kept up to date by Claude), shown
  at the top of `vue_ensemble(projet=…)`;
- a sub-project takes up only one line in its project's index: its content is only loaded
  with `vue_ensemble(projet="project/sub-project")`;
- the instructions ask to fix information in place rather than piling up
  dated sections (the Git history keeps the old state);
- a document with the `archive` tag (log of a set-up, old state) is flagged
  in the index and excluded from `rechercher`, unless `archives=true`;
- short tool descriptions, without duplicated structured output (≈ 2,000 tokens for the 17 tools).

Resources: `contexte://index`, `contexte://doc/{nom}`, `contexte://doc/{categorie}/{nom}`,
`contexte://doc/{categorie}/{sous_projet}/{nom}`.
Prompt: `charger_contexte`.

## Installation

Requirements: a Linux machine on the local network with Docker and Docker Compose.

```bash
sudo git clone https://github.com/Ynats-Dev/mcp-memory.git /opt/mcp-memory
sudo chown -R "$USER" /opt/mcp-memory
cd /opt/mcp-memory

# Free ports? (no output expected)
sudo ss -ltnp | grep -E ':(8765|8766)\b'

# Secrets
cp .env.example .env
sed -i "s/^MCP_TOKEN=.*/MCP_TOKEN=$(openssl rand -hex 32)/" .env
sed -i "s/^LANGUE=.*/LANGUE=en/" .env    # English for Claude and by default in the interface
chmod 600 .env
cat .env          # note MCP_TOKEN (store it in a password manager)

# Build and start
docker compose up -d --build
docker compose ps                     # both services must be “healthy” after ~1 min
curl -s http://127.0.0.1:8765/sante   # → ok
curl -s -o /dev/null -w "%{http_code}\n" -X POST http://127.0.0.1:8765/mcp   # → 401 (token required)
```

If the UFW firewall is active, only open the ports to the local network (adapt the range):

```bash
sudo ufw status
sudo ufw allow from 192.168.1.0/24 to any port 8765,8766 proto tcp
```

Behind a reverse proxy, set its IP address in `.env` (`PROXIES_CONFIANCE=192.168.1.10`, several
separated by commas): the client's address is then taken from its `X-Forwarded-For` header, and the
lockout after 5 wrong passwords applies per client. Without it, every client seen through the proxy
shares the proxy's address.

Updating the code: `git pull && docker compose up -d --build` (the volume's data is not
touched), or **Administration › Update** in the interface (see below).

## Accessing the web interface

The first time it is opened, the interface asks you to **create the account** (username + password,
at least 10 characters) with an **installation token**, so that nobody else on the network can take a fresh
installation. The token is written to the container log, as an address to open:

```bash
docker compose logs web | grep installation   # → /installation?jeton=… to add after the interface address
```

It is drawn when the page is first shown, lives in memory only (a restart draws a new one) and expires once the
account exists. Open the interface right after the first deployment. After that, sign-in page
(“Stay signed in” = 30 days, otherwise 12 h; 5 failures = 5 minutes locked out). The password
is stored hashed (PBKDF2) in `/data/.web/compte.json`, outside the context's Git repository.
**Administration › Account** (or the avatar at the bottom of the sidebar): change the password (signs out the other
browsers), choose the interface language, or sign out.

Forgotten password:
```bash
cd /opt/mcp-memory && docker compose exec web python -m app.compte reinitialiser
# then open the interface: it asks to create the account again, with the token from
# docker compose logs web (documents untouched)
```

## Administration › Memory (indicators)

- **By project**: start-up cost of a conversation (summary sheet + index; a sub-project counts as one line), volume of active documents and archives (sub-projects included), summary sheet, last change.
- **Health**: contradictions between documents and documents to re-check (see above), missing summary sheet
  (“to fix” for a project, a tip for a sub-project) or one that is too long, long document without headings, section of more than ~3k tokens, drift into a log (“🆕”, dated headings, checked tasks), references to missing documents. In documents, a quoted `project/document` or `project/sub-project/document` path becomes a link (struck through if it does not exist); a quoted sub-project (`project/sub-project`) leads to its page.
- **Usage by Claude**: every MCP tool call is logged in `<DATA_DIR>/.usage/YYYY-MM.jsonl` (tool, path, section, query, size of the reply, duration; never any content; 12 months). The page shows the tokens served per day and per project, the most read documents, those read in full, searches with no results and writes by author.
- **Backup** and `.zip` **export** (everything, or a project or sub-project from its page).

**Safeguard against secrets**: any write (MCP, interface, import) containing a private key, a token (JWT, GitHub, AWS, `sk-…`, Bearer), a password in a connection URL or a `…PASSWORD=`, `…TOKEN=`, `…SECRET=` assignment with a real value is refused. Placeholder values (`<secret>`, `***`, `${…}`, paths) go through; a secret already present does not block later changes. In the interface, a checkbox lets you save anyway (false positive).

**Search** ignores accents, case and typographic apostrophes.

## Updating the application (button)

**Administration › Update**: the Version tab shows the running version, the new commits of the reference
repository (a dot shows there are some) and updates in one click (fetching the reference
repository, then `docker compose up -d --build`, so one or two minutes of downtime; the documents are not
touched).

The interface has no access to Docker or to the repository. It drops a request in `.maj/`, mounted
in the web container, and a systemd service **on the host** carries it out (`scripts/maj-hote.sh`).
It also checks for new commits every 6 h. Installation, once:

```bash
cd /opt/mcp-memory && git pull && docker compose up -d
sudo scripts/installer-maj.sh            # --retirer to uninstall
```

The service runs as the repository's owner (who must be in the `docker` group), otherwise
as root. If there is a problem: `systemctl status mcp-memory-maj.path`, `.maj/derniere.log`.
An update is refused if the folder contains local changes.

A **notification** is shown on every page when an update is available: **Update** starts it
(after confirmation) and follows its progress, **Later** hides it in that browser until the next
new commit. In special cases (repository changed, different history, local changes, last failure),
it only links to the page. While the interface is open, new commits are checked for if the last
check is more than 30 minutes old (otherwise every 6 h).

**Reference repository.** By default, updates come from
`https://github.com/Ynats-Dev/mcp-memory.git` (`master` branch). The **Reference
repository** tab of the Update page lets you set another repository (a fork, an internal
mirror) and its branch, and **Back to the default repository** restores it in one click.

- The setting is written to `.maj/depot` (`url=…`, `branche=…`), read again and validated by the
  host service. The host follows that repository with a dedicated remote, `reference`: the folder's
  `origin` remote is never changed.
- Accepted addresses: `https://…`, `ssh://…` or `git@host:path`, without credentials. For a
  private repository, set up access on the host (SSH key or Git credential manager of
  the service's user).
- Only repositories allowed **on the server** are accepted: the default one and the
  addresses in the `depots-autorises` file of the installation folder (one per line, `#` for a
  comment). The container cannot reach this file, so a web session cannot have the code of an
  arbitrary repository built and run on the host. To add one:
  `echo "https://git.example.lan/mcp-memory.git" >> /opt/mcp-memory/depots-autorises`. The file
  is created by the host service's first run, with the already configured repository if any.
- Saving only starts a check; nothing is installed until “Update”.
  The chosen repository's code is built and run on the server.
- If the chosen repository's history is unrelated to the installed version (folder cloned
  from another repository), the update aligns the folder with the reference
  (`git reset --hard`) instead of a simple fast-forward. Untracked files (`.env`,
  `.maj/`, `sauvegardes/`) are kept, and the previous commit is noted in the log
  so you can go back if needed (`git reset --hard <commit>`).

## Connecting the clients

The **Connections** space of the web interface lets you (**Token** tab) store the token
(`MCP_TOKEN`) **in the browser** (localStorage, never on the server), check it
against the MCP server, and copy ready-filled Claude Desktop /
Claude Code configurations.

### Claude Code: the easiest way

Open Claude Code on the computer and ask it:

```text
Install MCP Memory on this computer by following https://mcp.example.com/claude-code/installation
```

At that address, the server publishes (without authentication: it contains no secret) a
procedure written for Claude. Claude registers the server, asking you for the token, installs
the global rules hook (**Claude › Hooks**), adds two local safety nets (`verif-mcp.sh` warns Claude
when the server is unreachable; `garde-git.sh` enforces the Git rules even when the server is down
and shows the details of each push — repository, branches, commits sent — in the
confirmation request),
sets up attribution and `git push` confirmation, then checks everything. The **Connections ›
Claude Code** tab shows this sentence with the right address if `MCP_PUBLIC_URL` is set.
The procedure itself is written in French; Claude follows it whatever the language of the conversation.

### Claude Code (global access, a single command)

```bash
claude mcp add --transport http --scope user mcp-memory https://mcp.example.com/mcp \
  --header "Authorization: Bearer YOUR_MCP_TOKEN"
claude mcp list        # mcp-memory must show as “connected”
```

### VS Code / GitHub Copilot Chat

- For one project: copy `clients/vscode-mcp.json` to `.vscode/mcp.json` and put your address in it.
- For every project: command palette → **MCP: Open User Configuration**, then paste the same content.

VS Code asks for the token on first start and stores it encrypted.
In Copilot Chat, switch to **Agent** mode so the tools are offered.

### Claude Desktop

Claude Desktop only launches local (stdio) servers; the `mcp-remote` bridge
(Node.js required) relays to the HTTP server. Merge
`clients/claude_desktop_config.json` into Claude Desktop's configuration file
(macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`), replace
the address and `COLLER_ICI_LE_MCP_TOKEN`, then quit and restart Claude Desktop.

### Browser

`http://SERVER_IP:8766` (or your reverse proxy's address) from any
computer on the local network or the VPN.

### Option: claude.ai connector (requires Internet exposure)

By default, `OAUTH_PASSWORD` is empty in `.env`: OAuth is disabled and the server stays
local. The procedure below is only useful if you decide to expose the server.

claude.ai reaches the server **from the Internet** (Anthropic's servers) and authenticates with
OAuth: the MCP server ships its own OAuth server, protected by `OAUTH_PASSWORD`.

1. **Server**: set `MCP_PUBLIC_URL` and `OAUTH_PASSWORD` in `.env`
   (`openssl rand -base64 18`), then `docker compose up -d --build`.
2. **HTTPS reverse proxy**: only make the MCP endpoint and the OAuth flow public,
   the web interface staying restricted to the local network. Apache example:
   [deploy/apache-mcp.conf](deploy/apache-mcp.conf). Port 443 must be forwarded to the
   reverse proxy by your router. Check from outside (4G, for example):
   `curl -s https://mcp.example.com/.well-known/oauth-authorization-server` → JSON,
   and `https://mcp.example.com/` → refused.
3. **claude.ai** → Settings → Connectors → *Add custom connector*:
   name `MCP Memory`, URL `https://mcp.example.com/mcp`, advanced settings empty →
   *Connect* → “Allow access” page → password `OAUTH_PASSWORD`.
   The connector is then available on the web, on mobile and in Claude Desktop.

Security: only claude.ai / claude.com (and `localhost`) redirect addresses are
accepted at registration; 5 wrong passwords from one address lock it out for 15 min, and 20 from
all addresses lock the page for everyone (behind a reverse proxy, set `PROXIES_CONFIANCE`); tokens
(1 h, renewed automatically, at most 90 days without use) are stored hashed in
`/data/.oauth/`, outside the Git history. To revoke all claude.ai access:
`docker compose exec mcp rm /data/.oauth/etat.json && docker compose restart mcp`.

### Claude project: replacing the context files with the server

Requirement: Claude Desktop connected to the server (*Claude Desktop* section above).
Without the claude.ai connector, the generated file only works in Claude Desktop on the
local network; on the web or on mobile, Claude will report that the tools are unavailable.

1. Import the project's files into the server (see *Importing* below), for example
   into the `home` project.
2. Web interface → **Connections › Claude project** (or a project's **Import / Export** tab; not
   on a sub-project): project name + category → *Download* the
   `mcp-memory-<category>.md` file. It tells Claude which connector to use, the project's
   documents, and asks it to keep the context up to date without being asked (untick the box
   so that it suggests changes instead of applying them).
3. In the claude.ai project: **Context → Add** this file, then remove the old ones.
4. In a conversation of the project (Claude Desktop), check that the `mcp-memory` tools
   are offered (tools icon / “+” menu).

### Importing existing files

**From the interface**: drop several `.md` files onto the page of a project or a
sub-project (or click the drop zone). Same naming rules as the script; existing documents are
skipped, unless “replace existing documents” is ticked.

**From the command line**: copy the files downloaded from claude.ai into `import/`
(folder ignored by Git) on the server, then:

```bash
./scripts/import.sh home --essai   # preview: name of each document, duplicates
./scripts/import.sh home           # import (one commit per file)
rm -r import/                      # do not leave the copies lying around
```

`nas server_0145.md` becomes `home/nas-server` (claude.ai's time suffix
is removed). If two files give the same document, the import stops: keep only one.

## Recommended instructions for Claude

The server already sends its own instructions to MCP clients (read little, update in the
right place), followed by your *Global directives*. General rules (language, Git…) belong
in the `directives` document: they then apply to every client. These
instructions do not guarantee, however, that Claude **remembers** to consult the server: faced with
a short question (“some site is down”), it tends to answer with
generic hypotheses without reading your documentation. To avoid that, add an
explicit instruction to your personal instructions:

- **Claude Code**: `~/.claude/CLAUDE.md` (every project) or `CLAUDE.md` at the root of a repository;
- **claude.ai project / Claude Desktop**: the project's instructions;
- **VS Code / Copilot**: `.github/copilot-instructions.md`.

Name precise **trigger subjects** (your machines, services, domains) rather than a
vague phrase. Template to adapt:

```markdown
## Mandatory use of the mcp-memory MCP server

Triggers: any question or outage about <my subjects: network, DNS, NAS,
home automation, servers, *.mydomain.com domains…>.

Procedure, BEFORE any diagnosis or answer:
1. Load the server's tools if they are deferred (Claude Code: a single
   ToolSearch call `select:mcp__mcp-memory__vue_ensemble,mcp__mcp-memory__rechercher,mcp__mcp-memory__lire_document`).
2. Call `vue_ensemble` (with `projet` if the subject is known) to find the relevant documents.
3. Run `rechercher` with the subject's keywords (host name, service, symptom).
4. Read the documents found with `lire_document`, starting with the status
   sheets (not the archives, unless needed).
5. Only then, diagnose. Do not offer a generic hypothesis before
   having read the documentation.

Facts not to rediscover:
- <one or two recurring pitfalls specific to your setup>

After an incident is resolved: offer to add the cause and the fix
(one line) to the server's relevant document.
```

The name `mcp__mcp-memory__…` assumes the server is registered under the name `mcp-memory`;
adapt it if you named it differently. Keep the “Facts not to rediscover” list
short: details belong in the server's documents, which remain the source of truth.

### Enforcing a rule in Claude Code (settings and hooks)

A directive remains an instruction: Claude can forget it. In Claude Code, critical
rules are enforced through the settings (`~/.claude/settings.json`, to merge with the existing file):

```json
{
  "language": "english",
  "attribution": { "commit": "", "pr": "", "sessionUrl": false },
  "permissions": { "ask": ["Bash(git push *)", "Bash(git push)"] }
}
```

- `language`: language of the answers;
- empty `attribution`: Claude Code no longer adds “Co-Authored-By: Claude” or “Generated
  with Claude Code” to commits and PRs;
- `permissions.ask`: every `git push` asks for confirmation, even if it appears elsewhere in
  the `allow` list (remove it from there while you are at it).

To go further, the **Claude › Hooks** tab of the interface manages rules evaluated by the
server before every action (see *Hooks*). A local hook (`PreToolUse` on `Bash`, a script on
the computer) remains useful as a safety net for critical rules: it applies even when the server
is unreachable. These mechanisms only concern Claude Code: for the other clients,
only the directives apply.

## Backup and restore

On the server, in `/opt/mcp-memory`:

```bash
./scripts/sauvegarde.sh
# → sauvegardes/contexte-YYYYMMDD-HHMMSS.tgz     (whole volume)
#   sauvegardes/contexte-YYYYMMDD-HHMMSS.bundle  (Git history, clonable)

./scripts/restauration.sh sauvegardes/contexte-YYYYMMDD-HHMMSS.tgz
# first makes a safety backup, stops the services, restores, restarts
```

In addition to the built-in nightly Git backup, a full backup of the volume every night
at 3 am (`crontab -e`):

```cron
0 3 * * * cd /opt/mcp-memory && ./scripts/sauvegarde.sh >> sauvegardes/cron.log 2>&1
```

Then copy `sauvegardes/` to another machine (NAS, network mount, `rsync`) to
have it off the server.

Starting again from an empty context (deletes **all documents and their history**, keeps the
configuration; automatic backup first):

```bash
./scripts/reinitialiser.sh     # asks you to type EFFACER
```

Reading a bundle without restoring anything: `git clone contexte-....bundle contexte-lu`.

Undoing a single change: web interface → document → *Versions*
→ open the version → **Restore this version**.

## Security

- The MCP server refuses any request without the right token (401); the web interface requires
  a session (sign-in page, signed HttpOnly cookie) and refuses submissions coming from another site (CSRF protection).
- Ports 8765/8766 carry plain HTTP: never publish them directly on the Internet.
  Access from outside: VPN, or an HTTPS reverse proxy limited to the MCP endpoint (claude.ai connector option).
- OAuth disabled (`OAUTH_PASSWORD` empty): only `MCP_TOKEN` gives access to the MCP server.
- HTML entered in documents is shown as text, never run.

## Dependencies and tests

- `requirements.in`: direct dependencies; `requirements.txt`: every version, pinned (Python 3.13). The code
  relies on the MCP SDK 2.x (`MCPServer`) and on two of its internal parts (`_lowlevel_server` for the
  instructions read again at each connection, `_tool_manager` to lighten the tool schemas): do not update it
  without running the tests (`tests/test_mcp.py` covers them, HTTP transport included).
- Each version comes with the SHA-256 hashes of its files on PyPI, and the base image is pinned by its digest
  (`FROM python:3.13-slim@sha256:…`): the build fails if a package or the image was modified or substituted.
  Trade-off: the base image no longer picks up Debian security fixes on its own; run
  `python3 scripts/figer_versions.py image` from time to time (and at each version update).
- Updating the versions, in a fresh Python 3.13 environment: `pip install -r requirements.in`, then
  copy `pip freeze` into `requirements.txt` (and the pytest versions into `requirements-dev.txt`), then
  `python3 scripts/figer_versions.py` (hashes + image digest), then run the tests.
- Running the tests (throwaway data, no access to the real context), with the same Python as the Docker image
  (3.13, also given by `.python-version`; on macOS: `brew install python@3.13`):

```bash
python3.13 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
