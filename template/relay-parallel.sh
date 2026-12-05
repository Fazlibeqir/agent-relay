#!/usr/bin/env bash
# relay-parallel.sh - parallel mode for relay-files.sh. Sourced, never run.
#
# One parallel round:
#   1. the dispatcher (the primary AI) reads the open tasks and picks 2 or more that can be built at the same time, one per builder (relay-parallel.py checks the plan);
#   2. every builder works its task in its own git worktree (next to the project, named <project>-lanes/<task>), all at the same time;
#   3. one lane at a time: the relay merges the lane's commits, runs the project's full test suite and the reviewer judges the result, exactly as in a serial round.
# Builds overlap; merging, testing and review never do (the tests share ports and user folders). A lane whose merge conflicts or whose tests fail after merging is undone
# and its task goes back into the pool; a task that fails twice is parked for the person. If parallel mode cannot run (fewer than two builders or no two tasks
# that can go together), parallel_round returns 1 and relay-files.sh runs one task the normal way.
# Needs from relay-files.sh: log, LOG, BRANCH, TEST_CMD, TASK_FILE, REVIEW_FILE, QUEUE_FILE, COMMIT_FILE, BUILD_PROMPT, round, stalls, MAX_STALLS, commit_state,
# apply_builder_commit, handle_requests, verify_round, review_round; from relay-lib.sh: tool_run, codex_run, codex_pick, claude_run, provider_ready.

par_lanes_root() { printf '%s-lanes' "$(pwd -P)"; }
par_branch() { printf '%s-lane-%s' "$BRANCH" "$1"; }

par_cleanup_lane() {  # par_cleanup_lane <id>: remove a lane's worktree and branch (both are the relay's own)
  local dir branch
  dir="$(par_lanes_root)/$1"; branch=$(par_branch "$1")
  git worktree remove --force "$dir" >/dev/null 2>&1
  rm -rf "$dir" 2>/dev/null
  git branch -D "$branch" >/dev/null 2>&1
  relay_runtime lane-forget "$1" >/dev/null 2>&1
  return 0
}

par_sweep() {  # lanes left behind by a stopped run that nothing recorded (a lane with a record is looked at by par_recover, and one waiting for a decision is never swept)
  local b id
  git worktree prune >/dev/null 2>&1
  for b in $(git for-each-ref --format='%(refname:short)' "refs/heads/$BRANCH-lane-*" 2>/dev/null); do
    id=${b#"$BRANCH"-lane-}
    [ -f ".relay/lanes/$id.json" ] || par_cleanup_lane "$id"
  done
  return 0
}

par_recover() {  # lanes an interrupted run left behind, each judged by what the relay recorded about it (relay-runtime.py lane-inspect)
  local f id verdict prov dir branch main
  par_recovered=0
  handle_requests                         # a decision you made while the relay was stopped (keep or discard a lane) is carried out first
  git worktree prune >/dev/null 2>&1
  main=$(pwd -P)
  for f in .relay/lanes/T*.json; do
    [ -e "$f" ] || continue
    id=$(basename "$f" .json); dir="$(par_lanes_root)/$id"; branch=$(par_branch "$id")
    verdict=$(relay_runtime lane-inspect "$id" 2>/dev/null | tr -d '')
    case "$verdict" in
      reuse)
        prov=$(relay_runtime lane-field "$id" provider | tr -d '')
        log "round $round — $id: its finished $prov build survived the interruption unchanged; it is merged and tested without calling a builder again"
        if par_integrate "$id" "$prov" "$dir" "$branch" 0; then par_recovered=$((par_recovered + 1)); fi
        par_cleanup_lane "$id";;
      continue)
        prov=$(relay_runtime lane-field "$id" provider | tr -d '')
        log "round $round — $id: its $prov build was interrupted; the unfinished edits are kept for the next builder of the task"
        (cd "$dir" && RELAY_LIVE_DIR="$main" par_lane_handoff "$id" "$prov")
        par_cleanup_lane "$id";;
      merged) log "round $round — $id: already merged into the project; its lane is removed"; par_cleanup_lane "$id";;
      discard) log "round $round — $id: discarded at your request"; par_cleanup_lane "$id";;
      gone) par_cleanup_lane "$id";;
      decide) log "round $round — $id: files in its lane changed after the build was recorded; nothing runs on it until you keep or discard it (Overview or: python relay-runtime.py lane-decide $id keep|discard)";;
    esac
  done
  par_sweep
  return 0
}

par_calls_today() {  # par_calls_today <tool>: backup calls counted today (shared with the serial fallback builders)
  local f="relay-fallback-$1.count"
  if [ -f "$f" ] && [ "$(head -n 1 "$f")" = "$(date +%F)" ]; then sed -n 2p "$f"; else echo 0; fi
}

par_count_call() { printf '%s\n%s\n' "$(date +%F)" "$(( $(par_calls_today "$1") + 1 ))" > "relay-fallback-$1.count"; }

par_workers() {  # the builders that can take a lane now: installed, not waiting for a usage reset, under the daily cap (log goes to stderr: the result is captured)
  local w out="" max="${FALLBACK_MAX_PER_DAY:-$S_FALLBACK_MAX}" used
  for w in $S_PARALLEL_WORKERS; do
    case "$w" in
      codex) [ -n "${CODEX_BIN:-}" ] || continue;;
      copilot) { [ -n "${COPILOT_BIN:-}" ] && [ -x "$COPILOT_BIN" ]; } || continue;;
      opencode) command -v "${OPENCODE_BIN:-opencode}" >/dev/null 2>&1 || continue;;
      *) continue;;
    esac
    if ! provider_ready "$w"; then log "parallel: $w is waiting for its usage limit to reset" >&2; continue; fi
    role_eligible builder "$w" auto >&2 || continue
    if [ "$w" != codex ]; then
      used=$(par_calls_today "$w")
      if [ "${used:-0}" -ge "$max" ]; then log "parallel: $w skipped, $used backup calls today (max $max)" >&2; continue; fi
    fi
    out="$out $w"
  done
  printf '%s' "${out# }"
}

par_memory() {  # par_memory <lanes wanted> [fewest that are worth starting, default 2]: how many lanes the free memory allows (PAR_ALLOWED). Fails (so the round runs one task) when fewer than two fit. Unreadable memory never holds anything back.
  local res note
  PAR_ALLOWED=$1
  [ -f relay-memory.py ] || return 0
  res=$(python relay-memory.py lanes "$1" 2>/dev/null | tr -d '\r') || res=""
  case "$res" in [0-9]*"|"*) ;; *) return 0;; esac
  PAR_ALLOWED=${res%%|*}; note=${res#*|}
  [ -z "$note" ] || log "round $round — parallel: $note"
  [ "$PAR_ALLOWED" -ge "${2:-2}" ]
}

par_watch_start() {  # par_watch_start <lanes>: measure what the lanes cost in memory while they run (later rounds use it when laneMemoryMB is not set)
  [ -f relay-memory.py ] || return 0
  mkdir -p .relay; rm -f .relay/mem-watch.json .relay/mem-watch.json.stop
  python relay-memory.py watch .relay/mem-watch.json "$1" >/dev/null 2>&1 &
  PAR_WATCH=$!
}

par_watch_end() {
  [ -n "${PAR_WATCH:-}" ] || return 0
  : > .relay/mem-watch.json.stop; wait "$PAR_WATCH" 2>/dev/null; PAR_WATCH=""
  python relay-memory.py learn .relay/mem-watch.json --root . >/dev/null 2>&1 || true
}

par_plan() {  # par_plan "<workers>": ask the dispatcher; the validated lanes ('T05|codex' per line) go to .relay/parallel-plan.txt. 0 when there are two or more.
  local workers=$1 prompt
  mkdir -p .relay; : > .relay/parallel-plan.txt
  prompt=$(python relay-parallel.py prompt . "$workers" | tr -d '\r') || return 1
  LAST_OUT=""
  claude_run dispatcher "$prompt" || { log "round $round — parallel: the dispatcher could not plan"; return 1; }
  printf '%s' "$LAST_OUT" | python relay-parallel.py plan . "$workers" | tr -d '\r' > .relay/parallel-plan.txt
  [ "$(wc -l < .relay/parallel-plan.txt)" -ge 2 ]
}

par_prepare() {  # par_prepare <id> <dir> <branch>: a worktree on a new branch at HEAD, with the task as its CURRENT_TASK.md (and earlier review feedback)
  local main; main=$(pwd -P)
  if [ "$(relay_runtime lane-held "$1" 2>/dev/null | tr -d '')" = held ]; then log "round $round — $1: an earlier build of it is waiting to be merged or for your decision; no new lane"; return 1; fi
  par_cleanup_lane "$1"
  mkdir -p "$(dirname "$2")" || return 1
  git worktree add -q -b "$3" "$2" HEAD >/dev/null 2>&1 || return 1
  python relay-parallel.py task . "$1" > "$2/$TASK_FILE" || return 1
  relay_runtime lane-start "$1" "${4:-}" "$3" "$2" "$(git rev-parse HEAD)" >/dev/null 2>&1
  if [ -f ".relay/lane-feedback/$1.md" ]; then cp ".relay/lane-feedback/$1.md" "$2/$REVIEW_FILE"; fi
  # an AI that stopped on its usage limit while it built this task left its edits and its session: the next builder carries on from there
  if [ -f ".relay/handoff/$1.patch" ]; then
    if (cd "$2" && git apply --3way --whitespace=nowarn "$main/.relay/handoff/$1.patch") >/dev/null 2>&1; then log "round $round — $1: the unfinished edits of the AI that ran out of usage are in its worktree"
    else log "round $round — $1: the unfinished edits of the AI that ran out of usage no longer apply; the builder starts from the task"; fi
  fi
  if [ -f ".relay/handoff/$1.md" ]; then { [ ! -f "$2/$REVIEW_FILE" ] || { cat "$2/$REVIEW_FILE"; echo; }; cat ".relay/handoff/$1.md"; } > "$2/.handoff.tmp" && mv "$2/.handoff.tmp" "$2/$REVIEW_FILE"; fi
  return 0
}

par_lane_handoff() {  # par_lane_handoff <id> <provider>: runs in the lane. A lane that hit its usage limit keeps its session and unfinished edits for the next builder of the task
  local d="${RELAY_LIVE_DIR:-.}/.relay/handoff"
  mkdir -p "$d" 2>/dev/null || return 0
  handoff_text "$2" . > "$d/$1.md" 2>/dev/null
  git add -A -- . ":(exclude)$TASK_FILE" ":(exclude)$REVIEW_FILE" ":(exclude)$COMMIT_FILE" ":(exclude).relay-lane-said" >/dev/null 2>&1; git diff --cached --binary HEAD > "$d/$1.patch" 2>/dev/null     # the loop files are the relay's, not the builder's work
  [ -s "$d/$1.patch" ] || rm -f "$d/$1.patch"
  [ -s "$d/$1.md" ] || rm -f "$d/$1.md"
  return 0
}

par_lane_build() {  # par_lane_build <id> <provider> <dir> <main log>: runs in a background subshell; the exit status is the build's (75 = out of usage)
  local id=$1 prov=$2 dir=$3 main_log=$4 rc=0 prompt common own
  cd "$dir" || exit 70
  log() { echo "[$(date '+%F %T')] [$id] $*" | tee -a "$main_log"; }
  limit_sleep() { par_lane_handoff "$id" "$prov"; exit 75; }          # a builder out of usage ends its lane (keeping its session for the next builder); the round goes on without it
  fallback_build() { return 1; }      # never borrow another lane's builder
  # the project's checkpoint runtime belongs to the main tree (its own state, one task at a time): a lane's checkout may hold a copy of the script, which must stay inert.
  # The relay records the lane's build in the real runtime when it merges the lane.
  relay_runtime() { return 0; }
  if command -v cygpath >/dev/null; then
    common=$(cygpath -w "$(cd "$(git rev-parse --git-common-dir)" && pwd)"); own=$(cygpath -w "$(git rev-parse --absolute-git-dir)")
    CODEX_ARGS=(--sandbox workspace-write --add-dir "$common"); [ "$own" = "$common" ] || CODEX_ARGS+=(--add-dir "$own")
  fi
  prompt=${BUILD_PROMPT/"$BUILD_ROLE_DEFAULT"/"$(role_text builder "$BUILD_ROLE_DEFAULT")"}
  prompt=${prompt//"current git branch ($BRANCH)"/"current git branch ($(par_branch "$id"))"}
  prompt=${prompt//"Run that command yourself before you finish and fix every failure."/"Other builders work at the same time on other tasks, so do NOT run the whole suite: run only the checks for the gates you changed (the relay runs the full suite after merging your work) and fix every failure."}
  ROLE_NOW=builder; : > relay-builder.identity; rm -f "$COMMIT_FILE"; LAST_OUT=""
  if [ "$prov" = codex ]; then codex_pick; codex_run "$prompt"; rc=$?
  else tool_run "$prov" "$prompt" auto; rc=$?; [ "$rc" -ne 2 ] || { rc=75; par_lane_handoff "$id" "$prov"; }; fi
  tail -n 40 <<<"$LAST_OUT" > .relay-lane-said
  [ "$rc" -eq 0 ] || log "$prov ended with exit $rc"
  exit "$rc"
}

par_failed() {  # after two failed parallel merges, let the serial builder repair the task
  local id=$1 why=$2 f n title
  mkdir -p .relay/lane-fails; f=".relay/lane-fails/$id"
  n=$(( $(cat "$f" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$f"
  log "round $round — $id did not make it in parallel mode (attempt $n of 2): $why"
  if [ "$n" -ge 2 ]; then
    title=$(head -n 1 "tasks/$id.md" 2>/dev/null | sed 's/^# *//' | tr -d '\r')
    printf '%s — AUTO RETRY: serial repair after parallel build failed twice (%s)\n' "${title:-$id}" "$why" >> "$QUEUE_FILE"
    commit_state "serial retry $id"
  fi
}

par_return() {  # par_return <id>: the task goes back into the pool (no current task, loop files committed, runtime idle)
  rm -f "$TASK_FILE"
  commit_state "returned $1"
  relay_runtime checkpoint idle "${task:-$1}" "$TEST_CMD" || exit 1
}

par_integrate() {  # par_integrate <id> <provider> <dir> <branch> <rc>: merge, test and review one finished lane. 0 when the work was merged and reviewed.
  local id=$1 prov=$2 dir=$3 branch=$4 rc=$5 n ident=()
  git config user.email >/dev/null 2>&1 || ident=(-c user.name="Agent Relay" -c user.email="agent-relay@localhost")
  cp "$dir"/relay-provider-*.limit . 2>/dev/null
  builder_said=$(cat "$dir/.relay-lane-said" 2>/dev/null)
  if [ "$rc" -eq 75 ]; then log "round $round — $id: $prov is out of usage; the task stays open"; return 1; fi
  if [ "$rc" -ne 0 ]; then par_failed "$id" "$prov could not finish the build (exit $rc)"; return 1; fi
  cp relay-pick.py "$dir/" 2>/dev/null        # apply_builder_commit asks it which listed files may hold secrets
  relay_runtime lane-stage "$id" integrating >/dev/null 2>&1
  (cd "$dir" && task="$id" apply_builder_commit)
  if [ -d "$dir/relay-requests" ]; then mkdir -p relay-requests; cp -n "$dir"/relay-requests/*.json relay-requests/ 2>/dev/null; fi
  n=$(git rev-list --count "HEAD..$branch" 2>/dev/null || echo 0)
  if [ "$n" -eq 0 ] && ! grep -q '^BLOCKED:' <<<"$builder_said"; then par_failed "$id" "the builder made no commit"; return 1; fi
  # the task becomes the current task of the main tree, as in a serial round
  python relay-parallel.py task . "$id" > "$TASK_FILE" || { log "round $round — $id: its task file is gone"; rm -f "$TASK_FILE"; return 1; }
  task=$(sed -n 2p "$TASK_FILE" | tr -d '\r'); task_path=$(sed -n 1p "$TASK_FILE" | tr -d '\r')
  rm -f "$REVIEW_FILE"; if [ -f ".relay/lane-feedback/$id.md" ]; then cp ".relay/lane-feedback/$id.md" "$REVIEW_FILE"; fi
  cp "$dir/relay-builder.identity" relay-builder.identity 2>/dev/null || : > relay-builder.identity
  rm -f "$COMMIT_FILE"
  commit_state "dispatch $task"
  before=$(git rev-parse HEAD)
  relay_runtime checkpoint building "$task" "$TEST_CMD" || exit 1
  handle_requests
  # the build is recorded as a builder call of this task, so the reviewer rules (a different model from every builder) can see who built it
  local bin model call=""
  case "$prov" in codex) bin=${CODEX_BIN:-codex};; copilot) bin=${COPILOT_BIN:-copilot};; *) bin=${OPENCODE_BIN:-opencode};; esac
  model=$(awk -F'|' -v p="$prov" '$1 == p { m = $2 } END { print m }' "$dir/relay-builder.identity" 2>/dev/null | tr -d '\r')
  # Copilot offers only "auto" on many accounts (it picks the model itself and does not say which). That is recorded under its own name, not as an unknown model:
  # the reviewer (a different provider) can still tell it did not build the work, and the dashboard shows it as chosen automatically.
  if [ "$prov" = copilot ] && { [ -z "$model" ] || [ "$model" = auto ]; }; then model=copilot-auto; fi
  if [ -f relay-runtime.py ]; then
    call=$(RELAY_ACCESS_CLI="$(relay_cli_path "$bin")" relay_runtime begin builder "$prov" "${model:-auto}" "relay-live-$prov.log" | tr -d '\r')       || { par_return "$id"; par_failed "$id" "the routing policy refused the $prov build"; return 1; }
  fi
  if [ "$n" -gt 0 ] && ! git "${ident[@]}" merge --no-ff --no-edit -m "relay: merge $id ($prov build)" "$branch" >/dev/null 2>&1; then
    git merge --abort >/dev/null 2>&1
    [ -z "$call" ] || relay_runtime finish "$call" 0 interrupted >/dev/null
    log "round $round — $id conflicts with work merged earlier this round; it is redone on the new base"
    par_return "$id"; return 1
  fi
  [ -z "$call" ] || relay_runtime finish "$call" 0 success >/dev/null
  handle_requests wait
  after=$(git rev-parse HEAD)
  log "round $round — $task — $prov builder: merged $(git rev-list --count "$before..$after") commit(s); running the full suite for the review"
  relay_runtime checkpoint testing "$task" "$TEST_CMD" || exit 1
  if ! verify_round; then
    git reset -q --hard "$before"
    mkdir -p .relay/lane-feedback
    printf 'failed reviews: 1\n1. After merging this task the project tests failed. Fix them. Last lines: %s\n' "$(tail -n 8 "$TEST_LOG" | tr '\n\r' '  ')" > ".relay/lane-feedback/$id.md"
    par_return "$id"; par_failed "$id" "the project tests failed after merging"
    return 1
  fi
  review_round || exit 1       # a failed review stops the relay, as in a serial round
  mkdir -p .relay/lane-feedback
  if [ -f "$TASK_FILE" ]; then   # open AUTO gates remain: the feedback goes to the next lane of this task, which starts from a fresh round
    if [ -f "$REVIEW_FILE" ]; then cp "$REVIEW_FILE" ".relay/lane-feedback/$id.md"; fi
    par_return "$id"
  else rm -f ".relay/lane-feedback/$id.md" ".relay/lane-fails/$id" ".relay/handoff/$id.md" ".relay/handoff/$id.patch"; fi
  return 0
}

# ---- side lanes: while ONE builder works a task in the main copy, idle builders take other tasks (settings: sideLanes) -------------------------------------
# side_start runs just before the main builder starts; side_finish runs after the main task is reviewed and merges, tests and reviews each side lane one at a time.
# The main builder is never waited for here and never slowed down: the lanes build in their own worktrees, and the suite runs only when the main round is over.
SIDE_PIDS=(); SIDE_IDS=(); SIDE_PROVS=(); SIDE_DIRS=(); SIDE_BRANCHES=()

side_start() {
  [ "${#SIDE_PIDS[@]}" -eq 0 ] || return 0        # lanes from an earlier round still wait for the main task to close: no new ones until they are merged
  [ "${S_MODE:-serial}" = parallel ] || return 0
  local mode=${S_SIDE_MODE:-low-usage} max=${S_SIDE_MAX:-2} main main_id=${task%% *} w workers="" count=0 line lanes=() id prov dir branch prompt
  [ "$mode" != off ] && [ -n "${TEST_CMD:-}" ] || return 0
  main=${TASK_BUILDER_PROVIDER:-${S_BUILDER_PROVIDER:-codex}}
  if [ "$mode" = low-usage ] && ! provider_near "$main"; then return 0; fi                   # the main builder has enough usage: it goes on alone
  if provider_near claude || ! provider_ready claude; then log "round $round — side lanes skipped: Claude (the dispatcher and reviewer) is close to its limit"; return 0; fi
  for w in $(par_workers); do
    [ "$w" = "$main" ] && continue
    count=$((count + 1)); [ "$count" -le "$max" ] && workers="$workers $w"
  done
  workers=${workers# }
  [ -n "$workers" ] || return 0
  par_memory "$(wc -w <<<"$workers")" 1 || { log "round $round — side lanes wait for memory"; return 0; }          # the main builder already runs: a side lane starts only if it fits
  set -- $workers; [ "${PAR_ALLOWED:-$#}" -ge "$#" ] || workers=$(printf '%s ' "${@:1:$PAR_ALLOWED}"); workers=${workers% }
  [ "$(python relay-parallel.py side-count . "$main_id" | tr -d '\r')" -ge 1 ] || return 0
  mkdir -p .relay; : > .relay/side-plan.txt
  prompt=$(python relay-parallel.py side-prompt . "$workers" "$main_id" | tr -d '\r') || return 0
  LAST_OUT=""
  claude_run dispatcher "$prompt" || { log "round $round — side lanes: the dispatcher could not plan"; return 0; }
  printf '%s' "$LAST_OUT" | python relay-parallel.py side-plan . "$workers" "$main_id" | tr -d '\r' > .relay/side-plan.txt
  [ -s .relay/side-plan.txt ] || { log "round $round — side lanes: nothing to hand to $workers beside $task"; return 0; }
  par_sweep
  mapfile -t lanes < .relay/side-plan.txt
  for line in "${lanes[@]}"; do
    line=${line%$'\r'}; id=${line%%|*}; prov=${line##*|}
    dir="$(par_lanes_root)/$id"; branch=$(par_branch "$id")
    if ! par_prepare "$id" "$dir" "$branch" "$prov"; then log "round $round — side lane $id: could not prepare its worktree"; par_cleanup_lane "$id"; continue; fi
    [ "$prov" = codex ] || par_count_call "$prov"
    log "round $round — side lane: $id goes to $prov while $main builds $task ($mode)"
    ( RELAY_LIVE_DIR="$PWD" AGENT_TIMEOUT=$(( ${S_SIDE_WAIT:-60} * 60 )) par_lane_build "$id" "$prov" "$dir" "$PWD/$LOG" ) &
    SIDE_PIDS+=($!); SIDE_IDS+=("$id"); SIDE_PROVS+=("$prov"); SIDE_DIRS+=("$dir"); SIDE_BRANCHES+=("$branch")
  done
  return 0
}

side_finish() {
  local i rc merged=0
  [ "${#SIDE_PIDS[@]}" -gt 0 ] || return 0
  # merging a lane makes it the current task of the main tree: while the main task is still open (it has CURRENT_TASK.md and the review's feedback), the lanes wait
  if [ -s "$TASK_FILE" ]; then log "round $round — side lanes wait: the main task is not closed yet"; return 0; fi
  log "round $round — waiting for ${#SIDE_PIDS[@]} side lane(s), then each is merged, tested and reviewed on its own"
  for i in "${!SIDE_PIDS[@]}"; do
    wait "${SIDE_PIDS[$i]}"; rc=$?
    [ "$rc" -ne 0 ] || relay_runtime lane-built "${SIDE_IDS[$i]}" >/dev/null 2>&1
    if par_integrate "${SIDE_IDS[$i]}" "${SIDE_PROVS[$i]}" "${SIDE_DIRS[$i]}" "${SIDE_BRANCHES[$i]}" "$rc"; then merged=$((merged + 1)); fi
    par_cleanup_lane "${SIDE_IDS[$i]}"
  done
  if [ "$merged" -gt 0 ]; then stalls=0; fi
  SIDE_PIDS=(); SIDE_IDS=(); SIDE_PROVS=(); SIDE_DIRS=(); SIDE_BRANCHES=()
  return 0
}

parallel_round() {  # 0 when a parallel round ran, 1 when it cannot (the caller then runs one task the normal way)
  local workers lanes=() line id prov dir branch i merged=0 pids=() ids=() provs=() dirs=() branches=() rcs=()
  [ -n "${TEST_CMD:-}" ] || return 1
  if [ -n "$(python relay-parallel.py serial-first . | tr -d '\r')" ]; then
    log "round $round — unfinished parallel work needs serial repair before new lanes"
    return 1
  fi
  par_recover
  if [ "$par_recovered" -gt 0 ]; then log "round $round — $par_recovered interrupted lane(s) were recovered and reviewed; new lanes start next round"; return 0; fi
  workers=$(par_workers)
  set -- $workers
  if [ "$#" -lt 2 ]; then log "round $round — parallel mode needs two available builders (have: ${workers:-none}); one task at a time this round"; return 1; fi
  par_sweep
  # the dispatcher costs an AI call: ask it only when two or more tasks could start now
  if [ "$(python relay-parallel.py count . | tr -d '\r')" -lt 2 ]; then log "round $round — fewer than two tasks can start now; one task at a time this round"; return 1; fi
  # memory first: it costs nothing, and the dispatcher's AI call is not spent on a round that cannot start
  par_memory "$#" || { log "round $round — one task at a time this round"; return 1; }
  log "round $round — parallel mode: the dispatcher plans a round for $workers"
  par_plan "$workers" || { log "round $round — no two tasks can be built together right now; one task at a time this round"; return 1; }
  mapfile -t lanes < .relay/parallel-plan.txt
  [ "${#lanes[@]}" -le "$PAR_ALLOWED" ] || lanes=("${lanes[@]:0:$PAR_ALLOWED}")        # the lanes that do not fit in memory are planned again in a later round
  for line in "${lanes[@]}"; do
    line=${line%$'\r'}; id=${line%%|*}; prov=${line##*|}
    dir="$(par_lanes_root)/$id"; branch=$(par_branch "$id")
    if ! par_prepare "$id" "$dir" "$branch" "$prov"; then log "round $round — $id: could not prepare its worktree"; par_cleanup_lane "$id"; continue; fi
    [ "$prov" = codex ] || par_count_call "$prov"
    log "round $round — $id: $prov builds in its own worktree"
    ( RELAY_LIVE_DIR="$PWD" par_lane_build "$id" "$prov" "$dir" "$PWD/$LOG" ) &
    pids+=($!); ids+=("$id"); provs+=("$prov"); dirs+=("$dir"); branches+=("$branch")
  done
  [ "${#pids[@]}" -gt 0 ] || return 1
  par_watch_start "${#pids[@]}"
  for i in "${!pids[@]}"; do wait "${pids[$i]}"; rcs[$i]=$?; [ "${rcs[$i]}" -ne 0 ] || relay_runtime lane-built "${ids[$i]}" >/dev/null 2>&1; done
  par_watch_end
  for i in "${!ids[@]}"; do
    if par_integrate "${ids[$i]}" "${provs[$i]}" "${dirs[$i]}" "${branches[$i]}" "${rcs[$i]}"; then merged=$((merged + 1)); fi
    par_cleanup_lane "${ids[$i]}"
  done
  if [ "$merged" -eq 0 ]; then
    stalls=$((stalls + 1)); log "round $round — no lane produced reviewed work ($stalls of $MAX_STALLS)"
    if [ "$stalls" -ge "$MAX_STALLS" ]; then log "stalled: $MAX_STALLS rounds in a row without new work — stopping"; exit 2; fi
  else stalls=0; fi
  return 0
}
