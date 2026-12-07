#!/usr/bin/env bash
# Çalışmanın güncellediği durum ve arşiv dosyalarını depoya işler.
set -euo pipefail
msg="${1:-otomatik güncelleme}"
git config user.name "konu-takip-bot"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
for d in state arsiv; do
  if [ -e "$d" ]; then git add -A -- "$d"; fi
done
if git diff --cached --quiet; then
  echo "Kaydedilecek değişiklik yok"
  exit 0
fi
git commit -q -m "$msg"
remote="https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"
for i in 1 2 3 4 5; do
  if git push -q "$remote" "HEAD:${GITHUB_REF_NAME}"; then
    echo "Kaydedildi"
    exit 0
  fi
  git pull -q --rebase -X theirs "$remote" "${GITHUB_REF_NAME}" || { git rebase --abort || true; }
  sleep $((i * 5))
done
echo "Kaydedilemedi" >&2
exit 1
