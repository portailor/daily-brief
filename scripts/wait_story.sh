#!/usr/bin/env bash
# 오늘의 풀어 쓴 글이 올 때까지 기다린다. 사용: wait_story.sh <HHMM 한국시간>
# 공개 기록에 남으므로 글 내용은 찍지 않는다.
set -uo pipefail
until_kst=$((10#${1:-0740}))
day=${STORY_DAY:-$(TZ=Asia/Seoul date +%Y-%m-%d)}
f="story/세줄브리프/stories/$day.json"
new=$(python -c "import json; print(json.load(open('data/outbox.json', encoding='utf-8')).get('is_new'))" 2>/dev/null || true)
if [ "$new" = "False" ]; then echo "새 소식이 없는 날 — 기다리지 않음"; exit 0; fi
while [ ! -f "$f" ] && [ $((10#$(TZ=Asia/Seoul date +%H%M))) -lt "$until_kst" ]; do
  sleep "${STORY_PAUSE:-20}"
  git -C story fetch -q --depth 1 origin HEAD && git -C story reset -q --hard FETCH_HEAD || true
done
if [ -f "$f" ]; then echo "글 있음"; else echo "글 없음 — 숫자 요약으로 보냅니다"; fi
