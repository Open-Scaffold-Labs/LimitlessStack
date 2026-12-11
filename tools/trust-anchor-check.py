#!/usr/bin/env python3.11
"""
trust-anchor-check.py — Loop 6 of the Limitless Stack: the TRUST-ANCHOR REALITY
INSPECTOR.

The CLAUDE.md files are the stack's trust anchors — every Claude session reads
them as ground truth. When they drift from reality (a migration table row whose
file was renamed; a doc that points at a file that moved; a notebook id that no
longer routes), the drift propagates as confidently-stated wrong facts. That is
the #12 / #14 / #33 failure class the wiki CLAUDE.md keeps re-learning by hand.

This mechanizes the checkable part of the end-of-session "refresh the trust
anchors" step. Three checks:

  A. Hub CLAUDE.md migration table  <->  migrations/*.sql files, compared by FULL
     FILENAME (not just the number) so a row whose file was renamed is caught.
     NOTE: this verifies table<->file PARITY. It does NOT (cannot, from here)
     verify a migration was actually APPLIED to prod — that needs DB reach.
  B. Backtick file-path claims that are SELF-REFERENTIAL to the repo (under a
     per-repo prefix allowlist) exist on disk.
  C. NotebookLM ids the vault CLAUDE.md presents as notebooks exist in the real
     routing config.

DESIGN PRINCIPLE: be CONSERVATIVE about false positives (a noisy check trains
humans to ignore the preflight — the cry-wolf failure Loop 5's audit hammered),
AND honest about false silence (a check that couldn't run must SAY so, never
report a green it didn't earn). Anything unverifiable (repo not cloned, config
unreadable) is emitted as an explicit SKIP, not a silent pass.

OUTPUT (stdout), one item per line:
    SKIP: <reason>            a dimension that could not be verified
    <message>\t<fix hint>    a drift finding (TAB-separated)
Exit code:
    0 = no DRIFT findings (there may still be SKIP lines)
    1 = at least one drift finding
    2 = the checker itself errored (message on stderr)

The preflight renders SKIP lines as a note and drift lines as warn()s; its green
line names only the dimensions that actually ran.
"""

import os
import re
import sys
import glob

# Repo roots are DISCOVERED, not hardcoded (2026-08-24).
#
# These were absolute Mac paths, which made the whole checker inert anywhere
# else — and "anywhere else" includes every Cowork session, where these exact
# two repos are mounted under different paths. Measured: from that environment
# it skipped 8 of 8 checks and exited 0, while the files it wanted were all
# present a few directories away. The aggregate floor at the bottom of this
# file now catches that honestly, but Matt's point stands: a checker whose only
# possible answer in an environment is "I couldn't check" is not a fixed
# checker, it is a polite failure. So: find the repos instead of assuming them.
#
# VAULT comes from this file's own location (tools/ lives directly under it).
# The Hub is probed through candidates covering BOTH layouts — on the Mac it is
# a sibling of the vault's PARENT ("Claude code antigravity/obsidian " sits one
# level deeper than the home dir); under the sandbox mount both repos are
# siblings. $HUB_REPO overrides everything, for any layout neither covers.
VAULT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _find_hub():
    candidates = [os.environ.get("HUB_REPO")]
    candidates.append(os.path.join(os.path.dirname(VAULT), "limitless-stack-hub"))
    candidates.append(os.path.join(os.path.dirname(os.path.dirname(VAULT)),
                                   "limitless-stack-hub"))
    candidates.append(os.path.expanduser("~/limitless-stack-hub"))
    for cand in candidates:
        if cand and os.path.isfile(os.path.join(cand, "CLAUDE.md")):
            return cand
    # Nothing found: return the Mac default so the SKIP text still names the
    # place a reader should look, rather than an empty string.
    return os.path.expanduser("~/limitless-stack-hub")


HUB = _find_hub()


def _home_store_present(raw):
    """Is the STORE a `~`-relative claim lives in present on THIS machine?

    Gates home-relative path claims. The test is the store root — the first two
    components after `~` (e.g. `~/.claude/skills`) — not the file itself:
      * store root present, file missing  -> real drift, report it (unchanged
        behaviour on Matt's Mac, where ~/.claude/skills holds 123 skills)
      * store root absent                 -> this machine simply has no such
        store; nothing about the claim is checkable here, so SKIP

    Needed because the repo roots became discoverable on 2026-08-24, which is
    the fix that let this checker finally run in the Cowork sandbox — where it
    promptly reported `~/.claude/skills/roll-call/SKILL.md` as missing. That
    path is correct on the Mac; the sandbox just has no ~/.claude/skills at all
    (verified: ABSENT there, EXISTS on the Mac). Reporting it is cry-wolf, which
    this file is explicitly designed never to do.

    A first attempt gated on "does the vault sit inside $HOME" — that was wrong
    and measured so: the sandbox's HOME is /sessions/<id> and the vault mounts
    UNDER it, so the guard evaluated True and never fired.
    """
    parts = [p for p in raw.lstrip("~").split("/") if p]
    if not parts:
        return True
    return os.path.isdir(os.path.expanduser(os.path.join("~", *parts[:2])))

VAULT_CLAUDE = os.path.join(VAULT, "CLAUDE.md")
HUB_CLAUDE   = os.path.join(HUB, "CLAUDE.md")

findings = []   # (message, fix)
skips    = []   # reason strings — dimensions that could not be verified


def add(message, fix):
    findings.append((message, fix))


def note_skip(reason):
    skips.append(reason)


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


# -- Check A -- Hub migration table  <->  migrations/*.sql, by FULL FILENAME ----
_MIG_FILE = re.compile(r"^(\d{3,4}[_-][A-Za-z0-9_.-]+\.sql)$", re.I)
_MIG_ROW  = re.compile(r"^\|\s*`?(\d{3,4}[_-][A-Za-z0-9_.-]+\.sql)`?", re.I | re.M)


def check_hub_migrations():
    if not os.path.isdir(os.path.join(HUB, ".git")):
        note_skip(f"migration table: Hub repo not cloned at {HUB} (clone it to verify)")
        return
    mig_dir = os.path.join(HUB, "migrations")
    if not os.path.isdir(mig_dir):
        note_skip(f"migration table: {mig_dir} not found")
        return
    if not os.path.exists(HUB_CLAUDE):
        note_skip(f"migration table: {HUB_CLAUDE} not readable")
        return
    files = {os.path.basename(f) for f in glob.glob(os.path.join(mig_dir, "*.sql"))
             if _MIG_FILE.match(os.path.basename(f))}
    claimed = set(_MIG_ROW.findall(_read(HUB_CLAUDE)))
    for name in sorted(files - claimed):
        add(f"Hub migration file {name} exists but is NOT in the CLAUDE.md migration table",
            f"add/repair its row in {HUB}/CLAUDE.md (the #33 'code shipped, doc says pending' class)")
    for name in sorted(claimed - files):
        add(f"Hub CLAUDE.md migration table lists {name} but no such file exists in migrations/",
            f"correct the row in {HUB}/CLAUDE.md (renamed file?), or restore the migration")


def check_readme_migrations():
    """A2. Same parity check against README.md — the fresh-clone entry point.

    Added 2026-08-23: the CLAUDE.md table was correct and passed, while README's
    stopped at 011 with 15 files on disk. Check A only ever read one file, so a
    green there said nothing about the document a new reader opens first.
    """
    mig_dir = os.path.join(HUB, "migrations")
    if not os.path.isdir(mig_dir):
        note_skip("README migration table: migrations/ not found")
        return
    if not os.path.exists(HUB_README):
        note_skip(f"README migration table: {HUB_README} not readable")
        return
    txt = _read(HUB_README)
    claimed = set(_MIG_ROW.findall(txt))
    if not claimed:
        note_skip("README migration table: no table rows parsed — nothing to compare "
                  "(coverage floor: not reporting a green on an empty set)")
        return
    files = {os.path.basename(f) for f in glob.glob(os.path.join(mig_dir, "*.sql"))
             if _MIG_FILE.match(os.path.basename(f))}
    for name in sorted(files - claimed):
        add(f"migration {name} exists but is NOT in the README migration table",
            f"add its row to {HUB}/README.md (CLAUDE.md's table is checked separately "
            f"and can be correct while this one rots)")
    for name in sorted(claimed - files):
        add(f"README migration table lists {name} but no such file exists",
            f"correct the row in {HUB}/README.md")


# -- Check B -- self-referential backtick file-path claims exist --------------
_PATH_RE = re.compile(
    r"`([~A-Za-z0-9_.][~A-Za-z0-9_./-]*/[A-Za-z0-9_./-]+\.(?:js|ts|tsx|sql|md|json|sh|py|yml|yaml))`"
)
# Substrings that mark a path as illustrative/template/cross-repo — never checked.
_SKIP_PATH = ("*", "{", "}", "<", ">", "YYYY", "MM-DD", "0NN", "/NN_", "jane-doe",
              "docs/migrations/")  # docs/migrations/* is an OpenFirehouse-repo path, not Hub-local


def check_paths(claude_path, repo_root, label, prefixes):
    if not os.path.exists(claude_path):
        note_skip(f"{label} file-path claims: {claude_path} not readable")
        return
    txt = _read(claude_path)
    seen = set()
    for raw in _PATH_RE.findall(txt):
        if raw in seen:
            continue
        seen.add(raw)
        if any(tok in raw for tok in _SKIP_PATH):
            continue
        if not any(raw.startswith(pfx) for pfx in prefixes):
            continue  # not a self-referential path we can authoritatively check
        # A `~`-relative claim is only checkable on the machine that OWNS that
        # home directory. Once the repo roots became discoverable (2026-08-24)
        # this checker started running in the Cowork sandbox, where the vault is
        # mounted but ~/.claude/skills does not exist — and it immediately
        # reported `~/.claude/skills/roll-call/SKILL.md` as missing. That path is
        # correct on Matt's Mac. Reporting it is cry-wolf, which this file is
        # explicitly designed never to do, so it becomes an honest SKIP instead.
        if raw.startswith("~") and not _home_store_present(raw):
            note_skip(f"{label} file-path claims: `{raw}` — that store does not exist "
                      f"on this machine, so the claim is not checkable here")
            continue
        p = os.path.expanduser(raw) if raw[0] in "~/" else os.path.join(repo_root, raw)
        if not os.path.exists(p):
            add(f"{label} CLAUDE.md references `{raw}` but that file does not exist on disk",
                f"fix the path in {claude_path}, or restore/rename the file it points to")


# -- Check C -- vault CLAUDE.md notebook ids exist in the routing config -------
def check_notebook_ids():
    if not os.path.exists(VAULT_CLAUDE):
        note_skip(f"notebook ids: {VAULT_CLAUDE} not readable")
        return
    config_ids = set()
    for cf in (os.path.join(VAULT, ".limitless-project.py"),
               os.path.join(VAULT, "tools", "notebooklm-wiki-refresh.py")):
        if os.path.exists(cf):
            t = _read(cf)
            config_ids |= set(re.findall(r"\b([0-9a-f]{8})\b", t))
            config_ids |= {u[:8] for u in re.findall(r"\b[0-9a-f]{8}-[0-9a-f-]{20,}", t)}
    if not config_ids:
        note_skip("notebook ids: routing config (.limitless-project.py / notebooklm-wiki-refresh.py) not readable")
        return
    txt = _read(VAULT_CLAUDE)
    checked = set()
    # Conservative: only a BACKTICK-WRAPPED 8-hex, with "notebook" in the 40 chars
    # before it, and no git-sha context word ("commit"/"sha"/"build") in the 15
    # chars before — so a backticked commit sha near the word "notebook" is not
    # mistaken for a notebook id.
    for m in re.finditer(r"`([0-9a-f]{8})`", txt):
        nid = m.group(1)
        if nid in checked:
            continue
        pre40 = txt[max(0, m.start() - 40):m.start()].lower()
        pre15 = txt[max(0, m.start() - 15):m.start()].lower()
        if "notebook" not in pre40:
            continue
        if any(w in pre15 for w in ("commit", "sha", "build")):
            continue
        checked.add(nid)
        if nid not in config_ids:
            add(f"vault CLAUDE.md references NotebookLM id `{nid}` (in a notebook context) but it is not in the routing config",
                "reconcile CLAUDE.md with .limitless-project.py / tools/notebooklm-wiki-refresh.py")



# ============================================================================
# Checks D/E/F added 2026-08-23 after a sweep found 25 rot sites in one day.
# Each maps to a failure that ACTUALLY happened, not a hypothetical:
#   D  `/pinecone` was cited as a route in 4 documents; it is a sidebar LABEL
#      whose path is `/search`. Navigating to it hits <ComingSoon/>.
#   E  Two trust anchors disagreed on the migration count (11 vs 15). A session
#      trusting the low number writes migrations/012_*.sql on top of an existing
#      012.
#   F  "Matt has Fly.io access" lived in 7 places and got flipped 5 times: one
#      bad probe poisons one page, and the next session finds a different page
#      first. A fact asserted in 7 places has no truth value, only a majority
#      vote that changes with reading order.
#
# All three obey this file's stated design principle: CONSERVATIVE about false
# positives (a noisy check trains humans to ignore the preflight), HONEST about
# false silence (anything unverifiable is an explicit SKIP, never a silent pass).
# ============================================================================

HUB_APP  = os.path.join(HUB, "client", "src", "App.jsx")
HUB_NAV  = os.path.join(HUB, "client", "src", "components", "shell", "nav-config.js")
HUB_README = os.path.join(HUB, "README.md")
WIKI_HUB_PAGE = os.path.join(VAULT, "wiki", "apps", "limitless-stack-hub.md")

# Documents that speak about the Hub in the present tense and are read as truth.
_HUB_DOCS = [(HUB_CLAUDE, "Hub CLAUDE.md"), (HUB_README, "Hub README.md"),
             (WIKI_HUB_PAGE, "wiki apps/limitless-stack-hub.md")]

# A mention is EXCUSED when the line explicitly says the thing is not a route.
# Deliberately requires an EXPLICIT marker: an earlier draft excused any line
# that merely contained some other real route, and that would have excused the
# original bug verbatim ("- **Memory**: `/wiki`, `/pinecone`, `/notebooks`").
_ROUTE_EXCUSE = ("label", "not a route", "corrected", "renamed", "phantom",
                 "does not exist", "falls through")


def _hub_routes():
    """Real routes = the cases the Hub router actually handles."""
    if not os.path.exists(HUB_APP):
        return None
    return set(re.findall(r'case\s+"(/[a-z0-9/-]*)"', _read(HUB_APP)))


def _nav_pairs():
    """[(label, path)] from the sidebar config."""
    if not os.path.exists(HUB_NAV):
        return None
    txt = _read(HUB_NAV)
    return re.findall(r'label:\s*"([^"]+)"[^}]*?path:\s*"(/[a-z0-9/-]*)"', txt)


def check_phantom_routes():
    """D. A sidebar LABEL whose path differs, cited in a doc as if it were a route.

    Scoped to exactly that class on purpose. A general "every backticked /x must
    be a route" check was PROTOTYPED AND REJECTED 2026-08-23: measured against
    the live docs it produced 3 false positives (`/compare`, `/page`, `/user` —
    GitHub-API path fragments) while excusing the real bug. This version is
    self-maintaining: it derives the phantom set from nav-config, so the NEXT
    label/path divergence is caught with no code change.
    """
    routes = _hub_routes()
    pairs = _nav_pairs()
    if routes is None or pairs is None:
        note_skip("phantom routes: Hub client source not readable (App.jsx / nav-config.js)")
        return
    if not routes or not pairs:
        note_skip("phantom routes: parsed 0 routes or 0 nav entries — refusing to report a green "
                  "on an empty set (coverage floor)")
        return
    phantoms = {}
    for label, path in pairs:
        guess = "/" + re.sub(r"[^a-z0-9-]", "", label.lower())
        if guess != path and guess not in routes and len(guess) > 2:
            phantoms[guess] = (label, path)
    if not phantoms:
        return
    for doc, name in _HUB_DOCS:
        if not os.path.exists(doc):
            note_skip(f"phantom routes: {name} not readable")
            continue
        for i, line in enumerate(_read(doc).splitlines(), 1):
            low = line.lower()
            if any(tok in low for tok in _ROUTE_EXCUSE):
                continue
            for ph, (label, path) in phantoms.items():
                if f"`{ph}`" in line:
                    add(f"{name}:{i} cites `{ph}` as a route, but that is the sidebar LABEL "
                        f"\"{label}\" — the real path is `{path}`",
                        f"use `{path}`, or say explicitly on that line that `{ph}` is a label "
                        f"(the checker excuses lines containing: {', '.join(_ROUTE_EXCUSE)})")


_NUMWORD = {"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,
            "nine":9,"ten":10,"eleven":11,"twelve":12,"thirteen":13,"fourteen":14,
            "fifteen":15,"sixteen":16,"seventeen":17,"eighteen":18,"nineteen":19,"twenty":20}


def check_prose_counts():
    """E. Counts stated in prose vs the count on disk.

    Only two nouns are checked — `migrations` and `routes`/`router cases` — both
    of which broke on 2026-08-23. `pages` is deliberately NOT checked: the vault
    says "150 pages" about the WIKI and the Hub says "17 pages" about itself, and
    no regex can tell those apart without guessing. Leaving it out is the
    conservative call, not an oversight.
    """
    mig_dir = os.path.join(HUB, "migrations")
    real_mig = len([f for f in glob.glob(os.path.join(mig_dir, "*.sql"))
                    if _MIG_FILE.match(os.path.basename(f))]) if os.path.isdir(mig_dir) else None
    routes = _hub_routes()
    real_routes = len(routes) if routes else None
    if real_mig is None and real_routes is None:
        note_skip("prose counts: neither migrations/ nor App.jsx readable")
        return
    pat = re.compile(r"\b(\d{1,3}|" + "|".join(_NUMWORD) + r")\s+(migrations|routes|router cases)\b", re.I)
    for doc, name in _HUB_DOCS:
        if not os.path.exists(doc):
            continue
        for i, line in enumerate(_read(doc).splitlines(), 1):
            if "corrected" in line.lower() or "~~" in line:
                continue  # an explicit correction may quote the old number
            for raw, noun in pat.findall(line):
                n = _NUMWORD.get(raw.lower(), None)
                if n is None:
                    try: n = int(raw)
                    except ValueError: continue
                noun_l = noun.lower()
                if noun_l == "migrations" and real_mig is not None and n != real_mig:
                    add(f"{name}:{i} claims {raw} migrations; migrations/ holds {real_mig}",
                        f"correct the number in {name} (a low count makes the next session "
                        f"collide on an existing migration file)")
                elif noun_l in ("routes", "router cases") and real_routes is not None and n != real_routes:
                    add(f"{name}:{i} claims {raw} {noun}; App.jsx handles {real_routes}",
                        f"correct the number in {name}, or re-count if the router changed")


# F. Facts that are NOT derivable from the system — they are facts about the
# world — get exactly ONE owner page. Everyone else links; nobody restates.
# Seeded with the Fly-access fact, which flipped five times across seven pages.
_CANONICAL_FACTS = [
    {
        "id": "fly-access",
        "owner": "wiki/concepts/limitless-stack.md",
        "link": "[[concepts/limitless-stack]]",
        "markers": [r"fly\.?io access", r"\bfly access\b"],
        # log.md is append-only history (restating a fact there is CORRECT — it
        # records what was believed on a date); the rollup is machine-generated.
        "exempt": ["wiki/log.md", "wiki/synthesis/hub-handoffs-rollup.md",
                   "wiki/concepts/limitless-stack.md"],
    },
]


def check_canonical_facts():
    """F. Warn when a registered fact is restated somewhere that does not link home."""
    wiki_root = os.path.join(VAULT, "wiki")
    if not os.path.isdir(wiki_root):
        note_skip("canonical facts: wiki/ not found")
        return
    files = glob.glob(os.path.join(wiki_root, "**", "*.md"), recursive=True)
    if not files:
        note_skip("canonical facts: scanned 0 wiki files — refusing to report a green on an "
                  "empty set (coverage floor)")
        return
    for fact in _CANONICAL_FACTS:
        owner = fact["owner"]
        if not os.path.exists(os.path.join(VAULT, owner)):
            note_skip(f"canonical fact '{fact['id']}': owner page {owner} missing")
            continue
        pats = [re.compile(m, re.I) for m in fact["markers"]]
        offenders = []
        for path in sorted(files):
            rel = os.path.relpath(path, VAULT)
            if any(rel == e or rel.endswith(e) for e in fact["exempt"]):
                continue
            txt = _read(path)
            hits = [m for p in pats for m in p.finditer(txt)]
            if not hits:
                continue
            # PROXIMITY, not file-presence. An earlier draft accepted the link
            # anywhere in the file; a mutation test (2026-08-23) showed that a
            # long page linking to the owner for an UNRELATED reason bought a
            # free pass on restating the fact — the check produced real findings
            # on the baseline while being toothless on the case it exists for.
            # The link must sit beside the restatement to excuse it.
            if all(fact["link"] in txt[max(0, m.start() - 400):m.end() + 400] for m in hits):
                continue  # every restatement points home — acceptable
            offenders.append(rel)
        # ONE finding per fact, not one per page. MEASURED 2026-08-23: a
        # registered fact is mentioned on 9-14 wiki pages, so per-page findings
        # would fire a 9-14 warning BURST the moment anyone registers a new
        # fact — and five casual registrations would be a ~50-warning wall.
        # That is precisely the cry-wolf failure this file's design principle
        # names. Aggregating keeps the signal and caps the noise at 1 per fact.
        if offenders:
            shown = ", ".join(offenders[:3])
            more = f" (+{len(offenders) - 3} more)" if len(offenders) > 3 else ""
            add(f"{len(offenders)} page(s) state the '{fact['id']}' fact without linking to its "
                f"owner page nearby: {shown}{more}",
                f"link {fact['link']} beside each mention instead of restating it — "
                f"owner page is {owner}. NOTE: registering a new fact typically surfaces "
                f"~9-14 sites; clean them in the same session you register it, or the next "
                f"session inherits a wall of warnings.")

# -- Check H -- one shared rules file per repo, linked into every checkout -------
# Added 2026-09-25. A repo whose CLAUDE.md is kept OUT of git (OpenFirehouse: the
# repo is bound for public release) has no way to propagate a rule between its
# checkouts, so each checkout grew its own copy and they drifted: measured that day,
# the two copies one session loaded each lacked a ruling the other carried. The fix
# is ONE real file with every other checkout's CLAUDE.md a link to it. This check
# keeps it that way: a checkout with no link (a fresh `git worktree add`) or with its
# own copy (a tool that replaced the link with a file) is a finding.
# Project data lives in the vault's .limitless-project.py as
#   SHARED_RULES_FILES = [{"canonical": "~/repo/CLAUDE.md", "repo": "~/repo",
#                          "extra_checkouts": ["~/repo-clone"],
#                          "link_names": ["CLAUDE.md", "AGENTS.md"]}]
# Absent or empty -> SKIP, so any other project installing this tool is unaffected.
# link_names (added 2026-10-30): every name an agent loads the rules under. Codex reads
# AGENTS.md; OpenFirehouse's was a hand copy that fell ~50 rulings behind and altered 7 of
# Matt's quotes before Matt ruled "Link it to CLAUDE.md". Each name must be a link to the
# canonical file in every checkout, the canonical's own checkout included (its other names).
# Default: the canonical's own file name only, as before.
# The split (added 2026-12-10, Matt's go: "im sure we are wasting a lot of tokens and are degrading
# perfomance"): the rules became a CORE every session loads (the canonical file, kept under what Codex
# reads: 32 KiB) plus TOPIC FILES in one real folder beside it, read on demand through the core's index.
# Optional keys, absent -> the one-file behaviour above, unchanged:
#   "topic_dir": "~/repo/rules"            the one REAL folder of topic files (*.md, discovered, never listed)
#   "topic_max_bytes": {"cad.md": 22_000}  each topic file's own limit; a file with none is a finding
#   "dir_links": ["rules"]                 names every other checkout must hold as a LINK to topic_dir
#   "index_heading": "## 🔴 BEFORE ANY WORK" the core's index section: every topic file named, every name real
# Across the whole set: every manifest line is found in some file, and no rule line sits in two files.
# `--print-index` prints each core's index, so Roll Call shows it at session start.
def _manifest_value(name):
    path = os.path.join(VAULT, ".limitless-project.py")
    if not os.path.isfile(path):
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location("_limitless_manifest", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return getattr(mod, name, None)


def _norm_rule(s):
    """Quotes are compared ignoring blockquote '> ' prefixes and line wrapping."""
    s = re.sub(r"(?m)^\s*>\s?", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _check_rulings_manifest(canon, man, files=None):
    """canon names the set in messages; files is the whole set (the core and its topic files)."""
    texts = [_read(f) or "" for f in (files or [canon])]
    text = "\n".join(texts)
    lines = set(text.split("\n"))
    flats = [_norm_rule(t) for t in texts]
    missing = []
    with open(man, encoding="utf-8") as fh:
        for raw in fh:
            raw = raw.rstrip("\n")
            if not raw.strip() or raw.startswith("#"):
                continue
            kind, _, val = raw.partition("\t")
            if kind == "H":
                ok = val in lines
            elif kind == "Q":
                nv = _norm_rule(val)
                ok = any(nv in f for f in flats)  # a quote never spans two files
            else:
                add(f"{man}: unreadable line {raw[:60]!r}", "each line is 'H<TAB>heading' or 'Q<TAB>quote'")
                continue
            if not ok:
                missing.append((kind, val))
    # A heading that is merely REWORDED reads exactly like a lost one to the exact match above.
    # Added 2026-10-02: ruling #16 was reworded for 0281 ("…it is the EXPAND invariant" ->
    # "…it is a leftover name"), Roll Call said "lost a listed ruling", and two sessions
    # passed that on to Matt as a missing ruling — one calling its remover "not provable".
    # So name the closest heading still in the file: same numbering (e.g. "### 16.") first,
    # else the most similar heading at the same level.
    import difflib
    headings = [l for l in text.split("\n") if l.startswith("#")]

    def _closest(val):
        level = val.split(" ", 1)[0]
        m = re.match(r"^(#+\s+\d+[a-z]?\.)", val)
        if m:
            same_no = [h for h in headings if h.startswith(m.group(1) + " ")]
            if same_no:
                return same_no[0]
        pool = [h for h in headings if h.split(" ", 1)[0] == level]
        best = difflib.get_close_matches(val, pool, n=1, cutoff=0.6)
        return best[0] if best else None

    for kind, v in missing[:10]:
        near = _closest(v) if kind == "H" else None
        if near:
            add(f"{canon} no longer has listed heading: {v[:110]} — REWORDED? closest heading now: {near[:110]}",
                f"if the rewording keeps Matt's ruling, replace that line in {man} with the new heading; "
                "if it changed the ruling, restore the old text from the history file")
        else:
            add(f"{canon} lost a listed ruling: {v[:110]}",
                f"restore it from the history file; if Matt superseded it, remove its line from {man}")
    if len(missing) > 10:
        add(f"{canon} lost {len(missing) - 10} more listed rulings", f"diff it against the history file next to {man}")


def _index_section(text, heading):
    """The core's index: from the line starting with `heading` to the next `## ` heading or the end."""
    lines = text.split("\n")
    for i, l in enumerate(lines):
        if l.startswith(heading):
            out = [l]
            for m in lines[i + 1:]:
                if m.startswith("## "):
                    break
                out.append(m)
            return "\n".join(out).rstrip()
    return None


def _body_lines(path):
    """A rules file's lines from its first `##`/`###` section on — the top note is shared wording, not a rule."""
    lines = (_read(path) or "").split("\n")
    for i, l in enumerate(lines):
        if i and (l.startswith("## ") or l.startswith("### ")):
            return lines[i:]
    return []


def _check_topic_files(e, canon):
    """The topic folder, each file's limit, the index, and no rule line in two files. Returns the topic paths."""
    tdir = os.path.expanduser(e.get("topic_dir") or "")
    if not tdir:
        return []
    if os.path.islink(tdir):
        add(f"{tdir} is a link — the topic files must live in the one REAL folder",
            "replace it with the real folder and point the checkouts at it")
        return []
    if not os.path.isdir(tdir):
        add(f"{tdir} is missing — the index in {canon} sends sessions there for the rules their work needs",
            "restore it from the newest ~/OSL-Reference/openfirehouse-rules-history/rules.bak-* folder")
        return []
    topics = sorted(glob.glob(os.path.join(tdir, "*.md")))
    budgets = e.get("topic_max_bytes") or {}
    for t in topics:
        name = os.path.basename(t)
        if os.path.islink(t):
            add(f"{t} is a link — every topic file must be a real file", "replace it with the real file")
            continue
        size = os.path.getsize(t)
        lim = budgets.get(name)
        if size == 0:
            add(f"{t} is empty", "restore it from the newest rules.bak-* folder")
        elif lim is None:
            add(f"{t} has no byte limit", f"add '{name}': <bytes> to topic_max_bytes in .limitless-project.py")
        elif size > lim:
            add(f"{t} is {size:,} bytes, over its {lim:,}-byte limit",
                "move stories and old corrections to the history file; keep each ruling short; "
                "a new limit is Matt's call")
    for name in sorted(budgets):
        if not os.path.isfile(os.path.join(tdir, name)):
            add(f"{tdir}/{name} has a limit in .limitless-project.py but no file",
                "restore the file, or drop its limit if Matt retired it")
    heading = e.get("index_heading")
    if heading:
        sect = _index_section(_read(canon) or "", heading)
        if sect is None:
            add(f"{canon} has lost its index (the section starting {heading!r}) — no session is told which "
                "topic files to read", "restore it from the newest CLAUDE.md.bak-* in the rules-history folder")
        else:
            pre = re.escape(os.path.basename(tdir.rstrip("/")))
            named = set(re.findall(r"`" + pre + r"/([A-Za-z0-9._-]+\.md)`", sect))
            have = {os.path.basename(t) for t in topics}
            for n in sorted(have - named):
                add(f"{tdir}/{n} is not named in {canon}'s index — no session is told to read it",
                    "add it to the index line of each kind of work that needs it")
            for n in sorted(named - have):
                add(f"{canon}'s index names {os.path.basename(tdir)}/{n}, which does not exist",
                    "fix the index line, or restore the file")
    # One copy of each rule: a line of 40+ characters in two files of the set is a copied rule.
    seen = {}
    for f in [canon] + topics:
        for l in set(_body_lines(f)):
            s = l.strip()
            if len(s) >= 40:
                seen.setdefault(s, []).append(os.path.basename(f))
    dups = [(s, fs) for s, fs in seen.items() if len(fs) > 1]
    for s, fs in dups[:5]:
        add(f"a rule line is in {len(fs)} files ({', '.join(fs)}): {s[:90]}",
            "one copy of each rule: keep it in the file it belongs to, delete the other copy")
    if len(dups) > 5:
        add(f"{len(dups) - 5} more rule lines sit in two files", "diff the files against each other")
    return topics


def print_index():
    """Print each shared rules file's index (Roll Call shows it at session start)."""
    for e in _manifest_value("SHARED_RULES_FILES") or []:
        canon = os.path.expanduser(e["canonical"])
        heading = e.get("index_heading")
        if not heading or not os.path.isfile(canon):
            continue
        sect = _index_section(_read(canon) or "", heading)
        if sect:
            print(f"{canon}")
            print(sect)
    return 0


def check_shared_rules():
    import subprocess
    entries = _manifest_value("SHARED_RULES_FILES") or []
    if not entries:
        note_skip("shared rules files: none configured in .limitless-project.py")
        return
    for e in entries:
        canon = os.path.expanduser(e["canonical"])
        repo = os.path.expanduser(e["repo"])
        if not os.path.lexists(canon):
            note_skip(f"shared rules file {canon} is not on this machine")
            continue
        if os.path.islink(canon):
            add(f"{canon} is a link — the shared rules file must be the one REAL file",
                "replace it with the real file and point the checkouts at it")
            continue
        if os.path.getsize(canon) == 0:
            add(f"{canon} is empty", "restore it from ~/OSL-Reference/claude-md-backups-* or a checkout")
            continue
        # Size limit: the file is loaded in full into every session, twice when two of its
        # checkouts are connected. Added 2026-09-25 with the trim from 354 KB.
        limit = e.get("max_bytes")
        size = os.path.getsize(canon)
        if limit and size > limit:
            add(f"{canon} is {size:,} bytes, over its {limit:,}-byte limit (it loads in full into every session)",
                "move stories and old corrections to the history file named at the top of it; keep each ruling short")
        # The topic files (2026-12-10): folder, limits, index, no rule in two files.
        topics = _check_topic_files(e, canon)
        # Rulings manifest: every listed heading (H) and quote of Matt's (Q) must still be in the set.
        man = os.path.expanduser(e.get("manifest") or "")
        if man:
            if os.path.isfile(man):
                _check_rulings_manifest(canon, man, [canon] + topics)
            else:
                note_skip(f"rulings manifest {man} is not on this machine")
        try:
            out = subprocess.run(["git", "-C", repo, "worktree", "list", "--porcelain"],
                                 capture_output=True, text=True, timeout=20, check=True).stdout
        except Exception as exc:
            note_skip(f"shared rules file {canon}: cannot list {repo}'s checkouts ({exc})")
            continue
        trees = [ln[len("worktree "):] for ln in out.splitlines() if ln.startswith("worktree ")]
        trees += [os.path.expanduser(p) for p in e.get("extra_checkouts", [])]
        home = os.path.realpath(os.path.dirname(canon))
        real_canon = os.path.realpath(canon)
        names = e.get("link_names") or [os.path.basename(canon)]
        for t in trees:
            if not os.path.isdir(t):
                continue
            at_home = os.path.realpath(t) == home
            for name in names:
                if at_home and name == os.path.basename(canon):
                    continue  # the canonical file itself
                f = os.path.join(t, name)
                if not os.path.lexists(f):
                    add(f"{t} has no {name} — a session that reads {name} there gets none of the rules",
                        f"ln -s {canon} {f}")
                elif not os.path.islink(f):
                    add(f"{f} is its own copy, not a link to {canon} — copies drift apart",
                        f"fold any lines only it has into {canon}, then: ln -sf {canon} {f}")
                elif os.path.realpath(f) != real_canon:
                    add(f"{f} links to {os.path.realpath(f)}, not to {canon}",
                        f"ln -sf {canon} {f}")
            tdir = os.path.expanduser(e.get("topic_dir") or "")
            for name in (e.get("dir_links") or []) if tdir else []:
                f = os.path.join(t, name)
                if at_home and os.path.realpath(f) == os.path.realpath(tdir):
                    continue  # the real topic folder itself
                if not os.path.lexists(f):
                    add(f"{t} has no {name} — a session there cannot open the topic files the index names",
                        f"ln -s {tdir} {f}")
                elif not os.path.islink(f):
                    add(f"{f} is its own copy, not a link to {tdir} — copies drift apart",
                        f"fold any lines only it has into {tdir}, then replace it with: ln -s {tdir} {f}")
                elif os.path.realpath(f) != os.path.realpath(tdir):
                    add(f"{f} links to {os.path.realpath(f)}, not to {tdir}", f"ln -sfn {tdir} {f}")


def main():
    if "--print-index" in sys.argv[1:]:
        return print_index()
    # Per-repo allowlists: only paths that DEFINITELY live in that repo. Vault
    # owns tools/ + the installed skills; the Hub owns its app source and its
    # own docs/ (but docs/migrations/* is an OF-repo path — excluded via
    # _SKIP_PATH).
    CHECKS = (
        ("hub migrations",    check_hub_migrations,    ()),
        ("README migrations", check_readme_migrations, ()),
        ("vault paths",       check_paths,
            (VAULT_CLAUDE, VAULT, "vault", ("tools/", "~/.claude/skills/"))),
        ("Hub paths",         check_paths,
            (HUB_CLAUDE, HUB, "Hub",
             ("server/", "api/", "client/", "migrations/", "docs/"))),
        ("notebook ids",      check_notebook_ids,      ()),
        ("phantom routes",    check_phantom_routes,    ()),
        ("prose counts",      check_prose_counts,      ()),
        ("canonical facts",   check_canonical_facts,   ()),
        ("shared rules files", check_shared_rules,     ()),
    )
    evaluated = 0
    try:
        for _label, fn, args in CHECKS:
            before = len(skips)
            fn(*args)
            # A check that added no SKIP looked at something real. A check that
            # both evaluated and skipped counts as skipped — conservative, which
            # is the correct direction for a floor.
            if len(skips) == before:
                evaluated += 1
    except Exception as exc:  # never crash the preflight — degrade to exit 2
        sys.stderr.write(f"trust-anchor-check error: {exc}\n")
        return 2
    for reason in skips:
        print(f"SKIP: {reason}")
    for message, fix in findings:
        print(f"{message}\t{fix}")

    # AGGREGATE COVERAGE FLOOR (added 2026-08-24).
    # Individual checks already refuse to green an empty set (see the note_skip
    # calls in check_phantom_routes / check_canonical_facts). Nothing checked the
    # WHOLE RUN, so a total wipe-out still returned 0 — and CLAUDE.md step 0.4
    # defines "clean" as exit 0. Measured: from the Cowork sandbox, where neither
    # repo is mounted, this printed 8 SKIPs and exited 0. A session could run the
    # cleanliness gate, get a pass, and have checked nothing.
    # 2 (not 1) because 1 means "findings" — a real, actionable list — and the
    # preflight already maps 2 to `warn "trust-anchor check errored"`, so this
    # surfaces without any change on the consumer side.
    if evaluated == 0:
        print(f"FLOOR: 0 of {len(CHECKS)} checks evaluated anything — every one "
              f"skipped, so this run proves NOTHING about trust-anchor drift.\t"
              f"run it where both repos are readable (Matt's Mac), not from a sandbox")
        return 2
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
