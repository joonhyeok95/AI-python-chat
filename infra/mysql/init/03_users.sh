#!/bin/bash
# 애플리케이션 계정 (비밀번호는 compose 환경변수 APP_DB_PASSWORD / RO_DB_PASSWORD)
#  - gsre_app : 대화·이력 읽기/쓰기
#  - gsre_ro  : 대상 DB(gsre_ops) SELECT 만 - 모델이 만든 SQL 은 이 계정으로만 실행
set -euo pipefail
mysql -uroot -p"${MYSQL_ROOT_PASSWORD}" <<SQL
CREATE USER IF NOT EXISTS 'gsre_app'@'%' IDENTIFIED BY '${APP_DB_PASSWORD}';
GRANT SELECT, INSERT, UPDATE, DELETE ON gsre_app.* TO 'gsre_app'@'%';
CREATE USER IF NOT EXISTS 'gsre_ro'@'%' IDENTIFIED BY '${RO_DB_PASSWORD}';
GRANT SELECT ON gsre_ops.* TO 'gsre_ro'@'%';
FLUSH PRIVILEGES;
SQL
