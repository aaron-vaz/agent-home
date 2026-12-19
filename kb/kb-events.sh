#!/usr/bin/env bash
# Sourced library, functions only: sets no option on the caller and never fails it.
# kb_event appends one 14-column TSV row to the events log; kb_now_ms prints epoch milliseconds.
# Env: KB_EVENTS=off disables, KB_EVENTS_LOG overrides the path, KB_EVENT_ACTOR, KB_SESSION_ID,
# KB_LEARN_CHILD, CLAUDECODE pick defaults, KB_EVENTS_TS fixes the timestamp (tests).

_KB_EV_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]:-}")/.." 2>/dev/null && pwd -P) || _KB_EV_ROOT=""

kb_now_ms() {
  local t=${EPOCHREALTIME:-}
  if [[ -n $t ]]; then
    t=${t/[.,]/}
    printf '%s\n' "${t%???}"
    return 0
  fi
  if command -v perl >/dev/null 2>&1; then
    t=$(perl -MTime::HiRes=time -e 'printf "%d\n", time*1000' 2>/dev/null) || t=""
    if [[ $t == [0-9]* ]]; then
      printf '%s\n' "$t"
      return 0
    fi
  fi
  printf '%s000\n' "$(date +%s)"
}

# Sets _KB_EV_OUT: control characters become spaces, empty becomes "-", at most $2 characters (0 = no cap).
_kb_ev_text() {
  local v=${1:-}
  if [[ ${2:-0} -gt 0 ]]; then
    v=${v:0:$2}
  fi
  case $v in
    *[!A-Za-z0-9._:,/=+@%#" "-]*) v=$(printf '%s' "$v" | LC_ALL=C tr '\000-\037\177' ' ') ;;
  esac
  [[ -n $v ]] || v=-
  _KB_EV_OUT=$v
}

# Sets _KB_EV_OUT: characters outside [A-Za-z0-9_-] deleted, first 12 kept, empty becomes "-".
_kb_ev_id() {
  local v=${1:-}
  case $v in
    *[!A-Za-z0-9_-]*) v=$(printf '%s' "$v" | LC_ALL=C tr -cd 'A-Za-z0-9_-') ;;
  esac
  v=${v:0:12}
  [[ -n $v ]] || v=-
  _KB_EV_OUT=$v
}

# Sets _KB_EV_OUT: digits only (leading zeros dropped, over 18 digits is bad), else 0.
_kb_ev_num() {
  local v=${1:-}
  case $v in
    '' | *[!0-9]*) v=0 ;;
  esac
  while [[ $v == 0?* ]]; do
    v=${v#0}
  done
  if [[ ${#v} -gt 18 ]]; then
    v=0
  fi
  _KB_EV_OUT=$v
}

# Sets _KB_EV_OUT: comma or space separated "slug" or "slug:p", at most 50 kept.
_kb_ev_slugs() {
  local raw=${1:-} s tok out='' count=0 priv
  local -a parts
  local IFS=' '
  _KB_EV_OUT=-
  [[ -n $raw ]] || return 0
  s=$(printf '%s' "$raw" | LC_ALL=C tr '\000-\037\177,' ' ' | LC_ALL=C tr -cd 'A-Za-z0-9._: -') || s=""
  parts=()
  read -r -a parts <<<"$s" || true
  for tok in ${parts[@]+"${parts[@]}"}; do
    priv=""
    if [[ $tok == *:p ]]; then
      priv=":p"
      tok=${tok%:p}
    fi
    tok=${tok//:/}
    [[ -n $tok ]] || continue
    [[ $count -lt 50 ]] || break
    count=$((count + 1))
    out=${out:+$out,}$tok$priv
  done
  [[ -z $out ]] || _KB_EV_OUT=$out
}

# Returns 0 when the log path (parent resolved through its deepest existing directory) is inside the clone.
_kb_ev_in_clone() {
  local p=$1 dir leaf probe rest='' resolved
  [[ -n $_KB_EV_ROOT ]] || return 0
  [[ $p == /* ]] || p=${PWD:-/}/$p
  dir=${p%/*}
  leaf=${p##*/}
  [[ -n $dir ]] || dir=/
  probe=$dir
  while [[ ! -d $probe && $probe != / ]]; do
    rest=/${probe##*/}$rest
    probe=${probe%/*}
    [[ -n $probe ]] || probe=/
  done
  case "$rest/$leaf" in
    */../* | */..) return 0 ;;
  esac
  resolved=$(cd -P "$probe" 2>/dev/null && pwd -P) || return 0
  p=${resolved%/}$rest/$leaf
  [[ $p == "$_KB_EV_ROOT" || $p == "$_KB_EV_ROOT"/* ]]
}

_kb_ev_run() {
  local IFS=$' \t\n'
  local event=${1:-} kind=${2:-} status=${3:-} ms=${4:-} n=${5:-} slugs=${6:-} detail=${7:-}
  local session=${8:-} agent=${9:-} project=${10:-} harness=${11:-} actor=${12:-}
  local log base ts f_kind f_project f_harness f_session f_agent f_ms f_n f_slugs f_detail

  [[ ${KB_EVENTS:-} != off ]] || return 0
  case $event in push | guard | search | open | hook) ;; *) return 0 ;; esac
  case $status in ok | empty | late | partial | timeout | error | skipped) ;; *) return 0 ;; esac

  if [[ -z $actor ]]; then
    case ${KB_EVENT_ACTOR:-} in
      agent | cli | hook | reviewer | monitor) actor=$KB_EVENT_ACTOR ;;
      *)
        if [[ -n ${KB_LEARN_CHILD+x} ]]; then
          actor=reviewer
        elif [[ -n ${KB_SESSION_ID:-} ]]; then
          actor=agent
        else
          actor=cli
        fi
        ;;
    esac
  fi
  case $actor in agent | cli | hook | reviewer | monitor) ;; *) return 0 ;; esac

  log=${KB_EVENTS_LOG:-}
  if [[ -z $log ]]; then
    base=${XDG_STATE_HOME:-}
    if [[ -z $base ]]; then
      [[ -n ${HOME:-} ]] || return 0
      base=$HOME/.local/state
    fi
    log=$base/mnemosyne/monitor/events.log
  fi
  ! _kb_ev_in_clone "$log" || return 0

  ts=${KB_EVENTS_TS:-}
  [[ -n $ts ]] || ts=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  _kb_ev_text "$ts" 0
  ts=$_KB_EV_OUT
  _kb_ev_text "$kind" 0
  f_kind=$_KB_EV_OUT
  _kb_ev_text "$project" 0
  f_project=$_KB_EV_OUT
  if [[ -z $harness && -n ${CLAUDECODE:-} ]]; then
    harness=claude
  fi
  _kb_ev_text "$harness" 0
  f_harness=$_KB_EV_OUT
  _kb_ev_id "${session:-${KB_SESSION_ID:-}}"
  f_session=$_KB_EV_OUT
  _kb_ev_id "$agent"
  f_agent=$_KB_EV_OUT
  _kb_ev_num "$ms"
  f_ms=$_KB_EV_OUT
  _kb_ev_num "$n"
  f_n=$_KB_EV_OUT
  _kb_ev_slugs "$slugs"
  f_slugs=$_KB_EV_OUT
  _kb_ev_text "$detail" 120
  f_detail=$_KB_EV_OUT

  if [[ ! -e $log ]]; then
    (
      umask 077
      mkdir -p -- "${log%/*}" && : >>"$log"
    ) || return 0
  fi
  printf '%s\t1\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "$ts" "$event" "$f_kind" "$actor" "$f_harness" "$f_session" "$f_agent" "$f_project" \
    "$status" "$f_ms" "$f_n" "$f_slugs" "$f_detail" >>"$log"
}

# kb_event EVENT KIND STATUS MS N SLUGS DETAIL [SESSION] [AGENT] [PROJECT] [HARNESS] [ACTOR]
kb_event() {
  { _kb_ev_run "$@" || true; } 2>/dev/null
  return 0
}
