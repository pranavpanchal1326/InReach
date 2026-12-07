#!/usr/bin/env bash
#
# §9.9 — "retain 7 daily + 4 weekly".
#
# The blueprint's snippet uploads and never deletes, which on a free account is
# a quota failure a few months out. This is the missing half.
#
# Keep:
#   · every backup from the last 7 days
#   · the Monday backup from each of the last 4 weeks
#   · nothing else
#
# Deliberately conservative in one way: it refuses to delete when it cannot see
# at least one backup it would keep. A pruner that empties the store because a
# date parse went wrong is worse than a pruner that does nothing.
set -euo pipefail

: "${GH_TOKEN:?GH_TOKEN is not set}"
DRY="${DRY_RUN:-0}"
TODAY="$(date -u +%s)"

mapfile -t TAGS < <(gh release list --limit 200 --json tagName -q '.[].tagName' | grep -E '^backup-[0-9]{4}-[0-9]{2}-[0-9]{2}$' | sort -r)

if [ "${#TAGS[@]}" -eq 0 ]; then
  echo "prune  no backup releases found; nothing to do"
  exit 0
fi

keep=()
drop=()
weeks_kept=()

for tag in "${TAGS[@]}"; do
  day="${tag#backup-}"
  epoch="$(date -u -d "$day" +%s 2>/dev/null || echo 0)"
  if [ "$epoch" = "0" ]; then
    echo "prune  skipping $tag: unparseable date"
    continue
  fi
  age_days=$(( (TODAY - epoch) / 86400 ))
  dow="$(date -u -d "$day" +%u)"          # 1 = Monday
  week="$(date -u -d "$day" +%G-%V)"      # ISO year-week

  if [ "$age_days" -le 7 ]; then
    keep+=("$tag")                        # the 7 daily
  elif [ "$dow" = "1" ] && [ "$age_days" -le 35 ] && [[ ! " ${weeks_kept[*]:-} " =~ [[:space:]]${week}[[:space:]] ]]; then
    keep+=("$tag")                        # one of the 4 weekly
    weeks_kept+=("$week")
  else
    drop+=("$tag")
  fi
done

echo "prune  keeping ${#keep[@]}: ${keep[*]:-none}"
echo "prune  dropping ${#drop[@]}: ${drop[*]:-none}"

if [ "${#keep[@]}" -eq 0 ]; then
  echo "prune  refusing to delete anything: nothing would be kept" >&2
  exit 1
fi

for tag in "${drop[@]:-}"; do
  [ -n "$tag" ] || continue
  if [ "$DRY" = "1" ]; then
    echo "prune  would delete $tag"
  else
    gh release delete "$tag" --yes --cleanup-tag
    echo "prune  deleted $tag"
  fi
done
