"""대화 기억 - Redis 최근 N턴(기본 3) + 누적 요약.

- 최근 턴 : 프롬프트에 그대로 넣는다. N개를 넘으면 가장 오래된 턴이 밀려나고,
  밀려난 턴은 누적 요약에 합친다 (요약 갱신은 응답 뒤 비동기 - app/graph/nodes.py persist)
- Redis 가 비면(TTL 만료·재시작) MySQL 원본에서 다시 채운다
"""

from __future__ import annotations

import redis

from app.config import Settings
from app.schemas import ConversationSummary, Turn
from app.store import AppStore


class ChatMemory:
    def __init__(self, settings: Settings, store: AppStore, client: redis.Redis | None = None) -> None:
        self.s = settings
        self.store = store
        self.r = client or redis.Redis.from_url(settings.redis_url.get_secret_value(), decode_responses=True)

    def _turns_key(self, thread_id: str) -> str:
        return f"gsre:{self.s.app_env}:chat:{thread_id}:turns"

    def _summary_key(self, thread_id: str) -> str:
        return f"gsre:{self.s.app_env}:chat:{thread_id}:summary"

    def load(self, thread_id: str) -> tuple[list[Turn], ConversationSummary]:
        raw_turns = self.r.lrange(self._turns_key(thread_id), 0, -1)
        raw_summary = self.r.get(self._summary_key(thread_id))
        if not raw_turns and not raw_summary:
            turns, summary = self.store.load_for_recovery(thread_id, self.s.chat_recent_turns)
            summary = summary or ConversationSummary()
            if turns:
                self._write(thread_id, turns, summary)
            return turns, summary
        turns = [Turn.model_validate_json(t) for t in raw_turns]
        summary = ConversationSummary.model_validate_json(raw_summary) if raw_summary else ConversationSummary()
        return turns, summary

    def push_turn(self, thread_id: str, turn: Turn) -> Turn | None:
        """턴 추가. 최근 N턴을 넘어 밀려난 턴이 있으면 반환 (요약에 합칠 대상)."""
        key = self._turns_key(thread_id)
        pipe = self.r.pipeline()
        pipe.rpush(key, turn.model_dump_json())
        pipe.llen(key)
        _, length = pipe.execute()
        evicted = None
        if length > self.s.chat_recent_turns:
            raw = self.r.lpop(key)
            evicted = Turn.model_validate_json(raw) if raw else None
        self.r.expire(key, self.s.chat_ttl_sec)
        return evicted

    def save_summary(self, thread_id: str, summary: ConversationSummary) -> None:
        self.r.set(self._summary_key(thread_id), summary.model_dump_json(), ex=self.s.chat_ttl_sec)
        self.store.save_summary(thread_id, summary)

    def clear(self, thread_id: str) -> None:
        """단기 기억(최근 턴·요약) 삭제 - 원본은 MySQL 에 남는다."""
        self.r.delete(self._turns_key(thread_id), self._summary_key(thread_id))

    def _write(self, thread_id: str, turns: list[Turn], summary: ConversationSummary) -> None:
        key = self._turns_key(thread_id)
        pipe = self.r.pipeline()
        pipe.delete(key)
        for t in turns[-self.s.chat_recent_turns:]:
            pipe.rpush(key, t.model_dump_json())
        pipe.expire(key, self.s.chat_ttl_sec)
        pipe.set(self._summary_key(thread_id), summary.model_dump_json(), ex=self.s.chat_ttl_sec)
        pipe.execute()
