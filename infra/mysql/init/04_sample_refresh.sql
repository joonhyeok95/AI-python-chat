-- =====================================================================
-- (local 샘플 전용) 지표 시각을 계속 최신으로 당겨 오는 이벤트
--  샘플 데이터는 초기화 시점 기준 24시간이라 시간이 지나면 "최근 1시간" 조회가 비게 된다.
--  5분마다 가장 최근 ts 가 현재 시각(5분 단위 내림)이 되도록 모든 시계열 테이블의 시각을 같은 만큼 민다.
--  - PK 에 ts 가 있어 최근 행부터(ORDER BY ts DESC) 옮겨야 중복 키가 생기지 않는다
--  - 실제 데이터를 쓰는 dev/prod 에는 이 파일을 넣지 않는다
-- =====================================================================
USE gsre_ops;

DELIMITER //
CREATE PROCEDURE refresh_sample_time()
BEGIN
  DECLARE target DATETIME DEFAULT TIMESTAMP(DATE_FORMAT(NOW(), '%Y-%m-%d %H:%i:00')) - INTERVAL (MINUTE(NOW()) % 5) MINUTE;
  DECLARE shift_min INT;
  SELECT TIMESTAMPDIFF(MINUTE, MAX(ts), target) INTO shift_min FROM os_health_metrics;
  IF shift_min IS NOT NULL AND shift_min > 0 THEN
    UPDATE os_health_metrics      SET ts = ts + INTERVAL shift_min MINUTE ORDER BY ts DESC;
    UPDATE k8s_pod_metrics        SET ts = ts + INTERVAL shift_min MINUTE ORDER BY ts DESC;
    UPDATE lb_metrics             SET ts = ts + INTERVAL shift_min MINUTE ORDER BY ts DESC;
    UPDATE storage_volume_metrics SET ts = ts + INTERVAL shift_min MINUTE ORDER BY ts DESC;
    UPDATE k8s_events             SET ts = ts + INTERVAL shift_min MINUTE;
    UPDATE alerts                 SET ts = ts + INTERVAL shift_min MINUTE,
                                      resolved_at = resolved_at + INTERVAL shift_min MINUTE;
    UPDATE k8s_nodes              SET last_heartbeat = last_heartbeat + INTERVAL shift_min MINUTE;
  END IF;
END //
DELIMITER ;

CREATE EVENT refresh_sample_time_every_5m
  ON SCHEDULE EVERY 5 MINUTE STARTS CURRENT_TIMESTAMP
  DO CALL refresh_sample_time();
