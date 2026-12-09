-- =====================================================================
-- gsre_app : AI 채팅 애플리케이션 DB (대화 전체 적재, SQL 실행 이력, 평가, 검증 SQL 원본)
--  - 최근 3턴·누적 요약은 Redis, 여기는 전체 원본 (Redis 가 비면 여기서 다시 채움)
-- =====================================================================
CREATE DATABASE IF NOT EXISTS gsre_app DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE gsre_app;

CREATE TABLE conversation (
    thread_id       VARCHAR(64)   NOT NULL COMMENT '대화 ID (LangGraph thread_id)',
    user_id         VARCHAR(100)  NOT NULL COMMENT '질문자 = 승인자',
    title           VARCHAR(200)  NULL     COMMENT '첫 질문 요약',
    summary_json    JSON          NULL     COMMENT '누적 요약 스냅샷 (Redis 요약과 같은 구조)',
    deleted_at      DATETIME(3)   NULL     COMMENT '사용자 삭제 시각 (soft delete - 목록·조회에서 숨김, 이력·평가는 보존)',
    created_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    updated_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (thread_id),
    KEY ix_conversation_user (user_id, deleted_at, updated_at)
) COMMENT='대화';

CREATE TABLE chat_message (
    message_id      BIGINT        NOT NULL AUTO_INCREMENT,
    thread_id       VARCHAR(64)   NOT NULL,
    turn_no         INT           NOT NULL COMMENT '대화 안 턴 순번 (1부터)',
    role            VARCHAR(16)   NOT NULL COMMENT 'user / assistant',
    content         MEDIUMTEXT    NOT NULL COMMENT '원 질문 또는 최종 답변',
    rewritten       TEXT          NULL     COMMENT '보완된 독립 질문 (user)',
    run_id          BIGINT        NULL     COMMENT '이 답변의 SQL 실행 (assistant)',
    created_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (message_id),
    KEY ix_chat_message_thread (thread_id, turn_no)
) COMMENT='전체 대화 (원본)';

CREATE TABLE sql_run (
    run_id          BIGINT        NOT NULL AUTO_INCREMENT,
    thread_id       VARCHAR(64)   NOT NULL,
    turn_no         INT           NOT NULL,
    user_id         VARCHAR(100)  NOT NULL,
    question        TEXT          NOT NULL COMMENT '보완된 질문',
    generated_sql   MEDIUMTEXT    NULL     COMMENT '모델이 만든 SQL',
    executed_sql    MEDIUMTEXT    NULL     COMMENT '실제 실행한 SQL (승인 때 수정 반영, LIMIT 포함)',
    path            VARCHAR(16)   NOT NULL COMMENT 'reuse / adapt / generate',
    vetted_id       VARCHAR(64)   NULL     COMMENT '재사용·참고한 검증 SQL',
    approval        VARCHAR(16)   NOT NULL COMMENT 'auto / approved / edited',
    row_count       INT           NULL,
    duration_ms     INT           NULL,
    error           TEXT          NULL,
    created_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (run_id),
    KEY ix_sql_run_thread (thread_id, turn_no)
) COMMENT='SQL 실행 이력';

CREATE TABLE feedback (
    feedback_id     BIGINT        NOT NULL AUTO_INCREMENT,
    run_id          BIGINT        NOT NULL,
    user_id         VARCHAR(100)  NOT NULL,
    liked           TINYINT(1)    NOT NULL COMMENT '1 좋아요 / 0 싫어요',
    comment         VARCHAR(1000) NULL,
    created_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (feedback_id),
    UNIQUE KEY uk_feedback_run_user (run_id, user_id)
) COMMENT='답변 평가';

CREATE TABLE vetted_sql_meta (
    vetted_id       VARCHAR(64)   NOT NULL COMMENT 'ES 문서 ID = 정규화 SQL 지문(sha1)',
    question        TEXT          NOT NULL COMMENT '대표 질문',
    sql_text        MEDIUMTEXT    NOT NULL,
    tables_csv      VARCHAR(500)  NOT NULL,
    trust           VARCHAR(16)   NOT NULL COMMENT 'user_liked / verified / demoted',
    like_count      INT           NOT NULL DEFAULT 0,
    dislike_count   INT           NOT NULL DEFAULT 0,
    schema_hash     VARCHAR(64)   NOT NULL,
    created_by      VARCHAR(100)  NOT NULL,
    created_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    updated_at      DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (vetted_id)
) COMMENT='검증 SQL 원본·이력 (검색은 ES vetted_sql)';
