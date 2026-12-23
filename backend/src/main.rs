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
use tokio::net::TcpListener;

const APP_STORE_PROVIDER_REGISTRY: &str =
    include_str!("../../integrations/app-stores/providers.json");

#[derive(Clone)]
struct AppState {
    token_file: String,
    cache_path: String,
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
            "Connect an Apple Content Caching service running on macOS.",
            false,
        ),
        "microsoft-store" => (
            "external_host_required",
            "Configure a Windows Delivery Optimization deployment or supported cache host.",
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

async fn app_store_integrations(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
) -> Result<Json<Value>, (StatusCode, Json<ApiError>)> {
    if !authorized(&headers, &state) {
        return Err(unauthorized());
    }

    let mut registry = app_store_provider_registry()
        .map_err(|_| internal_error("app store provider registry is invalid"))?;
    if let Some(providers) = registry["providers"].as_array_mut() {
        for provider in providers {
            let id = provider["id"].as_str().unwrap_or_default();
            let (status, next_action, cache_enabled) = app_store_readiness(id);
            provider["runtime_status"] = Value::String(status.to_string());
            provider["next_action"] = Value::String(next_action.to_string());
            provider["cache_enabled"] = Value::Bool(cache_enabled);
            provider["measured_wan_bytes_saved"] = Value::Null;\n            provider["wan_savings_status"] = Value::String("not_measured".to_string());
            provider["validation"] = Value::String("not_run".to_string());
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
    });

    let app = Router::new()
        .route("/", get(index))
        .route("/api/v1/health", get(health))
        .route("/api/v1/storage/devices", get(storage_devices))
        .route("/api/v1/storage/summary", get(storage_summary))
        .route("/api/v1/dns/unbound", get(unbound_status))
        .route(
            "/api/v1/integrations/app-stores",
            get(app_store_integrations),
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
