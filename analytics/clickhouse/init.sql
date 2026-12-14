CREATE DATABASE IF NOT EXISTS analytics;
CREATE TABLE IF NOT EXISTS analytics.traffic
(
    ts DateTime64(3, 'UTC'),
    event_id UUID,
    ingest_seq UInt64,
    cache_id LowCardinality(String),
    client_ip String,
    subnet String,
    method LowCardinality(String),
    path String,
    http_status UInt16,
    bytes UInt64,
    cache_status LowCardinality(String),
    host String,
    service LowCardinality(String),
    country LowCardinality(String),
    region LowCardinality(String),
    city LowCardinality(String),
    asn UInt32,
    isp LowCardinality(String),
    request_time Nullable(Float64),
    INDEX seq_idx ingest_seq TYPE minmax GRANULARITY 4,
    INDEX ip_idx client_ip TYPE bloom_filter(0.01) GRANULARITY 4
)
ENGINE = ReplacingMergeTree
PARTITION BY toYYYYMM(ts)
ORDER BY (ts, event_id)
TTL toDateTime(ts) + INTERVAL 90 DAY DELETE
SETTINGS index_granularity = 8192, non_replicated_deduplication_window = 1000;


CREATE TABLE IF NOT EXISTS analytics.alert_settings
(
    setting_key String,
    setting_value Float64,
    revision UInt64,
    updated_at DateTime64(3, 'UTC')
)
ENGINE = ReplacingMergeTree(revision)
ORDER BY setting_key;

CREATE TABLE IF NOT EXISTS analytics.alert_state
(
    alert_id String,
    state LowCardinality(String),
    severity LowCardinality(String),
    title String,
    message String,
    metric String,
    value Nullable(Float64),
    threshold Nullable(Float64),
    revision UInt64,
    updated_at DateTime64(3, 'UTC')
)
ENGINE = ReplacingMergeTree(revision)
ORDER BY alert_id;

CREATE TABLE IF NOT EXISTS analytics.alert_history
(
    event_id UUID,
    alert_id String,
    transition LowCardinality(String),
    state LowCardinality(String),
    severity LowCardinality(String),
    title String,
    message String,
    metric String,
    value Nullable(Float64),
    threshold Nullable(Float64),
    observed_at DateTime64(3, 'UTC')
)
ENGINE = MergeTree
ORDER BY (observed_at, alert_id, event_id)
TTL observed_at + INTERVAL 180 DAY DELETE;
