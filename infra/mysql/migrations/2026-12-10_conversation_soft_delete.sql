-- 이미 만들어진 gsre_app DB 에 채팅 삭제(soft delete) 컬럼 추가 (새 DB 는 init/01_app_schema.sql 에 포함)
-- dev/prod : 배포 전에 한 번 실행
USE gsre_app;
ALTER TABLE conversation
  ADD COLUMN deleted_at DATETIME(3) NULL COMMENT '사용자 삭제 시각 (soft delete - 목록·조회에서 숨김, 이력·평가는 보존)' AFTER summary_json,
  DROP INDEX ix_conversation_user,
  ADD INDEX ix_conversation_user (user_id, deleted_at, updated_at);
