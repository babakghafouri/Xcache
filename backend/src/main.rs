pub mod storage_graph;
pub mod storage_lvm;
pub mod storage_policy;
pub mod storage_sysfs;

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
fn stable_aliases(
    directory: &std::path::Path,
) -> std::io::Result<std::collections::BTreeMap<String, Vec<String>>> {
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
    Ok(aliases)
}

// A failed or empty ancestry probe is not evidence of an unprotected disk.

/// Classify blkid low-level probe exit codes without treating execution errors as blank media.
/// util-linux: 0 = signature found, 2 = no identifiable signature, 8 = ambivalent signatures.
fn signature_evidence_from_blkid_status(code: Option<i32>) -> Option<bool> {
    match code {
        Some(0) | Some(8) => Some(true),
        Some(2) => Some(false),
        _ => None,
    }
}

/// Probe only whole-disk nodes. The command is read-only and receives the device as one argv item.
fn probe_disk_signature(path: &str) -> Option<bool> {
    if !path.starts_with("/dev/") {
        return None;
    }
    let output = Command::new("timeout")
        .args(["5s", "blkid", "-p", "-o", "export", "--", path])
        .output()
        .ok()?;
    signature_evidence_from_blkid_status(output.status.code())
}

/// Decode the octal escapes used by procfs for swap filenames.
fn decode_proc_path(path: &str) -> Option<String> {
    let decoded = path
        .replace("\\040", " ")
        .replace("\\011", "\t")
        .replace("\\134", "\\");
    if !decoded.starts_with('/') || decoded.contains('\n') || decoded.contains('\0') {
        return None;
    }
    Some(decoded)
}

/// Parse active swap block-device paths from /proc/swaps.
fn parse_swap_device_paths(contents: &str) -> std::collections::BTreeSet<String> {
    contents
        .lines()
        .skip(1)
        .filter_map(|line| line.split_whitespace().next())
        .filter(|path| path.starts_with("/dev/"))
        .map(|path| {
            fs::canonicalize(path)
                .unwrap_or_else(|_| std::path::PathBuf::from(path))
                .to_string_lossy()
                .into_owned()
        })
        .collect()
}

/// Parse active swap-file paths separately; they must be traced to the
/// backing filesystem before any disk can be considered free of swap use.
fn parse_swap_file_paths(contents: &str) -> Option<Vec<String>> {
    let mut files = Vec::new();
    for line in contents.lines().skip(1) {
        let mut fields = line.split_whitespace();
        let filename = fields.next()?;
        let kind = fields.next()?;
        match kind {
            "partition" => {}
            "file" => files.push(decode_proc_path(filename)?),
            _ => return None,
        }
    }
    Some(files)
}

/// Resolve a swap file through findmnt and lsblk's inverse topology. If the
/// filesystem source cannot be proven as a block-device chain, discovery is
/// unknown and admission remains blocked.
fn resolve_swap_file_backing_paths(path: &str) -> Option<std::collections::BTreeSet<String>> {
    if !path.starts_with('/') || path.contains('\n') || path.contains('\0') {
        return None;
    }
    let source = Command::new("timeout")
        .args(["5s", "findmnt", "-n", "-o", "SOURCE", "--target", path])
        .output()
        .ok()
        .filter(|output| output.status.success())?;
    let source = String::from_utf8_lossy(&source.stdout).trim().to_string();
    if !source.starts_with("/dev/") || source.contains('[') || source.contains(']') {
        return None;
    }
    let topology = Command::new("timeout")
        .args([
            "5s",
            "lsblk",
            "--inverse",
            "--noheadings",
            "--paths",
            "--output",
            "PATH",
            &source,
        ])
        .output()
        .ok()
        .filter(|output| output.status.success())?;
    let paths = String::from_utf8_lossy(&topology.stdout)
        .lines()
        .map(str::trim)
        .filter(|line| line.starts_with("/dev/"))
        .map(str::to_string)
        .collect::<std::collections::BTreeSet<_>>();
    if paths.is_empty() || !paths.contains(&source) {
        None
    } else {
        Some(paths)
    }
}

/// Read swap state independently of lsblk. Any unresolvable active swap file
/// makes the complete probe unknown rather than silently clearing swap hazards.
fn active_swap_device_paths() -> Option<std::collections::BTreeSet<String>> {
    let contents = fs::read_to_string("/proc/swaps").ok()?;
    let mut paths = parse_swap_device_paths(&contents);
    for swap_file in parse_swap_file_paths(&contents)? {
        let backing = resolve_swap_file_backing_paths(&swap_file)?;
        paths.extend(backing);
    }
    Some(paths)
}

/// Convert one lsblk JSON node into conservative policy evidence.
/// Probes that lsblk cannot authoritatively answer remain unknown.
fn disk_evidence_from_lsblk(
    node: &Value,
    aliases: &std::collections::BTreeMap<String, Vec<String>>,
    system_ancestors: &[String],
    ancestry_observed: bool,
    inherited_system_protection: bool,
    swap_paths: Option<&std::collections::BTreeSet<String>>,
) -> storage_policy::DiskEvidence {
    let path = node.get("path").and_then(Value::as_str);
    let kind = node.get("type").and_then(Value::as_str);
    let filesystem = node.get("fstype").and_then(Value::as_str);
    let stable_device_id = path
        .and_then(|path| aliases.get(path))
        .and_then(|items| items.first())
        .cloned();
    let mounted = if filesystem == Some("swap") {
        Some(true)
    } else {
        node.get("mountpoints")
            .and_then(Value::as_array)
            .map(|mounts| Some(!mounts.iter().all(Value::is_null)))
            .unwrap_or(None)
    };
    let partitioned = node
        .get("children")
        .and_then(Value::as_array)
        .map(|children| Some(!children.is_empty()))
        .unwrap_or(None);
    let read_only = node.get("ro").and_then(|value| {
        value
            .as_bool()
            .or_else(|| value.as_u64().map(|number| number != 0))
            .or_else(|| {
                value.as_str().and_then(|text| match text {
                    "0" => Some(false),
                    "1" => Some(true),
                    _ => None,
                })
            })
    });
    storage_policy::DiskEvidence {
        stable_device_id,
        whole_disk: kind.map(|kind| kind == "disk"),
        // Protection flows from every root-chain node to all descendants in
        // the normal lsblk tree. This prevents a child device from escaping
        // protection merely because --inverse reports its parent.
        system_disk_or_ancestor: if inherited_system_protection {
            Some(true)
        } else if ancestry_observed {
            path.map(|path| system_ancestors.iter().any(|ancestor| ancestor == path))
        } else {
            None
        },
        mounted,
        swap: if filesystem == Some("swap") {
            Some(true)
        } else {
            path.and_then(|path| {
                swap_paths.map(|paths| {
                    let canonical =
                        fs::canonicalize(path).unwrap_or_else(|_| std::path::PathBuf::from(path));
                    paths.contains(canonical.to_string_lossy().as_ref()) || paths.contains(path)
                })
            })
        },
        raid_member: if matches!(kind, Some("raid" | "md"))
            || filesystem == Some("linux_raid_member")
        {
            Some(true)
        } else {
            path.and_then(probe_raid_member)
        },
        partitioned,
        signatures_present: filesystem
            .filter(|value| !value.is_empty())
            .map(|_| true)
            .or_else(|| {
                (kind == Some("disk"))
                    .then(|| path.and_then(probe_disk_signature))
                    .flatten()
            }),
        lvm_physical_volume: if kind == Some("lvm") || filesystem == Some("LVM2_member") {
            Some(true)
        } else {
            path.and_then(probe_lvm_physical_volume)
        },
        read_only,
    }
}

/// Classify pvs output conservatively. Empty successful output means no PV was
/// reported for the explicitly restricted device; malformed output is UNKNOWN.
fn lvm_pv_evidence_from_output(success: bool, stdout: &str, expected_path: &str) -> Option<bool> {
    if !success || !expected_path.starts_with("/dev/") {
        return None;
    }
    let entries: Vec<&str> = stdout
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .collect();
    if entries.is_empty() {
        return Some(false);
    }
    // A PV reported for a different path is not evidence about this candidate.
    // Mixed or unexpected output is ambiguous and therefore remains UNKNOWN.
    if entries.iter().all(|entry| *entry == expected_path) {
        Some(true)
    } else {
        None
    }
}

/// Probe LVM metadata without changing it. The device filter prevents unrelated
/// host PVs from being mistaken for metadata on the candidate disk.
fn probe_lvm_physical_volume(path: &str) -> Option<bool> {
    if !path.starts_with("/dev/") || !std::path::Path::new(path).exists() {
        return None;
    }
    let output = Command::new("timeout")
        .args([
            "5s",
            "pvs",
            "--readonly",
            "--noheadings",
            "--options",
            "pv_name",
            "--devices",
            path,
        ])
        .output()
        .ok()?;
    lvm_pv_evidence_from_output(
        output.status.success(),
        &String::from_utf8_lossy(&output.stdout),
        path,
    )
}

/// A successful mdadm export containing MD_UUID is positive RAID-member evidence.
/// A missing utility, non-zero status, timeout, or unrecognized output remains UNKNOWN:
/// mdadm's generic failure status is not proof that a device has no RAID metadata.
fn raid_member_from_mdadm_export(success: bool, stdout: &str) -> Option<bool> {
    if success
        && stdout.lines().any(|line| {
            line.strip_prefix("MD_UUID=")
                .is_some_and(|uuid| !uuid.trim().is_empty())
        })
    {
        Some(true)
    } else {
        None
    }
}

/// Classify a successful, headerless wipefs --no-act TYPE listing.
/// Empty output is negative signature evidence; execution errors are UNKNOWN.
fn wipefs_signature_evidence(success: bool, stdout: &str) -> Option<bool> {
    if !success {
        return None;
    }
    Some(stdout.lines().any(|line| !line.trim().is_empty()))
}

/// RAID absence requires two independent successful negative probes.
/// mdadm's generic non-zero result alone is never interpreted as "not RAID".
fn raid_member_evidence(
    mdadm_success: bool,
    mdadm_stdout: &str,
    wipefs_no_signatures: Option<bool>,
    blkid_status: Option<i32>,
) -> Option<bool> {
    if raid_member_from_mdadm_export(mdadm_success, mdadm_stdout) == Some(true) {
        return Some(true);
    }
    match (
        wipefs_no_signatures,
        signature_evidence_from_blkid_status(blkid_status),
    ) {
        (Some(false), Some(false)) => Some(false),
        _ => None,
    }
}

/// Read-only RAID probe. A negative result requires independent clean
/// signature scans; mdadm failure by itself remains inconclusive.
fn probe_raid_member(path: &str) -> Option<bool> {
    if !path.starts_with("/dev/") {
        return None;
    }
    let mdadm = Command::new("timeout")
        .args(["5s", "mdadm", "--examine", "--export", "--", path])
        .output()
        .ok()?;
    let mdadm_stdout = std::str::from_utf8(&mdadm.stdout).ok()?;

    let wipefs = Command::new("timeout")
        .args([
            "5s",
            "wipefs",
            "--no-act",
            "--noheadings",
            "--output",
            "TYPE",
            "--",
            path,
        ])
        .output()
        .ok()?;
    let wipefs_stdout = std::str::from_utf8(&wipefs.stdout).ok()?;
    let wipefs_no_signatures = wipefs_signature_evidence(wipefs.status.success(), wipefs_stdout);

    let blkid = Command::new("timeout")
        .args(["5s", "blkid", "-p", "-o", "export", "--", path])
        .output()
        .ok()?;
    raid_member_evidence(
        mdadm.status.success(),
        mdadm_stdout,
        wipefs_no_signatures,
        blkid.status.code(),
    )
}

/// A root ancestry chain is observed only when the exact root source is
/// present and every reported entry is a device path. Non-empty but unrelated
/// output is not proof of protection and must remain unknown.
fn root_ancestry_status(root_source: &str, ancestors: &[String]) -> &'static str {
    if !root_source.starts_with("/dev/")
        || ancestors.is_empty()
        || ancestors.iter().any(|path| !path.starts_with("/dev/"))
    {
        return "unknown";
    }

    if ancestors.iter().any(|path| path == root_source) {
        "observed"
    } else {
        "unknown"
    }
}

/// Attach read-only policy results to each lsblk node for API consumers.
/// Unknown probes remain explicit; this function never authorizes mutations.
fn annotate_device_tree(
    node: &Value,
    aliases: &std::collections::BTreeMap<String, Vec<String>>,
    system_ancestors: &[String],
    ancestry_observed: bool,
    inherited_system_protection: bool,
    swap_paths: Option<&std::collections::BTreeSet<String>>,
) -> Value {
    let path = node.get("path").and_then(Value::as_str);
    let directly_protected = ancestry_observed
        && path.is_some_and(|path| system_ancestors.iter().any(|ancestor| ancestor == path));
    let protected_for_descendants = inherited_system_protection || directly_protected;
    let evidence = disk_evidence_from_lsblk(
        node,
        aliases,
        system_ancestors,
        ancestry_observed,
        inherited_system_protection,
        swap_paths,
    );
    let eligibility = evidence.eligibility();
    let (status, reasons): (&str, Vec<&str>) = match eligibility {
        storage_policy::Eligibility::EligibleForPreview => ("eligible_for_preview", Vec::new()),
        storage_policy::Eligibility::NotEligible { reasons } => ("not_eligible", reasons),
        storage_policy::Eligibility::Unknown { reasons } => ("unknown", reasons),
    };
    let mut annotated = node.clone();
    if let Some(object) = annotated.as_object_mut() {
        object.insert(
            "storage_eligibility".to_string(),
            serde_json::json!({ "status": status, "reasons": reasons }),
        );
        if let Some(children) = object.get_mut("children").and_then(Value::as_array_mut) {
            for child in children {
                *child = annotate_device_tree(
                    child,
                    aliases,
                    system_ancestors,
                    ancestry_observed,
                    protected_for_descendants,
                    swap_paths,
                );
            }
        }
    }
    annotated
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

        let (aliases, aliases_value) = match stable_aliases(std::path::Path::new("/dev/disk/by-id")) {
            Ok(aliases) => {
                let value = serde_json::json!(aliases);
                (aliases, Some(value))
            }
            Err(_) => (std::collections::BTreeMap::new(), None),
        };
        let ancestry_observed = root_ancestry_status(&root_source, &system_ancestors) == "observed";
        let swap_paths = active_swap_device_paths();
        let blockdevices = inventory["blockdevices"]
            .as_array()
            .map(|devices| {
                devices
                    .iter()
                    .map(|device| {
                        annotate_device_tree(
                            device,
                            &aliases,
                            &system_ancestors,
                            ancestry_observed,
                            false,
                            swap_paths.as_ref(),
                        )
                    })
                    .collect::<Vec<_>>()
            })
            .unwrap_or_default();
        Ok::<_, String>(serde_json::json!({
            "stable_aliases": aliases_value,
            "blockdevices": blockdevices,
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

async fn storage_lvm_inventory(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
) -> Result<Json<Value>, (StatusCode, Json<ApiError>)> {
    if !authorized(&headers, &state) {
        return Err(unauthorized());
    }
    let result = tokio::task::spawn_blocking(storage_lvm::inventory)
        .await
        .map_err(|_| internal_error("LVM inventory task failed"))?;
    Ok(Json(result))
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
        .route("/api/v1/storage/lvm", get(storage_lvm_inventory))
        .route("/api/v1/storage/summary", get(storage_summary))
        .route("/api/v1/dns/unbound", get(unbound_status))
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
    fn proc_swaps_parser_separates_block_devices_and_swap_files() {
        let contents = "Filename Type Size Used Priority\n/dev/sdb1 partition 1048572 0 -2\n/swapfile file 1048572 0 -3\n/swap\\040with\\040spaces file 1048572 0 -4\n";
        let devices = parse_swap_device_paths(contents);
        let files = parse_swap_file_paths(contents).expect("valid proc swaps output");
        assert!(devices.contains("/dev/sdb1"));
        assert!(!devices.contains("/swapfile"));
        assert_eq!(files, vec!["/swapfile", "/swap with spaces"]);
    }

    #[test]
    fn malformed_swap_file_paths_make_the_probe_unknown() {
        let contents = "Filename Type Size Used Priority\nrelative-swapfile file 1048572 0 -3\n";
        assert_eq!(parse_swap_file_paths(contents), None);
        let unknown_kind = "Filename Type Size Used Priority\n/swapfile unknown 1048572 0 -3\n";
        assert_eq!(parse_swap_file_paths(unknown_kind), None);
    }

    #[test]
    fn swap_file_backing_resolution_rejects_non_block_and_unresolved_sources() {
        assert!(resolve_swap_file_backing_paths("relative/swapfile").is_none());
        assert!(resolve_swap_file_backing_paths("/swapfile\nother").is_none());
    }

    #[test]
    fn independently_observed_swap_device_is_rejected() {
        let node = serde_json::json!({
            "path": "/synthetic/sdb", "type": "disk", "fstype": null,
            "mountpoints": [], "children": [], "ro": false
        });
        let aliases = std::collections::BTreeMap::from([(
            "/synthetic/sdb".to_string(),
            vec!["/dev/disk/by-id/wwn-test".to_string()],
        )]);
        let swaps = std::collections::BTreeSet::from(["/synthetic/sdb".to_string()]);
        let evidence = disk_evidence_from_lsblk(&node, &aliases, &[], true, false, Some(&swaps));
        assert_eq!(evidence.swap, Some(true));
        assert!(matches!(
            evidence.eligibility(),
            storage_policy::Eligibility::NotEligible { .. }
        ));
    }

    #[test]
    fn blkid_exit_codes_are_classified_conservatively() {
        assert_eq!(signature_evidence_from_blkid_status(Some(0)), Some(true));
        assert_eq!(signature_evidence_from_blkid_status(Some(2)), Some(false));
        assert_eq!(signature_evidence_from_blkid_status(Some(8)), Some(true));
        assert_eq!(signature_evidence_from_blkid_status(Some(4)), None);
        assert_eq!(signature_evidence_from_blkid_status(Some(124)), None);
        assert_eq!(signature_evidence_from_blkid_status(None), None);
    }

    #[test]
    fn signature_probe_rejects_non_device_paths_without_execution() {
        assert_eq!(probe_disk_signature("relative/sdb"), None);
        assert_eq!(probe_disk_signature("/etc/passwd"), None);
    }

    #[test]
    fn lsblk_empty_fstype_never_proves_a_blank_disk() {
        let node = serde_json::json!({
            "path": "/synthetic/sdb", "type": "disk", "fstype": null,
            "mountpoints": [], "children": [], "ro": false
        });
        let aliases = std::collections::BTreeMap::from([(
            "/synthetic/sdb".to_string(),
            vec!["/dev/disk/by-id/wwn-test".to_string()],
        )]);
        let evidence = disk_evidence_from_lsblk(
            &node,
            &aliases,
            &[],
            true,
            false,
            Some(&std::collections::BTreeSet::new()),
        );
        assert_eq!(
            evidence.stable_device_id.as_deref(),
            Some("/dev/disk/by-id/wwn-test")
        );
        assert_eq!(evidence.signatures_present, None);
        assert_eq!(evidence.swap, Some(false));
        assert!(matches!(
            evidence.eligibility(),
            storage_policy::Eligibility::Unknown { .. }
        ));
    }

    #[test]
    fn lsblk_partition_and_mount_evidence_is_rejected() {
        let node = serde_json::json!({
            "path": "/synthetic/sdb", "type": "disk", "fstype": null,
            "mountpoints": ["/srv/data"], "children": [{"path": "/synthetic/sdb1"}], "ro": false
        });
        let aliases = std::collections::BTreeMap::from([(
            "/synthetic/sdb".to_string(),
            vec!["/dev/disk/by-id/wwn-test".to_string()],
        )]);
        let evidence = disk_evidence_from_lsblk(
            &node,
            &aliases,
            &[],
            true,
            false,
            Some(&std::collections::BTreeSet::new()),
        );
        assert!(matches!(
            evidence.eligibility(),
            storage_policy::Eligibility::NotEligible { .. }
        ));
    }

    #[test]
    fn lvm_probe_output_must_match_the_exact_candidate_device() {
        assert_eq!(
            lvm_pv_evidence_from_output(true, "", "/dev/sdb"),
            Some(false)
        );
        assert_eq!(
            lvm_pv_evidence_from_output(true, "  /dev/sdb  \n", "/dev/sdb"),
            Some(true)
        );
        assert_eq!(
            lvm_pv_evidence_from_output(true, "/dev/sdc\n", "/dev/sdb"),
            None
        );
        assert_eq!(
            lvm_pv_evidence_from_output(true, "/dev/sdb\n/dev/sdc\n", "/dev/sdb"),
            None
        );
        assert_eq!(lvm_pv_evidence_from_output(false, "", "/dev/sdb"), None);
        assert_eq!(
            lvm_pv_evidence_from_output(true, "not-a-device", "/dev/sdb"),
            None
        );
        assert_eq!(lvm_pv_evidence_from_output(true, "", "relative/sdb"), None);
    }

    #[test]
    fn lvm_probe_rejects_non_device_paths_without_execution() {
        assert_eq!(probe_lvm_physical_volume("relative/sdb"), None);
        assert_eq!(probe_lvm_physical_volume("/etc/passwd"), None);
    }

    #[test]
    fn mdadm_export_requires_positive_uuid_evidence() {
        assert_eq!(
            raid_member_from_mdadm_export(true, "MD_UUID=1234-ABCD\nMD_LEVEL=raid1\n"),
            Some(true)
        );
        assert_eq!(
            raid_member_from_mdadm_export(true, "MD_LEVEL=raid1\n"),
            None
        );
        assert_eq!(raid_member_from_mdadm_export(false, ""), None);
        assert_eq!(
            raid_member_from_mdadm_export(false, "MD_UUID=1234-ABCD\n"),
            None
        );
    }

    #[test]
    fn wipefs_empty_output_is_negative_only_after_success() {
        assert_eq!(wipefs_signature_evidence(true, ""), Some(false));
        assert_eq!(wipefs_signature_evidence(true, "  \n"), Some(false));
        assert_eq!(
            wipefs_signature_evidence(true, "linux_raid_member\n"),
            Some(true)
        );
        assert_eq!(wipefs_signature_evidence(false, ""), None);
    }

    #[test]
    fn raid_absence_requires_two_independent_clean_signature_probes() {
        assert_eq!(
            raid_member_evidence(false, "", Some(false), Some(2)),
            Some(false)
        );
        assert_eq!(raid_member_evidence(false, "", None, Some(2)), None);
        assert_eq!(raid_member_evidence(false, "", Some(false), Some(4)), None);
        assert_eq!(raid_member_evidence(false, "", Some(true), Some(2)), None);
        assert_eq!(
            raid_member_evidence(true, "MD_UUID=1234-ABCD\n", Some(false), Some(2)),
            Some(true)
        );
    }

    #[test]
    fn raid_probe_rejects_non_device_paths_without_execution() {
        assert_eq!(probe_raid_member("relative/sdb"), None);
        assert_eq!(probe_raid_member("/etc/passwd"), None);
    }

    #[test]
    fn root_chain_protection_is_inherited_by_all_descendants() {
        let tree = serde_json::json!({
            "path": "/synthetic/sda", "type": "disk", "fstype": null,
            "mountpoints": [], "children": [{
                "path": "/synthetic/sda1", "type": "part", "fstype": null,
                "mountpoints": [], "children": [], "ro": false
            }], "ro": false
        });
        let aliases = std::collections::BTreeMap::from([
            (
                "/synthetic/sda".to_string(),
                vec!["/dev/disk/by-id/wwn-root".to_string()],
            ),
            (
                "/synthetic/sda1".to_string(),
                vec!["/dev/disk/by-id/wwn-root-part1".to_string()],
            ),
        ]);
        let annotated = annotate_device_tree(
            &tree,
            &aliases,
            &["/synthetic/sda".to_string()],
            true,
            false,
            Some(&std::collections::BTreeSet::new()),
        );
        let child = &annotated["children"][0];
        assert_eq!(child["storage_eligibility"]["status"], "not_eligible");
        assert!(child["storage_eligibility"]["reasons"]
            .as_array()
            .expect("eligibility reasons")
            .iter()
            .any(|reason| reason == "system_disk_or_ancestor"));
    }

    #[test]
    fn root_ancestry_requires_the_exact_root_source_in_the_chain() {
        assert_eq!(
            root_ancestry_status("/dev/sda1", &["/dev/sda1".into(), "/dev/sda".into()]),
            "observed"
        );
    }

    #[test]
    fn root_ancestry_rejects_nonempty_but_unrelated_output() {
        assert_eq!(
            root_ancestry_status("/dev/sda1", &["/dev/nvme0n1".into()]),
            "unknown"
        );
    }

    #[test]
    fn root_ancestry_rejects_missing_or_non_device_evidence() {
        assert_eq!(root_ancestry_status("/dev/sda1", &[]), "unknown");
        assert_eq!(
            root_ancestry_status("overlay", &["/dev/sda".into()]),
            "unknown"
        );
        assert_eq!(
            root_ancestry_status("/dev/sda1", &["/dev/sda1".into(), "not-a-device".into()]),
            "unknown"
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
