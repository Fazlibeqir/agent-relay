#!/usr/bin/env bash
# relay-chores.sh - chores for idle AIs. Sourced by relay-files.sh, never run.
#
# While the main builder works a task, an AI that has nothing to do (an installed builder from parallel.workers that is not the main builder and not in a side lane)
# does one small job (settings: spareChores):
#   - issues:   a draft reply for an open GitHub issue (read with `gh issue list`; nothing is posted unless spareChores.postComments is on)
#   - rejected: a second opinion on a task that was rejected or failed (added to its notes, which reach the next builder of the task)
# The AI runs in an empty scratch folder outside the project, so it cannot change anything: everything it needs is in its prompt and only the text between
# its markers is kept (relay-chores.py). chore_start runs just before the main builder; chore_finish after the round, when it saves the results.

CHORE_PIDS=(); CHORE_KINDS=(); CHORE_IDS=(); CHORE_PROVS=(); CHORE_DIRS=()

chore_issues_refresh() {  # the open issues, read at most once an hour; silent when gh is missing, not signed in or the project has no GitHub remote
  [ "${S_CHORE_ISSUES:-1}" = 1 ] || return 1
  command -v gh >/dev/null 2>&1 || return 1
  local f=.relay/chores/issues.json
  if [ -f "$f" ] && [ -z "$(find "$f" -mmin +60 2>/dev/null)" ]; then return 0; fi
  mkdir -p .relay/chores
  timeout 60 gh issue list --state open --limit 30 --json number,title,body,labels,updatedAt,url,author,comments 2>/dev/null | python relay-chores.py issues-store . >/dev/null 2>&1
  [ -f "$f" ]
}

chore_pick() {  # prints "kind|id" for the next job nobody has claimed, or nothing
  local id
  if [ "${S_CHORE_REJECTED:-1}" = 1 ] && id=$(python relay-chores.py rejected-next . 2>/dev/null | tr -d '\r') && [ -n "$id" ]; then printf 'rejected|%s' "$id"; return 0; fi
  if chore_issues_refresh && id=$(python relay-chores.py issues-next . 2>/dev/null | tr -d '\r') && [ -n "$id" ]; then printf 'issue|%s' "$id"; return 0; fi
  return 1
}

chore_run() {  # chore_run <kind> <id> <provider> <scratch dir> <prompt file> <out file> <main log> <main dir>: a background subshell; the exit status is the AI's (75 = out of usage)
  local kind=$1 id=$2 prov=$3 dir=$4 promptfile=$5 out=$6 main_log=$7 main=$8 rc=0
  cd "$dir" || exit 70
  LOG="$main_log"; RELAY_LIVE_DIR="$main"
  log() { echo "[$(date '+%F %T')] [chore $kind $id] $*" | tee -a "$main_log"; }
  relay_runtime() { return 0; }
  ROLE_NOW=""; LAST_OUT=""
  tool_run "$prov" "$(cat "$promptfile")" auto; rc=$?
  printf '%s\n' "$LAST_OUT" > "$out"
  cp relay-provider-*.limit "$main"/ 2>/dev/null
  [ "$rc" -ne 2 ] || rc=75
  exit "$rc"
}

chore_start() {
  [ "${#CHORE_PIDS[@]}" -eq 0 ] || return 0
  rm -rf .relay/chores/claims 2>/dev/null          # nothing of ours is running: a claim left by a stopped relay would hide its job for good
  [ "${S_CHORE_MODE:-on}" = on ] && [ -f relay-chores.py ] && declare -F par_workers >/dev/null || return 0
  local main=${TASK_BUILDER_PROVIDER:-${S_BUILDER_PROVIDER:-codex}} max=${S_CHORE_MAX:-1} w s busy=" ${SIDE_PROVS[*]:-} " started=0 job kind id dir prompt out
  for w in $(par_workers); do
    [ "$w" = "$main" ] && continue
    case "$busy" in *" $w "*) continue;; esac
    [ "$started" -lt "$max" ] || break
    job=$(chore_pick) || break
    kind=${job%%|*}; id=${job##*|}
    dir=$(mktemp -d 2>/dev/null) || continue
    git init -q "$dir" >/dev/null 2>&1                    # Codex refuses to run outside a git repository; this one is empty and thrown away
    mkdir -p .relay/chores/out
    prompt=$(python relay-chores.py "${kind}-prompt" . "$id" 2>/dev/null) && [ -n "$prompt" ] || { rm -rf "$dir"; continue; }
    printf '%s\n' "$prompt" > "$dir/.prompt.txt"
    out="$PWD/.relay/chores/out/$kind-$id.txt"; rm -f "$out"
    python relay-chores.py claim . "$kind" "$id" >/dev/null 2>&1
    [ "$w" = codex ] || par_count_call "$w"
    log "round $round — spare AI: $w does a chore ($kind $id) while $main builds"
    ( AGENT_TIMEOUT=$(( ${S_CHORE_WAIT:-15} * 60 )) chore_run "$kind" "$id" "$w" "$dir" "$dir/.prompt.txt" "$out" "$PWD/$LOG" "$PWD" ) &
    CHORE_PIDS+=($!); CHORE_KINDS+=("$kind"); CHORE_IDS+=("$id"); CHORE_PROVS+=("$w"); CHORE_DIRS+=("$dir")
    started=$((started + 1))
  done
  return 0
}

chore_finish() {
  local i rc kind id prov out body
  [ "${#CHORE_PIDS[@]}" -gt 0 ] || return 0
  for i in "${!CHORE_PIDS[@]}"; do
    wait "${CHORE_PIDS[$i]}"; rc=$?
    kind=${CHORE_KINDS[$i]}; id=${CHORE_IDS[$i]}; prov=${CHORE_PROVS[$i]}; out=".relay/chores/out/$kind-$id.txt"
    if [ "$rc" -eq 0 ] && [ -s "$out" ] && python relay-chores.py "${kind}-save" . "$id" "$prov" < "$out" >/dev/null 2>&1; then
      log "round $round — chore done: $prov on $kind $id"
      if [ "$kind" = issue ] && [ "${S_CHORE_POST:-0}" = 1 ]; then       # off unless the person turned it on: a comment is public
        body=$(python relay-chores.py issue-body . "$id" 2>/dev/null) && [ -n "$body" ] && printf '%s\n' "$body" | timeout 60 gh issue comment "$id" --body-file - >/dev/null 2>&1 &&
          log "round $round — chore: the draft for issue $id was posted"
      fi
    elif [ "$rc" -eq 75 ]; then log "round $round — chore $kind $id: $prov is out of usage; it stays for another AI"
    else log "round $round — chore $kind $id: $prov gave no usable result (exit $rc)"; python relay-chores.py fail . "$kind" "$id" >/dev/null 2>&1; fi
    python relay-chores.py release . "$kind" "$id" >/dev/null 2>&1
    rm -rf "${CHORE_DIRS[$i]}" 2>/dev/null
  done
  CHORE_PIDS=(); CHORE_KINDS=(); CHORE_IDS=(); CHORE_PROVS=(); CHORE_DIRS=()
  return 0
}
