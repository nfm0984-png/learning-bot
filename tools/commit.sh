#!/usr/bin/env bash
# Commit data + site and push with pull --rebase retries (never force-push).
set -u
MSG="$1"
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add data docs
if git diff --staged --quiet; then echo "nothing to commit"; exit 0; fi
git commit -q -m "$MSG $(date -u +%Y-%m-%dT%H:%M:%SZ)"
for i in 1 2 3 4 5; do
  if git pull --rebase -q origin main && git push -q origin HEAD:main; then echo "pushed (attempt $i)"; exit 0; fi
  git rebase --abort 2>/dev/null || true
  sleep $((i * 7))
done
echo "push failed"; exit 1
