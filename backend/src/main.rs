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

#[derive(Clone)]
struct AppState {
    token_file: String,
    cache_path: String,
}

#[derive(Serialize)]
struct ApiError {
    error: &'static str,
}

fn authorized(headers: &HeaderMap, state: &AppState) -> bool {
    let Some(value) = headers.get(header::AUTHORIZATION).and_then(|v| v.to_str().ok()) else {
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
    expected.len() == provided.len() && bool::from(expected.ct_eq(provided))
}

fn command_output(program: &str, args: &[&str]) -> Result<String, String> {
    let output = Command::new(program)
        .args(args)
        .output()
        .map_err(|_| format!("unable to execute {program}"))?;
    if !output.status.success() {
        return Err(format!("{program} returned a non-zero status"));
    }
    String::from_utf8(output.stdout).map_err(|_| format!("{program} returned non-UTF8 output"))
}

async fn health() -> Json<Value> {
    Json(serde_json::json!({
        "ok": true,
        "service": "xcache-agent",
        "version": env!("CARGO_PKG_VERSION")
    }))
}

async fn index() -> Html<&'static str> {
    Html(include_str!("../../web/storage-center.html"))
}

async fn storage_devices(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
) -> Result<Json<Value>, (StatusCode, Json<ApiError>)> {
    if !authorized(&headers, &state) {
        return Err((StatusCode::UNAUTHORIZED, Json(ApiError { error: "unauthorized" })));
    }
    let output = tokio::task::spawn_blocking(|| {
        command_output("lsblk", &["--json", "--bytes", "--output", "NAME,PATH,SIZE,TYPE,FSTYPE,MOUNTPOINTS,MODEL,SERIAL,WWN,PKNAME,RO"])
    })
    .await
    .map_err(|_| (StatusCode::INTERNAL_SERVER_ERROR, Json(ApiError { error: "inventory task failed" })))?
    .map_err(|_| (StatusCode::SERVICE_UNAVAILABLE, Json(ApiError { error: "lsblk unavailable" })))?;
    let parsed: Value = serde_json::from_str(&output)
        .map_err(|_| (StatusCode::INTERNAL_SERVER_ERROR, Json(ApiError { error: "invalid lsblk JSON" })))?;
    Ok(Json(parsed))
}

async fn storage_summary(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
) -> Result<Json<Value>, (StatusCode, Json<ApiError>)> {
    if !authorized(&headers, &state) {
        return Err((StatusCode::UNAUTHORIZED, Json(ApiError { error: "unauthorized" })));
    }
    let path = state.cache_path.clone();
    let result = tokio::task::spawn_blocking(move || {
        let mounted_at = command_output("findmnt", &["-n", "-o", "TARGET", "--target", &path])?;
        if mounted_at.trim() != path {
            return Ok::<_, String>(serde_json::json!({
                "mounted": false,
                "mount_path": path
            }));
        }
        let output = command_output("df", &["-B1", "--output=size,used,avail", &path])?;
        let line = output.lines().last().ok_or_else(|| "df returned no data".to_string())?;
        let values: Vec<u64> = line.split_whitespace()
            .map(|v| v.parse::<u64>().map_err(|_| "invalid df value".to_string()))
            .collect::<Result<Vec<_>, String>>()?;
        if values.len() != 3 { return Err("unexpected df output".to_string()); }
        Ok::<_, String>(serde_json::json!({
            "mounted": true,
            "size_bytes": values[0],
            "used_bytes": values[1],
            "available_bytes": values[2],
            "mount_path": path
        }))
    }).await
      .map_err(|_| (StatusCode::INTERNAL_SERVER_ERROR, Json(ApiError { error: "summary task failed" })))?;
    match result {
        Ok(value) => Ok(Json(value)),
        Err(_) => Err((StatusCode::SERVICE_UNAVAILABLE, Json(ApiError { error: "cache filesystem is not mounted or df failed" }))),
    }
}

async fn unbound_status(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
) -> Result<Json<Value>, (StatusCode, Json<ApiError>)> {
    if !authorized(&headers, &state) {
        return Err((StatusCode::UNAUTHORIZED, Json(ApiError { error: "unauthorized" })));
    }
    let result = tokio::task::spawn_blocking(|| {
        let active = Command::new("systemctl").args(["is-active", "unbound"]).output()
            .map(|o| String::from_utf8_lossy(&o.stdout).trim() == "active")
            .unwrap_or(false);
        let stats = Command::new("timeout").args(["2s", "unbound-control", "stats_noreset"]).output().ok()
            .filter(|o| o.status.success())
            .map(|o| String::from_utf8_lossy(&o.stdout).to_string());
        serde_json::json!({
            "service": "unbound",
            "active": active,
            "statistics_available": stats.is_some(),
            "statistics": stats.unwrap_or_default()
        })
    }).await
      .map_err(|_| (StatusCode::INTERNAL_SERVER_ERROR, Json(ApiError { error: "Unbound status task failed" })))?;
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
        .with_state(state);

    let address = env::var("XCACHE_BIND").unwrap_or_else(|_| "127.0.0.1:8787".to_string());
    let listener = TcpListener::bind(&address).await.expect("bind XCache API listener");
    eprintln!("xcache-agent listening on {address}");
    axum::serve(listener, app).await.expect("serve XCache API");
}
