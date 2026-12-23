use axum::{
    extract::State,
    http::{header, HeaderMap, StatusCode},
    response::Html,
    routing::get,
    Json, Router,
};
use serde::Serialize;
use serde_json::Value;
use std::{env, fs, process::Command, sync::Arc};
use subtle::ConstantTimeEq;
use tokio::{net::TcpListener, sync::Mutex};

const APP_STORE_PROVIDER_REGISTRY: &str =
    include_str!("../../integrations/app-stores/providers.json");

#[derive(Clone)]
struct AppState {
    token_file: String,
    cache_path: String,
    app_store_telemetry_file: String,
    app_store_telemetry_lock: Arc<Mutex<()>>,
}

#[derive(Serialize)]
struct ApiError {
    error: &'static str,
}

fn unauthorized() -> (StatusCode, Json<ApiError>) {
    (
        StatusCode::UNAUTHORIZED,
        Json(ApiError {
            error: "unauthorized",
        }),
    )
}

fn internal_error(message: &'static str) -> (StatusCode, Json<ApiError>) {
    (
        StatusCode::INTERNAL_SERVER_ERROR,
        Json(ApiError { error: message }),
    )
}

fn authorized(headers: &HeaderMap, state: &AppState) -> bool {
    let Some(value) = headers
        .get(header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
    else {
        return false;
    };
    let Some(provided) = value.strip_prefix("Bearer ") else {
        return false;
    };
    let Ok(expected) = fs::read_to_string(&state.token_file) else {
        return false;
    };

    let expected = expected.trim().as_bytes();
    let provided = provided.as_bytes();
    !expected.is_empty() && expected.len() == provided.len() && bool::from(expected.ct_eq(provided))
}

fn command_output(program: &str, args: &[&str]) -> Result<String, String> {
    // Bound every helper process so a stuck system utility cannot pin a blocking worker.
    let output = Command::new("timeout")
        .arg("5s")
        .arg(program)
        .args(args)
        .output()
        .map_err(|_| format!("unable to execute {program}"))?;

    if !output.status.success() {
        return Err(format!("{program} returned a non-zero status"));
    }

    String::from_utf8(output.stdout).map_err(|_| format!("{program} returned non-UTF8 output"))
}

// Stable aliases are informational; their presence does not authorize writes.
fn stable_aliases(directory: &std::path::Path) -> std::io::Result<Value> {
    let mut aliases = std::collections::BTreeMap::<String, Vec<String>>::new();
    for entry in fs::read_dir(directory)? {
        let entry = entry?;
        if !entry.file_type()?.is_symlink() {
            continue;
        }
        let target = fs::canonicalize(entry.path())?;
        if !target.starts_with("/dev") {
            continue;
        }
        aliases
            .entry(target.to_string_lossy().into_owned())
            .or_default()
            .push(entry.path().to_string_lossy().into_owned());
    }
    for paths in aliases.values_mut() {
        paths.sort();
    }
    Ok(serde_json::json!(aliases))
}

// A failed or empty ancestry probe is not evidence of an unprotected disk.
fn root_ancestry_status(root_source: &str, ancestors: &[String]) -> &'static str {
    if root_source.starts_with("/dev/") && !ancestors.is_empty() {
        "observed"
    } else {
        "unknown"
    }
}

async fn health() -> Json<Value> {
    Json(serde_json::json!({
        "ok": true,
        "service": "xcache-agent",
        "version": env!("CARGO_PKG_VERSION")
    }))
}

fn app_store_provider_registry() -> Result<Value, serde_json::Error> {
    serde_json::from_str(APP_STORE_PROVIDER_REGISTRY)
}

fn app_store_readiness(provider_id: &str) -> (&'static str, &'static str, bool) {
    match provider_id {
        "apple-app-store" => (
            "external_host_required",
            "Provision the external macOS Content Cache, run the XCache Apple bootstrap, and upload native served-byte metrics.",
            false,
        ),
        "microsoft-store" => (
            "external_host_required",
            "Provision Microsoft Connected Cache for ISPs on Ubuntu 24.04 through Azure; Debian 13 is not a supported MCC host.",
            false,
        ),
        "google-play" => (
            "validation_required",
            "Run controlled repeat-download tests from a Google Play-enabled Android environment.",
            false,
        ),
        "third-party-android-stores" => (
            "provider_validation_required",
            "Add and validate each store adapter independently before enabling payload caching.",
            false,
        ),
        _ => (
            "unsupported",
            "No supported integration adapter is registered.",
            false,
        ),
    }
}

fn provider_native_cache_status(provider: &str, telemetry: &Value) -> &'static str {
    let metrics = &telemetry["metrics"];
    match provider {
        "apple-app-store" => match metrics["cache_activated"].as_bool() {
            Some(false) => "inactive",
            Some(true) if metrics["bytes_from_cache_to_client"].as_u64().unwrap_or(0) > 0 => {
                "native_cache_activity_observed"
            }
            Some(true) => "active_no_cache_bytes_in_window",
            None => "telemetry_missing",
        },
        "microsoft-store" => {
            match (
                metrics["mcc_module_running"].as_bool(),
                metrics["mcc_test_asset_http_ok"].as_bool(),
            ) {
                (Some(true), Some(true)) => "mcc_node_healthy",
                (Some(false), _) | (_, Some(false)) => "mcc_node_unhealthy",
                _ => "telemetry_missing",
            }
        }
        "google-play" => "no_supported_isp_cache_path",
        _ => "unsupported",
    }
}

fn read_app_store_telemetry(path: &str) -> Result<Value, std::io::Error> {
    match fs::read_to_string(path) {
        Ok(content) => {
            let value: Value = serde_json::from_str(&content)
                .map_err(|error| std::io::Error::new(std::io::ErrorKind::InvalidData, error))?;
            if !value.is_object() {
                return Err(std::io::Error::new(
                    std::io::ErrorKind::InvalidData,
                    "telemetry store must be a JSON object",
                ));
            }
            Ok(value)
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(serde_json::json!({})),
        Err(error) => Err(error),
    }
}

fn app_store_metric_allowed(provider: &str, key: &str) -> bool {
    match provider {
        "apple-app-store" => matches!(
            key,
            "cache_activated"
                | "cache_used_bytes"
                | "cache_limit_bytes"
                | "bytes_from_cache_to_client"
                | "bytes_from_origin_to_client"
                | "bytes_from_parent_to_client"
                | "bytes_from_peer_to_client"
                | "bytes_purged_total"
                | "requests_rejected_for_no_space"
                | "bytes_served_to_client"
                | "cache_hit_ratio_basis_points"
                | "metric_rows"
                | "window_seconds"
        ),
        "microsoft-store" => matches!(
            key,
            "download_lan_bytes"
                | "download_http_bytes"
                | "download_internet_bytes"
                | "upload_lan_bytes"
                | "cache_size_bytes"
                | "files_in_cache"
                | "mcc_module_running"
                | "mcc_test_asset_http_ok"
        ),
        "google-play" => matches!(
            key,
            "play_store_present" | "google_services_present" | "android_emulator"
        ),
        _ => false,
    }
}

async fn app_store_telemetry_ingest(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Json(payload): Json<Value>,
) -> Result<Json<Value>, (StatusCode, Json<ApiError>)> {
    if !authorized(&headers, &state) {
        return Err(unauthorized());
    }
    if payload.to_string().len() > 16 * 1024 {
        return Err((
            StatusCode::PAYLOAD_TOO_LARGE,
            Json(ApiError {
                error: "telemetry payload too large",
            }),
        ));
    }

    let provider = payload["provider_id"].as_str().unwrap_or_default();
    if !matches!(
        provider,
        "apple-app-store" | "microsoft-store" | "google-play"
    ) {
        return Err((
            StatusCode::BAD_REQUEST,
            Json(ApiError {
                error: "unsupported telemetry provider",
            }),
        ));
    }
    let agent_id = payload["agent_id"].as_str().unwrap_or_default();
    if agent_id.is_empty()
        || agent_id.len() > 64
        || !agent_id
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_'))
    {
        return Err((
            StatusCode::BAD_REQUEST,
            Json(ApiError {
                error: "invalid agent_id",
            }),
        ));
    }
    let observed_at = payload["observed_at"].as_str().unwrap_or_default();
    if observed_at.is_empty() || observed_at.len() > 64 || !observed_at.is_ascii() {
        return Err((
            StatusCode::BAD_REQUEST,
            Json(ApiError {
                error: "invalid observed_at",
            }),
        ));
    }
    let Some(metrics) = payload["metrics"].as_object() else {
        return Err((
            StatusCode::BAD_REQUEST,
            Json(ApiError {
                error: "metrics object required",
            }),
        ));
    };
    if metrics.is_empty()
        || metrics.iter().any(|(key, value)| {
            !app_store_metric_allowed(provider, key)
                || !(value.is_boolean() || value.as_u64().is_some())
        })
    {
        return Err((
            StatusCode::BAD_REQUEST,
            Json(ApiError {
                error: "invalid or unsupported telemetry metric",
            }),
        ));
    }

    let _telemetry_guard = state.app_store_telemetry_lock.lock().await;
    let mut telemetry = read_app_store_telemetry(&state.app_store_telemetry_file)
        .map_err(|_| internal_error("unable to read telemetry store"))?;
    telemetry[provider] = serde_json::json!({
        "provider_id": provider,
        "agent_id": agent_id,
        "observed_at": observed_at,
        "metrics": metrics,
        "received_at_unix": std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs()
    });

    let path = std::path::Path::new(&state.app_store_telemetry_file);
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)
            .map_err(|_| internal_error("unable to create telemetry directory"))?;
    }
    let temporary = path.with_extension("tmp");
    let serialized = serde_json::to_vec_pretty(&telemetry)
        .map_err(|_| internal_error("unable to serialize telemetry"))?;
    fs::write(&temporary, serialized).map_err(|_| internal_error("unable to write telemetry"))?;
    fs::rename(&temporary, path).map_err(|_| internal_error("unable to commit telemetry"))?;

    Ok(Json(serde_json::json!({
        "accepted": true,
        "provider_id": provider,
        "cache_enabled": false,
        "note": "Telemetry received; provider payload caching remains disabled until independent cache-hit validation."
    })))
}

async fn app_store_integrations(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
) -> Result<Json<Value>, (StatusCode, Json<ApiError>)> {
    if !authorized(&headers, &state) {
        return Err(unauthorized());
    }

    let telemetry = read_app_store_telemetry(&state.app_store_telemetry_file)
        .map_err(|_| internal_error("unable to read telemetry store"))?;
    let mut registry = app_store_provider_registry()
        .map_err(|_| internal_error("app store provider registry is invalid"))?;
    if let Some(providers) = registry["providers"].as_array_mut() {
        for provider in providers {
            let id = provider["id"].as_str().unwrap_or_default().to_string();
            let (status, next_action, cache_enabled) = app_store_readiness(&id);
            provider["runtime_status"] = Value::String(status.to_string());
            provider["next_action"] = Value::String(next_action.to_string());
            provider["cache_enabled"] = Value::Bool(cache_enabled);
            provider["measured_wan_bytes_saved"] = Value::Null;
            provider["wan_savings_status"] = Value::String("not_measured".to_string());
            provider["validation"] = Value::String("not_run".to_string());
            let telemetry_scope = match id.as_str() {
                "apple-app-store" => {
                    "Apple native cache-served bytes are host-wide; correlate controlled App Store test windows."
                }
                "microsoft-store" => {
                    "MCC module/test endpoint health plus device-wide DO counters; DO counters are not Store-specific."
                }
                "google-play" => "Lab device presence only; no download or cache-hit metrics.",
                _ => "No provider telemetry collector is available.",
            };
            provider["telemetry_scope"] = Value::String(telemetry_scope.to_string());
            if !telemetry[&id].is_null() {
                provider["telemetry"] = telemetry[&id].clone();
                provider["telemetry_status"] = Value::String("received_not_validated".to_string());
            } else {
                provider["telemetry"] = Value::Null;
                provider["telemetry_status"] = Value::String("not_received".to_string());
            }
            provider["native_cache_status"] =
                Value::String(provider_native_cache_status(&id, &telemetry[&id]).to_string());
            provider["native_cache_bytes_served_to_clients"] =
                telemetry[&id]["metrics"]["bytes_from_cache_to_client"].clone();
        }
    }
    registry["runtime"] = serde_json::json!({
        "host_os": "linux",
        "payload_cache_activation": "disabled_until_provider_validation",
        "tls_interception": false,
        "dns_redirects_modified": false
    });
    Ok(Json(registry))
}

async fn index() -> Html<&'static str> {
    Html(include_str!("../../web/storage-center.html"))
}

async fn storage_devices(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
) -> Result<Json<Value>, (StatusCode, Json<ApiError>)> {
    if !authorized(&headers, &state) {
        return Err(unauthorized());
    }

    let result = tokio::task::spawn_blocking(|| {
        let output = command_output(
            "lsblk",
            &[
                "--json",
                "--paths",
                "--bytes",
                "--output",
                "NAME,PATH,SIZE,TYPE,FSTYPE,MOUNTPOINTS,MODEL,SERIAL,WWN,PKNAME,RO,TRAN,UUID,PARTUUID,PTTYPE",
            ],
        )?;
        let inventory: Value = serde_json::from_str(&output)
            .map_err(|_| "invalid lsblk JSON".to_string())?;

        // Identify the root filesystem's backing-device chain for display and
        // future eligibility checks. This is informational only: it never
        // marks a disk as safe to initialize.
        let root_source = command_output("findmnt", &["-n", "-o", "SOURCE", "/"])
            .unwrap_or_default()
            .trim()
            .to_string();
        let system_ancestors = if root_source.starts_with("/dev/") {
            command_output(
                "lsblk",
                &["--inverse", "--noheadings", "--paths", "--output", "PATH", &root_source],
            )
            .unwrap_or_default()
            .lines()
            .map(str::trim)
            .filter(|line| line.starts_with("/dev/"))
            .map(str::to_string)
            .collect::<Vec<_>>()
        } else {
            Vec::new()
        };

        let aliases = stable_aliases(std::path::Path::new("/dev/disk/by-id")).ok();
        Ok::<_, String>(serde_json::json!({
            "stable_aliases": aliases,
            "blockdevices": inventory["blockdevices"],
            "root_ancestry_status": root_ancestry_status(&root_source, &system_ancestors),
            "root_source": root_source,
            "system_ancestors": system_ancestors,
            "storage_mutations_enabled": false
        }))
    })
    .await
    .map_err(|_| internal_error("inventory task failed"))?;

    match result {
        Ok(value) => Ok(Json(value)),
        Err(_) => Err((
            StatusCode::SERVICE_UNAVAILABLE,
            Json(ApiError {
                error: "unable to inspect block devices",
            }),
        )),
    }
}

async fn storage_summary(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
) -> Result<Json<Value>, (StatusCode, Json<ApiError>)> {
    if !authorized(&headers, &state) {
        return Err(unauthorized());
    }

    let path = state.cache_path.clone();
    let result = tokio::task::spawn_blocking(move || {
        let mounted_at = command_output("findmnt", &["-n", "-o", "TARGET", "--target", &path])?;

        // A directory on the OS filesystem is not a provisioned cache volume.
        if mounted_at.trim() != path {
            return Ok::<_, String>(serde_json::json!({
                "mounted": false,
                "mount_path": path
            }));
        }

        let output = command_output("df", &["-B1", "--output=size,used,avail", &path])?;
        let line = output
            .lines()
            .last()
            .ok_or_else(|| "df returned no data".to_string())?;
        let values: Vec<u64> = line
            .split_whitespace()
            .map(|value| {
                value
                    .parse::<u64>()
                    .map_err(|_| "invalid df value".to_string())
            })
            .collect::<Result<Vec<_>, String>>()?;

        if values.len() != 3 {
            return Err("unexpected df output".to_string());
        }

        Ok::<_, String>(serde_json::json!({
            "mounted": true,
            "size_bytes": values[0],
            "used_bytes": values[1],
            "available_bytes": values[2],
            "mount_path": path
        }))
    })
    .await
    .map_err(|_| internal_error("summary task failed"))?;

    match result {
        Ok(value) => Ok(Json(value)),
        Err(_) => Err((
            StatusCode::SERVICE_UNAVAILABLE,
            Json(ApiError {
                error: "cache filesystem is not mounted or df failed",
            }),
        )),
    }
}

async fn unbound_status(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
) -> Result<Json<Value>, (StatusCode, Json<ApiError>)> {
    if !authorized(&headers, &state) {
        return Err(unauthorized());
    }

    let result = tokio::task::spawn_blocking(|| {
        let active = Command::new("timeout")
            .args(["2s", "systemctl", "is-active", "unbound"])
            .output()
            .map(|output| {
                output.status.success()
                    && String::from_utf8_lossy(&output.stdout).trim() == "active"
            })
            .unwrap_or(false);

        // unbound-control may be unavailable until its control key/socket is configured.
        let stats = Command::new("timeout")
            .args(["2s", "unbound-control", "stats_noreset"])
            .output()
            .ok()
            .filter(|output| output.status.success())
            .map(|output| String::from_utf8_lossy(&output.stdout).to_string());

        serde_json::json!({
            "service": "unbound",
            "active": active,
            "statistics_available": stats.is_some(),
            "statistics": stats.unwrap_or_default()
        })
    })
    .await
    .map_err(|_| internal_error("Unbound status task failed"))?;

    Ok(Json(result))
}

#[tokio::main]
async fn main() {
    let state = Arc::new(AppState {
        token_file: env::var("XCACHE_API_TOKEN_FILE")
            .unwrap_or_else(|_| "/etc/xcache/agent.token".to_string()),
        cache_path: env::var("XCACHE_CACHE_PATH")
            .unwrap_or_else(|_| "/srv/xcache/cache".to_string()),
        app_store_telemetry_file: env::var("XCACHE_APP_STORE_TELEMETRY_FILE")
            .unwrap_or_else(|_| "/var/lib/xcache/app-store-telemetry.json".to_string()),
        app_store_telemetry_lock: Arc::new(Mutex::new(())),
    });

    let app = Router::new()
        .route("/", get(index))
        .route("/api/v1/health", get(health))
        .route("/api/v1/storage/devices", get(storage_devices))
        .route("/api/v1/storage/summary", get(storage_summary))
        .route("/api/v1/dns/unbound", get(unbound_status))
        .route(
            "/api/v1/integrations/app-stores",
            get(app_store_integrations).post(app_store_telemetry_ingest),
        )
        .with_state(state);

    let address = env::var("XCACHE_BIND").unwrap_or_else(|_| "127.0.0.1:8787".to_string());
    let listener = TcpListener::bind(&address)
        .await
        .expect("bind XCache API listener");

    eprintln!("xcache-agent listening on {address}");
    axum::serve(listener, app).await.expect("serve XCache API");
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::HeaderValue;
    use std::{
        fs,
        path::PathBuf,
        sync::atomic::{AtomicU64, Ordering},
    };

    static TEST_COUNTER: AtomicU64 = AtomicU64::new(0);

    fn test_state() -> (AppState, PathBuf) {
        let test_id = TEST_COUNTER.fetch_add(1, Ordering::Relaxed);
        let path = env::temp_dir().join(format!(
            "xcache-agent-token-test-{}-{test_id}",
            std::process::id()
        ));
        fs::write(&path, "test-secret-token\n").expect("write test token");
        (
            AppState {
                token_file: path.to_string_lossy().into_owned(),
                cache_path: "/srv/xcache/cache".to_string(),
                app_store_telemetry_file: "/tmp/xcache-app-store-telemetry-test.json".to_string(),
                app_store_telemetry_lock: Arc::new(Mutex::new(())),
            },
            path,
        )
    }

    #[test]
    fn app_store_registry_has_all_provider_families_and_safe_defaults() {
        let registry = app_store_provider_registry().expect("valid provider registry");
        let providers = registry["providers"].as_array().expect("providers array");
        let ids = providers
            .iter()
            .filter_map(|provider| provider["id"].as_str())
            .collect::<Vec<_>>();

        assert!(ids.contains(&"apple-app-store"));
        assert!(ids.contains(&"microsoft-store"));
        assert!(ids.contains(&"google-play"));
        assert!(ids.contains(&"third-party-android-stores"));
        assert_eq!(registry["policy"]["transparent_tls_interception"], false);
        assert_eq!(registry["policy"]["inject_custom_ca"], false);
        assert_eq!(
            registry["policy"]["dns_redirect_https_payloads_to_lancache"],
            false
        );
    }

    #[test]
    fn app_store_readiness_never_claims_cache_is_enabled_without_validation() {
        for id in [
            "apple-app-store",
            "microsoft-store",
            "google-play",
            "third-party-android-stores",
        ] {
            let (status, next_action, cache_enabled) = app_store_readiness(id);
            assert!(!status.is_empty());
            assert!(!next_action.is_empty());
            assert!(!cache_enabled);
        }
        assert_eq!(app_store_readiness("google-play").0, "validation_required");
        assert_eq!(
            app_store_readiness("apple-app-store").0,
            "external_host_required"
        );
    }

    #[test]
    fn native_provider_cache_status_requires_real_native_evidence() {
        let apple_active = serde_json::json!({
            "metrics": {
                "cache_activated": true,
                "bytes_from_cache_to_client": 4096
            }
        });
        let apple_idle = serde_json::json!({
            "metrics": {
                "cache_activated": true,
                "bytes_from_cache_to_client": 0
            }
        });
        let mcc_healthy = serde_json::json!({
            "metrics": {
                "mcc_module_running": true,
                "mcc_test_asset_http_ok": true
            }
        });
        assert_eq!(
            provider_native_cache_status("apple-app-store", &apple_active),
            "native_cache_activity_observed"
        );
        assert_eq!(
            provider_native_cache_status("apple-app-store", &apple_idle),
            "active_no_cache_bytes_in_window"
        );
        assert_eq!(
            provider_native_cache_status("microsoft-store", &mcc_healthy),
            "mcc_node_healthy"
        );
        assert_eq!(
            provider_native_cache_status("google-play", &serde_json::json!({})),
            "no_supported_isp_cache_path"
        );
    }

    #[test]
    fn app_store_telemetry_metrics_are_provider_scoped() {
        assert!(app_store_metric_allowed(
            "apple-app-store",
            "cache_activated"
        ));
        assert!(app_store_metric_allowed(
            "apple-app-store",
            "cache_used_bytes"
        ));
        assert!(app_store_metric_allowed(
            "apple-app-store",
            "bytes_from_cache_to_client"
        ));
        assert!(app_store_metric_allowed(
            "apple-app-store",
            "cache_hit_ratio_basis_points"
        ));
        assert!(!app_store_metric_allowed(
            "apple-app-store",
            "download_lan_bytes"
        ));
        assert!(app_store_metric_allowed(
            "microsoft-store",
            "download_lan_bytes"
        ));
        assert!(app_store_metric_allowed(
            "microsoft-store",
            "download_http_bytes"
        ));
        assert!(app_store_metric_allowed(
            "microsoft-store",
            "mcc_module_running"
        ));
        assert!(app_store_metric_allowed(
            "microsoft-store",
            "mcc_test_asset_http_ok"
        ));
        assert!(!app_store_metric_allowed(
            "microsoft-store",
            "cache_activated"
        ));
        assert!(app_store_metric_allowed(
            "google-play",
            "play_store_present"
        ));
        assert!(app_store_metric_allowed("google-play", "android_emulator"));
        assert!(!app_store_metric_allowed(
            "google-play",
            "download_http_bytes"
        ));
        assert!(!app_store_metric_allowed(
            "microsoft-store",
            "arbitrary_field"
        ));
    }

    #[tokio::test]
    async fn accepts_google_play_lab_presence_without_enabling_payload_cache() {
        let test_id = TEST_COUNTER.fetch_add(1, Ordering::Relaxed);
        let token_path = env::temp_dir().join(format!(
            "xcache-agent-google-token-{}-{test_id}",
            std::process::id()
        ));
        let telemetry_path = env::temp_dir().join(format!(
            "xcache-agent-google-telemetry-{}-{test_id}.json",
            std::process::id()
        ));
        fs::write(&token_path, "test-secret-token\n").expect("write test token");
        let state = Arc::new(AppState {
            token_file: token_path.to_string_lossy().into_owned(),
            cache_path: "/srv/xcache/cache".to_string(),
            app_store_telemetry_file: telemetry_path.to_string_lossy().into_owned(),
            app_store_telemetry_lock: Arc::new(Mutex::new(())),
        });
        let mut headers = HeaderMap::new();
        headers.insert(
            header::AUTHORIZATION,
            HeaderValue::from_static("Bearer test-secret-token"),
        );
        let payload = serde_json::json!({
            "provider_id": "google-play",
            "agent_id": "android-emulator-5554",
            "observed_at": "2026-12-23T15:00:00Z",
            "metrics": {
                "play_store_present": true,
                "google_services_present": true,
                "android_emulator": true
            }
        });

        let response = match app_store_telemetry_ingest(State(state), headers, Json(payload)).await
        {
            Ok(response) => response.0,
            Err(_) => panic!("Google Play lab telemetry should be accepted"),
        };
        assert_eq!(response["accepted"], true);
        assert_eq!(response["cache_enabled"], false);

        let stored = read_app_store_telemetry(&telemetry_path.to_string_lossy())
            .expect("read persisted telemetry");
        let play_store_present = stored["google-play"]["metrics"]["play_store_present"]
            .as_bool()
            .unwrap_or(false);
        assert!(play_store_present);
        fs::remove_file(token_path).expect("remove test token");
        fs::remove_file(telemetry_path).expect("remove test telemetry");
    }

    #[test]
    fn root_ancestry_failure_is_unknown() {
        assert_eq!(root_ancestry_status("/dev/sda1", &[]), "unknown");
        assert_eq!(
            root_ancestry_status("overlay", &["/dev/sda".into()]),
            "unknown"
        );
        assert_eq!(
            root_ancestry_status("/dev/sda1", &["/dev/sda".into()]),
            "observed"
        );
    }

    #[test]
    fn missing_alias_directory_is_not_an_empty_success() {
        let (_, path) = test_state();
        fs::remove_file(&path).expect("remove test token");
        assert!(stable_aliases(&path).is_err());
    }

    #[test]
    fn accepts_the_correct_bearer_token() {
        let (state, path) = test_state();
        let mut headers = HeaderMap::new();
        headers.insert(
            header::AUTHORIZATION,
            HeaderValue::from_static("Bearer test-secret-token"),
        );

        assert!(authorized(&headers, &state));
        fs::remove_file(path).expect("remove test token");
    }

    #[test]
    fn rejects_a_wrong_bearer_token() {
        let (state, path) = test_state();
        let mut headers = HeaderMap::new();
        headers.insert(
            header::AUTHORIZATION,
            HeaderValue::from_static("Bearer wrong-token"),
        );

        assert!(!authorized(&headers, &state));
        fs::remove_file(path).expect("remove test token");
    }

    #[test]
    fn rejects_empty_configured_token() {
        let (state, path) = test_state();
        fs::write(&path, " \n").expect("write empty token");
        let mut headers = HeaderMap::new();
        headers.insert(header::AUTHORIZATION, HeaderValue::from_static("Bearer "));
        assert!(!authorized(&headers, &state));
        fs::remove_file(path).expect("remove test token");
    }

    #[test]
    fn rejects_a_missing_bearer_token() {
        let (state, path) = test_state();
        let headers = HeaderMap::new();

        assert!(!authorized(&headers, &state));
        fs::remove_file(path).expect("remove test token");
    }
}
