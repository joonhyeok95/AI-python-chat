-- =====================================================================
-- gsre_ops : 질의 대상 운영 지표 DB (샘플 - 실제 스키마로 교체)
--  8개 테이블 : 호스트·OS 지표·K8s 노드·파드 지표·K8s 이벤트·LB 지표·스토리지 볼륨 지표·알림
--  시계열 테이블은 ts 컬럼 필수 조건 (SQL 검사기가 강제 - ai-chat/catalog/schema_catalog.yaml time_column)
--  샘플 데이터 : 초기화 시점 기준 최근 24시간, 5분 간격
-- =====================================================================
CREATE DATABASE IF NOT EXISTS gsre_ops DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE gsre_ops;

CREATE TABLE hosts (
    host_id         INT           NOT NULL,
    hostname        VARCHAR(100)  NOT NULL,
    cluster         VARCHAR(50)   NOT NULL COMMENT '소속 클러스터',
    env             VARCHAR(10)   NOT NULL COMMENT 'prod / stg / dev',
    zone            VARCHAR(30)   NOT NULL,
    os_name         VARCHAR(50)   NOT NULL,
    kernel_version  VARCHAR(50)   NOT NULL,
    cpu_cores       INT           NOT NULL,
    mem_total_gb    DECIMAL(8,1)  NOT NULL,
    disk_total_gb   DECIMAL(10,1) NOT NULL,
    ip_addr         VARCHAR(45)   NOT NULL,
    status          VARCHAR(20)   NOT NULL COMMENT 'active / maintenance / retired',
    created_at      DATETIME      NOT NULL,
    PRIMARY KEY (host_id),
    UNIQUE KEY uk_hosts_hostname (hostname)
) COMMENT='서버(호스트) 목록';

CREATE TABLE os_health_metrics (
    ts              DATETIME      NOT NULL COMMENT '수집 시각 (5분 간격)',
    host_id         INT           NOT NULL,
    cpu_usage_pct   DECIMAL(5,2)  NOT NULL COMMENT 'CPU 사용률 %',
    cpu_iowait_pct  DECIMAL(5,2)  NOT NULL COMMENT 'I/O 대기 %',
    cpu_steal_pct   DECIMAL(5,2)  NOT NULL,
    load1           DECIMAL(6,2)  NOT NULL,
    load5           DECIMAL(6,2)  NOT NULL,
    load15          DECIMAL(6,2)  NOT NULL,
    mem_used_pct    DECIMAL(5,2)  NOT NULL COMMENT '메모리 사용률 %',
    mem_available_gb DECIMAL(8,2) NOT NULL,
    swap_used_pct   DECIMAL(5,2)  NOT NULL,
    disk_used_pct   DECIMAL(5,2)  NOT NULL COMMENT '루트 파일시스템 사용률 %',
    inode_used_pct  DECIMAL(5,2)  NOT NULL,
    disk_read_iops  INT           NOT NULL,
    disk_write_iops INT           NOT NULL,
    disk_await_ms   DECIMAL(8,2)  NOT NULL,
    net_rx_mbps     DECIMAL(10,2) NOT NULL,
    net_tx_mbps     DECIMAL(10,2) NOT NULL,
    net_rx_errors   INT           NOT NULL,
    net_tx_errors   INT           NOT NULL,
    tcp_established INT           NOT NULL,
    process_count   INT           NOT NULL,
    zombie_count    INT           NOT NULL,
    open_fds        INT           NOT NULL,
    uptime_sec      BIGINT        NOT NULL,
    PRIMARY KEY (host_id, ts),
    KEY ix_os_health_ts (ts)
) COMMENT='OS 헬스 지표 (시계열)';

CREATE TABLE k8s_nodes (
    node_name       VARCHAR(100)  NOT NULL,
    cluster         VARCHAR(50)   NOT NULL,
    host_id         INT           NOT NULL COMMENT '→ hosts.host_id',
    roles           VARCHAR(50)   NOT NULL COMMENT 'control-plane / worker',
    status          VARCHAR(20)   NOT NULL COMMENT 'Ready / NotReady / SchedulingDisabled',
    kubelet_version VARCHAR(20)   NOT NULL,
    container_runtime VARCHAR(50) NOT NULL,
    allocatable_cpu_millicores INT NOT NULL,
    allocatable_mem_mb INT        NOT NULL,
    pod_capacity    INT           NOT NULL,
    taints          VARCHAR(200)  NULL,
    last_heartbeat  DATETIME      NOT NULL,
    PRIMARY KEY (node_name)
) COMMENT='쿠버네티스 노드 (현재 상태)';

CREATE TABLE k8s_pod_metrics (
    ts              DATETIME      NOT NULL,
    cluster         VARCHAR(50)   NOT NULL,
    namespace       VARCHAR(63)   NOT NULL,
    pod_name        VARCHAR(253)  NOT NULL,
    workload        VARCHAR(100)  NOT NULL COMMENT 'Deployment/StatefulSet 이름',
    node_name       VARCHAR(100)  NOT NULL COMMENT '→ k8s_nodes.node_name',
    phase           VARCHAR(20)   NOT NULL COMMENT 'Running / Pending / Failed / Succeeded',
    ready           TINYINT(1)    NOT NULL,
    restart_count   INT           NOT NULL COMMENT '누적 재시작 횟수',
    oom_killed      TINYINT(1)    NOT NULL COMMENT '최근 OOMKilled 여부',
    cpu_millicores  INT           NOT NULL,
    cpu_request_millicores INT    NOT NULL,
    cpu_limit_millicores INT      NOT NULL,
    mem_mb          INT           NOT NULL,
    mem_request_mb  INT           NOT NULL,
    mem_limit_mb    INT           NOT NULL,
    net_rx_kbps     DECIMAL(10,2) NOT NULL,
    net_tx_kbps     DECIMAL(10,2) NOT NULL,
    PRIMARY KEY (cluster, namespace, pod_name, ts),
    KEY ix_pod_metrics_ts (ts)
) COMMENT='파드 지표 (시계열)';

CREATE TABLE k8s_events (
    event_id        BIGINT        NOT NULL AUTO_INCREMENT,
    ts              DATETIME      NOT NULL,
    cluster         VARCHAR(50)   NOT NULL,
    namespace       VARCHAR(63)   NOT NULL,
    involved_kind   VARCHAR(30)   NOT NULL COMMENT 'Pod / Node / Deployment …',
    involved_name   VARCHAR(253)  NOT NULL,
    event_type      VARCHAR(10)   NOT NULL COMMENT 'Normal / Warning',
    reason          VARCHAR(50)   NOT NULL COMMENT 'BackOff / OOMKilling / FailedScheduling …',
    message         VARCHAR(1000) NOT NULL,
    event_count     INT           NOT NULL,
    PRIMARY KEY (event_id),
    KEY ix_k8s_events_ts (ts)
) COMMENT='쿠버네티스 이벤트 (시계열)';

CREATE TABLE lb_metrics (
    ts              DATETIME      NOT NULL,
    lb_name         VARCHAR(100)  NOT NULL,
    lb_type         VARCHAR(10)   NOT NULL COMMENT 'L4 / L7',
    listener_port   INT           NOT NULL,
    active_connections INT        NOT NULL,
    new_connections_per_sec DECIMAL(10,2) NOT NULL,
    requests_per_sec DECIMAL(10,2) NOT NULL,
    http_2xx        INT           NOT NULL COMMENT '구간(5분) 응답 수',
    http_3xx        INT           NOT NULL,
    http_4xx        INT           NOT NULL,
    http_5xx        INT           NOT NULL,
    latency_p50_ms  DECIMAL(10,2) NOT NULL,
    latency_p95_ms  DECIMAL(10,2) NOT NULL,
    latency_p99_ms  DECIMAL(10,2) NOT NULL,
    healthy_targets INT           NOT NULL,
    unhealthy_targets INT         NOT NULL,
    bytes_in_mb     DECIMAL(12,2) NOT NULL,
    bytes_out_mb    DECIMAL(12,2) NOT NULL,
    PRIMARY KEY (lb_name, listener_port, ts),
    KEY ix_lb_metrics_ts (ts)
) COMMENT='로드밸런서 지표 (시계열)';

CREATE TABLE storage_volume_metrics (
    ts              DATETIME      NOT NULL,
    volume_id       VARCHAR(64)   NOT NULL,
    volume_name     VARCHAR(100)  NOT NULL COMMENT 'PVC 또는 볼륨 이름',
    storage_class   VARCHAR(50)   NOT NULL COMMENT 'ssd / hdd / nfs',
    cluster         VARCHAR(50)   NOT NULL,
    attached_node   VARCHAR(100)  NULL     COMMENT '→ k8s_nodes.node_name',
    capacity_gb     DECIMAL(10,1) NOT NULL,
    used_gb         DECIMAL(10,1) NOT NULL,
    read_iops       INT           NOT NULL,
    write_iops      INT           NOT NULL,
    read_latency_ms DECIMAL(8,2)  NOT NULL,
    write_latency_ms DECIMAL(8,2) NOT NULL,
    throughput_mbps DECIMAL(10,2) NOT NULL,
    status          VARCHAR(20)   NOT NULL COMMENT 'Bound / Degraded / Failed',
    PRIMARY KEY (volume_id, ts),
    KEY ix_storage_ts (ts)
) COMMENT='스토리지 볼륨 지표 (시계열)';

CREATE TABLE alerts (
    alert_id        BIGINT        NOT NULL AUTO_INCREMENT,
    ts              DATETIME      NOT NULL COMMENT '발생 시각',
    source          VARCHAR(10)   NOT NULL COMMENT 'os / k8s / lb / storage',
    target          VARCHAR(253)  NOT NULL COMMENT '호스트명·파드·LB·볼륨 이름',
    cluster         VARCHAR(50)   NOT NULL,
    severity        VARCHAR(10)   NOT NULL COMMENT 'critical / warning / info',
    rule_name       VARCHAR(100)  NOT NULL,
    summary         VARCHAR(500)  NOT NULL,
    status          VARCHAR(10)   NOT NULL COMMENT 'firing / resolved',
    resolved_at     DATETIME      NULL,
    PRIMARY KEY (alert_id),
    KEY ix_alerts_ts (ts)
) COMMENT='알림 (시계열)';

-- ------------------------------------------------------------------ 샘플 데이터
INSERT INTO hosts VALUES
 (1,'prd-a-node-01','prod-a','prod','zone-1','Ubuntu 22.04','5.15.0-119',16,64,500,'10.10.1.11','active',NOW() - INTERVAL 400 DAY),
 (2,'prd-a-node-02','prod-a','prod','zone-1','Ubuntu 22.04','5.15.0-119',16,64,500,'10.10.1.12','active',NOW() - INTERVAL 400 DAY),
 (3,'prd-a-node-03','prod-a','prod','zone-2','Ubuntu 22.04','5.15.0-119',32,128,1000,'10.10.1.13','active',NOW() - INTERVAL 200 DAY),
 (4,'prd-b-node-01','prod-b','prod','zone-2','Rocky 9.4','5.14.0-427',16,64,500,'10.10.2.11','active',NOW() - INTERVAL 150 DAY),
 (5,'prd-b-node-02','prod-b','prod','zone-3','Rocky 9.4','5.14.0-427',16,64,500,'10.10.2.12','maintenance',NOW() - INTERVAL 150 DAY),
 (6,'stg-node-01','stg','stg','zone-1','Ubuntu 22.04','5.15.0-119',8,32,250,'10.20.1.11','active',NOW() - INTERVAL 90 DAY);

SET SESSION cte_max_recursion_depth = 10000;

-- 24시간 x 5분 = 288 구간
INSERT INTO os_health_metrics
WITH RECURSIVE t(n) AS (SELECT 0 UNION ALL SELECT n + 1 FROM t WHERE n < 287)
SELECT TIMESTAMP(DATE_FORMAT(NOW(), '%Y-%m-%d %H:00:00')) - INTERVAL (n * 5) MINUTE, h.host_id,
       LEAST(99.5, ROUND(20 + RAND() * 30 + IF(h.host_id = 3, 45, 0) * (n < 36), 2)),
       ROUND(RAND() * IF(h.host_id = 4, 18, 4), 2), ROUND(RAND() * 1.5, 2),
       ROUND(h.cpu_cores * (0.2 + RAND() * 0.5), 2), ROUND(h.cpu_cores * (0.2 + RAND() * 0.4), 2), ROUND(h.cpu_cores * 0.3, 2),
       ROUND(45 + RAND() * 25 + IF(h.host_id = 2, 20, 0), 2), ROUND(h.mem_total_gb * (0.1 + RAND() * 0.3), 2),
       ROUND(RAND() * IF(h.host_id = 2, 30, 3), 2), ROUND(55 + h.host_id * 5 + RAND() * 2, 2), ROUND(10 + RAND() * 20, 2),
       FLOOR(100 + RAND() * 900), FLOOR(200 + RAND() * 1500), ROUND(1 + RAND() * IF(h.host_id = 4, 40, 6), 2),
       ROUND(50 + RAND() * 400, 2), ROUND(40 + RAND() * 300, 2), FLOOR(RAND() * 3), FLOOR(RAND() * 2),
       FLOOR(300 + RAND() * 1200), FLOOR(250 + RAND() * 150), FLOOR(RAND() * 2), FLOOR(5000 + RAND() * 20000),
       86400 * 30 - n * 300
FROM t CROSS JOIN hosts h WHERE h.status <> 'retired';

INSERT INTO k8s_nodes VALUES
 ('prd-a-node-01','prod-a',1,'control-plane','Ready','v1.30.4','containerd://1.7.20',15000,60000,110,'node-role.kubernetes.io/control-plane:NoSchedule',NOW()),
 ('prd-a-node-02','prod-a',2,'worker','Ready','v1.30.4','containerd://1.7.20',15000,60000,110,NULL,NOW()),
 ('prd-a-node-03','prod-a',3,'worker','Ready','v1.30.4','containerd://1.7.20',31000,122000,110,NULL,NOW()),
 ('prd-b-node-01','prod-b',4,'worker','Ready','v1.29.8','containerd://1.7.18',15000,60000,110,NULL,NOW()),
 ('prd-b-node-02','prod-b',5,'worker','SchedulingDisabled','v1.29.8','containerd://1.7.18',15000,60000,110,'node.kubernetes.io/unschedulable:NoSchedule',NOW() - INTERVAL 20 MINUTE),
 ('stg-node-01','stg',6,'worker','Ready','v1.31.1','containerd://1.7.22',7000,28000,110,NULL,NOW());

INSERT INTO k8s_pod_metrics
WITH RECURSIVE t(n) AS (SELECT 0 UNION ALL SELECT n + 1 FROM t WHERE n < 287),
pods(cluster, ns, pod, workload, node, cpu_lim, mem_lim) AS (
  SELECT 'prod-a','payment','payment-api-7d9f-x2k4','payment-api','prd-a-node-02',1000,1024 UNION ALL
  SELECT 'prod-a','payment','payment-api-7d9f-q8m1','payment-api','prd-a-node-03',1000,1024 UNION ALL
  SELECT 'prod-a','order','order-worker-5c6b-a1b2','order-worker','prd-a-node-03',2000,2048 UNION ALL
  SELECT 'prod-a','monitoring','prometheus-0','prometheus','prd-a-node-03',4000,8192 UNION ALL
  SELECT 'prod-b','search','search-api-66f8-z9y8','search-api','prd-b-node-01',1500,3072 UNION ALL
  SELECT 'prod-b','batch','report-batch-28471-kk2','report-batch','prd-b-node-01',1000,2048 UNION ALL
  SELECT 'stg','payment','payment-api-7d9f-s1t2','payment-api','stg-node-01',500,512)
SELECT TIMESTAMP(DATE_FORMAT(NOW(), '%Y-%m-%d %H:00:00')) - INTERVAL (n * 5) MINUTE, p.cluster, p.ns, p.pod, p.workload, p.node,
       IF(p.workload = 'report-batch' AND n < 12, 'Failed', 'Running'),
       IF(p.workload = 'report-batch' AND n < 12, 0, 1),
       IF(p.workload = 'order-worker', GREATEST(0, 14 - FLOOR(n / 20)), 0),
       IF(p.workload = 'order-worker' AND MOD(n, 20) = 0, 1, 0),
       FLOOR(p.cpu_lim * (0.2 + RAND() * 0.6)), FLOOR(p.cpu_lim / 2), p.cpu_lim,
       FLOOR(p.mem_lim * IF(p.workload = 'order-worker', 0.85 + RAND() * 0.15, 0.3 + RAND() * 0.4)), FLOOR(p.mem_lim / 2), p.mem_lim,
       ROUND(50 + RAND() * 500, 2), ROUND(40 + RAND() * 400, 2)
FROM t CROSS JOIN pods p;

INSERT INTO k8s_events (ts, cluster, namespace, involved_kind, involved_name, event_type, reason, message, event_count) VALUES
 (NOW() - INTERVAL 10 MINUTE,'prod-a','order','Pod','order-worker-5c6b-a1b2','Warning','OOMKilling','Memory cgroup out of memory: Killed process (java)',3),
 (NOW() - INTERVAL 15 MINUTE,'prod-a','order','Pod','order-worker-5c6b-a1b2','Warning','BackOff','Back-off restarting failed container',12),
 (NOW() - INTERVAL 40 MINUTE,'prod-b','batch','Pod','report-batch-28471-kk2','Warning','Failed','Error: ImagePullBackOff',5),
 (NOW() - INTERVAL 2 HOUR,'prod-b','kube-system','Node','prd-b-node-02','Normal','NodeNotSchedulable','Node prd-b-node-02 status is now: NodeNotSchedulable',1),
 (NOW() - INTERVAL 5 HOUR,'prod-a','payment','Pod','payment-api-7d9f-x2k4','Normal','Pulled','Successfully pulled image',1),
 (NOW() - INTERVAL 7 HOUR,'prod-b','search','Pod','search-api-66f8-z9y8','Warning','Unhealthy','Readiness probe failed: HTTP probe failed with statuscode: 503',8);

INSERT INTO lb_metrics
WITH RECURSIVE t(n) AS (SELECT 0 UNION ALL SELECT n + 1 FROM t WHERE n < 287),
lbs(lb, typ, port) AS (SELECT 'lb-web-prod','L7',443 UNION ALL SELECT 'lb-api-prod','L7',443 UNION ALL SELECT 'lb-db-prod','L4',3306)
SELECT TIMESTAMP(DATE_FORMAT(NOW(), '%Y-%m-%d %H:00:00')) - INTERVAL (n * 5) MINUTE, l.lb, l.typ, l.port,
       FLOOR(500 + RAND() * 3000), ROUND(20 + RAND() * 200, 2), ROUND(IF(l.typ = 'L7', 300 + RAND() * 1500, 0), 2),
       FLOOR(IF(l.typ = 'L7', 80000 + RAND() * 300000, 0)), FLOOR(IF(l.typ = 'L7', RAND() * 2000, 0)),
       FLOOR(IF(l.typ = 'L7', 500 + RAND() * 4000, 0)),
       FLOOR(IF(l.typ = 'L7', RAND() * 200 + IF(l.lb = 'lb-api-prod' AND n BETWEEN 6 AND 18, 3000, 0), 0)),
       ROUND(10 + RAND() * 30, 2), ROUND(60 + RAND() * 150 + IF(l.lb = 'lb-api-prod' AND n BETWEEN 6 AND 18, 800, 0), 2),
       ROUND(150 + RAND() * 400 + IF(l.lb = 'lb-api-prod' AND n BETWEEN 6 AND 18, 2000, 0), 2),
       IF(l.lb = 'lb-api-prod' AND n BETWEEN 6 AND 18, 3, 4), IF(l.lb = 'lb-api-prod' AND n BETWEEN 6 AND 18, 1, 0),
       ROUND(200 + RAND() * 2000, 2), ROUND(500 + RAND() * 6000, 2)
FROM t CROSS JOIN lbs l;

INSERT INTO storage_volume_metrics
WITH RECURSIVE t(n) AS (SELECT 0 UNION ALL SELECT n + 1 FROM t WHERE n < 287),
vols(vid, vname, sc, cl, node, cap, used) AS (
  SELECT 'vol-0a1','pvc-prometheus-data','ssd','prod-a','prd-a-node-03',500,455 UNION ALL
  SELECT 'vol-0a2','pvc-order-db','ssd','prod-a','prd-a-node-02',200,120 UNION ALL
  SELECT 'vol-0b1','pvc-search-index','ssd','prod-b','prd-b-node-01',1000,610 UNION ALL
  SELECT 'vol-0b2','nfs-report-share','nfs','prod-b',NULL,2000,1880 UNION ALL
  SELECT 'vol-0s1','pvc-stg-db','hdd','stg','stg-node-01',100,35)
SELECT TIMESTAMP(DATE_FORMAT(NOW(), '%Y-%m-%d %H:00:00')) - INTERVAL (n * 5) MINUTE, v.vid, v.vname, v.sc, v.cl, v.node, v.cap,
       ROUND(v.used - n * 0.05, 1), FLOOR(100 + RAND() * 3000), FLOOR(100 + RAND() * 2000),
       ROUND(IF(v.sc = 'nfs', 8, 0.5) + RAND() * 3, 2), ROUND(IF(v.sc = 'nfs', 12, 0.8) + RAND() * 4, 2),
       ROUND(20 + RAND() * 300, 2), IF(v.vid = 'vol-0b2' AND n < 6, 'Degraded', 'Bound')
FROM t CROSS JOIN vols v;

INSERT INTO alerts (ts, source, target, cluster, severity, rule_name, summary, status, resolved_at) VALUES
 (NOW() - INTERVAL 3 HOUR,'os','prd-a-node-03','prod-a','critical','HostHighCpu','CPU 사용률 90% 이상 10분 지속','resolved',NOW() - INTERVAL 1 HOUR),
 (NOW() - INTERVAL 30 MINUTE,'os','prd-a-node-02','prod-a','warning','HostMemoryPressure','메모리 사용률 85% 이상, 스왑 사용 증가','firing',NULL),
 (NOW() - INTERVAL 15 MINUTE,'k8s','order-worker-5c6b-a1b2','prod-a','critical','PodCrashLooping','order-worker 재시작 반복 (OOMKilled)','firing',NULL),
 (NOW() - INTERVAL 80 MINUTE,'lb','lb-api-prod','prod-a','critical','LbHigh5xx','5xx 비율 5% 초과','resolved',NOW() - INTERVAL 30 MINUTE),
 (NOW() - INTERVAL 25 MINUTE,'storage','nfs-report-share','prod-b','warning','VolumeAlmostFull','사용률 90% 이상','firing',NULL),
 (NOW() - INTERVAL 20 MINUTE,'storage','nfs-report-share','prod-b','critical','VolumeDegraded','NFS 볼륨 Degraded','firing',NULL),
 (NOW() - INTERVAL 9 HOUR,'os','prd-b-node-01','prod-b','warning','HostHighIowait','I/O 대기 15% 이상','resolved',NOW() - INTERVAL 8 HOUR);
