CREATE TABLE subscribers (
  id TEXT PRIMARY KEY,              -- uuid
  key TEXT UNIQUE NOT NULL,         -- 열쇠 43자
  email TEXT UNIQUE,                -- 소문자로 저장, NULL 가능(알림만)
  email_status TEXT,                -- 'pending' | 'active' | NULL
  push_json TEXT,                   -- PushSubscription JSON, NULL 가능
  name TEXT,                        -- VIP만 (운영자·친구 이름)
  unlimited INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE TABLE devices (
  id TEXT PRIMARY KEY, subscriber_id TEXT NOT NULL, created_at TEXT NOT NULL, last_seen TEXT NOT NULL
);
CREATE TABLE tokens (               -- 일회용: confirm / recover / unsubscribe
  token TEXT PRIMARY KEY, subscriber_id TEXT NOT NULL, purpose TEXT NOT NULL, expires_at TEXT NOT NULL
);
CREATE TABLE rejections (subscriber_id TEXT NOT NULL, day TEXT NOT NULL, count INTEGER NOT NULL,
  PRIMARY KEY (subscriber_id, day));
CREATE TABLE sends (day TEXT PRIMARY KEY, sent_at TEXT NOT NULL);
CREATE TABLE rate_limits (key TEXT PRIMARY KEY, count INTEGER NOT NULL, window_start TEXT NOT NULL); -- 메일 신청 횟수 제한 (KV 쓰기 한도를 아끼려고 D1)
-- 구독자별 기기·토큰 조회와 날짜별 거절 집계·정리가 전체를 훑지 않게
CREATE INDEX IF NOT EXISTS idx_devices_subscriber ON devices(subscriber_id);
CREATE INDEX IF NOT EXISTS idx_tokens_subscriber_purpose ON tokens(subscriber_id, purpose);
CREATE INDEX IF NOT EXISTS idx_rejections_day ON rejections(day);
