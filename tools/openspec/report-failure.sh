# Sourced by the reusable workflow openspec-archive.yml (Frazzled-Productions/.github).
# Defines LOG (append command output to it), report_failure <what> <why> [log_file] (reports the
# failure without exiting, using log_file or LOG), and fail <what> <why> (calls report_failure and
# exits 1): opens an issue labelled "openspec" titled
# "OpenSpec archive failed: <what>" (or, when one is open, edits its body in place with the newest failure
# and the count of failed runs, adding no comment, so a repeat sends no new notice: .github #45), starting
# with the real error lines
# (tools/openspec/failure_lines.py), then ends the step's output with the "Why the OpenSpec archive failed"
# block (the reason and those lines as ::error:: annotations, the issue link) and exits 1. The block is
# last so the real error is the end of the log, never the step's echoed script (roast-conductor #186).
# Needs GH_TOKEN, GITHUB_REPOSITORY, RUN_URL and python3; BASE names the base branch (default main).
LOG=$(mktemp)
OPENSPEC_TOOLS_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

report_failure() {
  local what=$1 why=$2 log_file=${3:-$LOG} title="OpenSpec archive failed: $1" body existing errors link budget w marker runs
  errors=$(python3 "$OPENSPEC_TOOLS_DIR/failure_lines.py" text "$log_file")
  # GitHub refuses an issue body over 65536 characters: the full output gets what the rest leaves.
  budget=$((58000 - ${#errors} - ${#why}))
  [ "$budget" -gt 1000 ] || budget=1000
  # shellcheck disable=SC2016 # the backticks are Markdown, not command substitution
  body=$(printf '%s\n\n## Why it failed\n\n%s\n\n````\n%s\n````\n\nRun: %s\n\n<details><summary>Full output</summary>\n\n```\n%s\n```\n</details>\n\n%s\n' \
    "The OpenSpec archive bot could not archive \`$what\` after it merged to ${BASE:-main}." "$why" "$errors" "$RUN_URL" \
    "$(grep -v '^✓ ' "$log_file" | tail -c "$budget")" \
    'Common causes: an unticked task in the change'"'"'s tasks.md (tick it if done, else move it to an issue and tick it as moved); a new capability'"'"'s delta with no "## Purpose"; a MODIFIED requirement whose title no longer matches main. Fix it on a branch (AGENTS.md in this repository, section "OpenSpec") and merge the fix: the bot archives on that merge and closes this issue. Use "Run workflow" on the OpenSpec archive workflow to retry without a change.')
  gh label create openspec --color 0E8A16 --description "OpenSpec specs and the archive bot" >/dev/null 2>&1 || true
  # The title is passed to jq as data (--arg), never spliced into the filter.
  existing=$(gh issue list --state open --label openspec --limit 100 --json number,title \
    | jq -r --arg t "$title" '.[] | select(.title == $t) | .number' | head -1)
  # The failed-run count rides in a hidden marker at the end of the body; an issue opened before the
  # marker existed counts as one earlier run.
  marker='<!-- openspec-archive-failed-runs: %s -->'
  if [ -n "$existing" ]; then
    runs=$(gh issue view "$existing" --json body --jq .body 2>/dev/null \
      | sed -n -E 's/.*<!-- openspec-archive-failed-runs: ([0-9]+) -->.*/\1/p' | tail -n 1)
    runs=$(( ${runs:-1} + 1 ))
    body=$(printf "**Failed runs so far: %s.** The newest failure is below; each later failing run edits this issue instead of commenting.\n\n%s\n\n$marker" \
      "$runs" "$body" "$runs")
    if link=$(gh issue edit "$existing" --body "$body" 2>&1); then
      link="https://github.com/$GITHUB_REPOSITORY/issues/$existing"
    else
      link="Could not open or update the issue: $(tr '\n' ' ' <<< "$link")"
    fi
  else
    body=$(printf "%s\n\n$marker" "$body" 1)
    if link=$(gh issue create --title "$title" --label openspec --body "$body" 2>&1) && [ -n "$link" ]; then
      link=$(tail -n 1 <<< "$link") # gh prints the URL last
    else
      link="Could not open or update the issue: $(tr '\n' ' ' <<< "$link")"
    fi
  fi
  echo
  echo "==== Why the OpenSpec archive failed ===="
  if ! python3 "$OPENSPEC_TOOLS_DIR/failure_lines.py" annotations "$log_file" "$why"; then
    w=${why//%/%25}; w=${w//$'\r'/%0D}; w=${w//$'\n'/%0A}
    echo "::error::$w"
  fi
  echo "Issue: $link"
  echo "The script printed at the start of each step is its source, not output."
}

fail() {
  report_failure "$1" "$2" "${3:-$LOG}"
  exit 1
}
