#!/usr/bin/env bash
# himalaya-mail: file one message (draft, flags, move) and record it in the action log in ONE step,
# and backfill missing draft copies. Never sends, never deletes.
#
#   mail-log.sh file --id ID --to FOLDER [--from MAILBOX] [--reply BODY_FILE] [--reply-all]
#                    [--flag FLAG]... [--account NAME] [--dry-run]
#   mail-log.sh backfill [--account NAME] [--dry-run]
#
# file:     reads the message (without marking it read); with --reply builds the reply, saves it to
#           Drafts (seen + draft flags), checks the server has it, keeps a copy of the body in
#           $STATE/drafts/<draft-mid>.txt; then sets flags, moves the message and appends one line to
#           $STATE/actions.jsonl. Prints one line: "ok <folder> draft=<yes|no>" or "error: ...".
#           A draft that cannot be copied stops the run before the move (exit 4).
# backfill: for log records whose draft copy is missing, saves the draft's text from Drafts as the copy
#           (quoted original stripped). A draft no longer in Drafts is reported as "gone" and left alone.
#
# Needs: himalaya 3.x, python3 (JSON). State: ${XDG_STATE_HOME:-$HOME/.local/state}/himalaya-mail
set -euo pipefail

STATE="${XDG_STATE_HOME:-$HOME/.local/state}/himalaya-mail"
LOG="$STATE/actions.jsonl"
PY="$(command -v python3 || command -v python || true)"
[ -n "$PY" ] || { echo "error: python3 not found" >&2; exit 2; }
command -v himalaya >/dev/null || { echo "error: himalaya not on PATH (cron: add /opt/homebrew/bin)" >&2; exit 2; }

CMD="${1:-}"; shift || true
ID=""; TO=""; FROM="inbox"; REPLY=""; ALL=""; DRY=""; ACC=(); FLAGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --id) ID="$2"; shift 2 ;;
    --to) TO="$2"; shift 2 ;;
    --from) FROM="$2"; shift 2 ;;
    --reply) REPLY="$2"; shift 2 ;;
    --reply-all) ALL="-A"; shift ;;
    --flag) FLAGS+=("$2"); shift 2 ;;
    --account) ACC=(-a "$2"); shift 2 ;;
    --dry-run) DRY=1; shift ;;
    *) echo "error: unknown option $1" >&2; exit 2 ;;
  esac
done

mkdir -p "$STATE/drafts" && chmod 700 "$STATE" "$STATE/drafts"
hm() { himalaya ${ACC[@]+"${ACC[@]}"} "$@" </dev/null; }
# Mutating calls go through run(); --dry-run prints them instead.
run() { if [ -n "$DRY" ]; then echo "dry-run: himalaya $*" >&2; else hm "$@"; fi; }
safe() { printf %s "$1" | tr -c 'A-Za-z0-9.@_-' _; }
# count <mailbox> <message-id> -> number of messages with that Message-ID in the mailbox
count() { hm --json envelope search -m "$1" "mid:$2" | "$PY" -c 'import json,sys; print(len(json.load(sys.stdin).get("envelopes") or []))'; }

case "$CMD" in
file)
  [ -n "$ID" ] && [ -n "$TO" ] || { echo "error: file needs --id and --to" >&2; exit 2; }
  [ -z "$REPLY" ] || [ -s "$REPLY" ] || { echo "error: reply body $REPLY missing or empty" >&2; exit 2; }
  META="$(hm --json message read -m "$FROM" "$ID" | "$PY" -c '
import json, sys
m = json.load(sys.stdin)
f = (m.get("from") or [{}])[0]
print(json.dumps({"mid": (m.get("messageId") or "").strip("<>"), "from": f.get("email") or "",
                  "subject": m.get("subject") or ""}, ensure_ascii=False))')"
  MID="$("$PY" -c 'import json,sys; print(json.loads(sys.argv[1])["mid"])' "$META")"
  [ -n "$MID" ] || { echo "error: message $ID in $FROM has no Message-ID" >&2; exit 3; }

  DRAFT=""
  if [ -n "$REPLY" ]; then
    EML="$(mktemp "${TMPDIR:-/tmp}/himalaya-reply.XXXXXX")"
    trap 'rm -f "$EML"' EXIT
    hm message reply -m "$FROM" ${ALL:+"$ALL"} "$ID" --body-file "$REPLY" > "$EML"
    DRAFT="$(sed -n 's/^[Mm]essage-[Ii][Dd]: *<\(.*\)>.*/\1/p' "$EML" | head -1)"
    [ -n "$DRAFT" ] || { echo "error: built reply has no Message-ID, nothing saved" >&2; exit 3; }
    if [ -n "$DRY" ]; then
      echo "dry-run: cat <reply> | himalaya message add -m drafts -f seen -f draft" >&2
    else
      cat "$EML" | himalaya ${ACC[@]+"${ACC[@]}"} message add -m drafts -f seen -f draft >/dev/null
      [ "$(count drafts "$DRAFT")" -ge 1 ] || { echo "error: draft not found in Drafts after saving" >&2; exit 3; }
    fi
    COPY="$STATE/drafts/$(safe "$DRAFT").txt"
    if [ -n "$DRY" ]; then echo "dry-run: copy body -> $COPY" >&2
    else cp "$REPLY" "$COPY" && [ -s "$COPY" ] || { echo "error: draft saved but copy $COPY failed; not moving" >&2; exit 4; }
    fi
  fi

  for f in ${FLAGS[@]+"${FLAGS[@]}"}; do run flag add -m "$FROM" -f "$f" "$ID" >/dev/null; done
  STATUS=0
  run message move -f "$FROM" --to "$TO" "$ID" >/dev/null || STATUS=$?
  WHERE="$TO"; [ "$STATUS" -eq 0 ] || WHERE="$FROM"

  LINE="$("$PY" -c '
import json, sys, datetime
m = json.loads(sys.argv[1])
m.update(ts=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
         folder=sys.argv[2], draft=sys.argv[3])
print(json.dumps({k: m[k] for k in ("ts", "mid", "from", "subject", "folder", "draft")}, ensure_ascii=False))
' "$META" "$WHERE" "$DRAFT")"
  if [ -n "$DRY" ]; then echo "dry-run: log += $LINE" >&2; else printf '%s\n' "$LINE" >> "$LOG"; fi
  [ "$STATUS" -eq 0 ] || { echo "error: move of $ID to $TO failed (exit $STATUS), logged in $FROM"; exit "$STATUS"; }
  echo "ok $TO draft=$([ -n "$DRAFT" ] && echo yes || echo no)"
  ;;

backfill)
  [ -f "$LOG" ] || { echo "no log"; exit 0; }
  "$PY" -c 'import json,sys
for l in open(sys.argv[1], encoding="utf-8"):
    l = l.strip()
    if l:
        d = json.loads(l).get("draft") or ""
        if d: print(d)' "$LOG" | while IFS= read -r DRAFT; do
    COPY="$STATE/drafts/$(safe "$DRAFT").txt"
    [ -s "$COPY" ] && continue
    DID="$(hm --json envelope search -m drafts "mid:$DRAFT" | "$PY" -c 'import json,sys; e=json.load(sys.stdin).get("envelopes") or []; print(e[0]["id"] if e else "")')"
    if [ -z "$DID" ]; then echo "gone $DRAFT"; continue; fi
    if [ -n "$DRY" ]; then echo "dry-run: would save draft $DID -> $COPY"; continue; fi
    hm --json message read -m drafts "$DID" | "$PY" -c '
import json, re, sys
t = (json.load(sys.stdin).get("text") or "").replace("\r", "")
out = []
for line in t.split("\n"):
    if line.startswith(">") or re.match(r"^(On .* wrote:|W dniu .* napisa)", line):
        break
    out.append(line)
sys.stdout.write("\n".join(out).rstrip() + "\n")' > "$COPY"
    echo "saved $DRAFT"
  done
  ;;

*) sed -n '2,16p' "$0"; exit 2 ;;
esac
