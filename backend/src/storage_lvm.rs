//! Read-only LVM inventory for XCache storage discovery.
//!
//! This module never changes LVM metadata. A failed, timed-out, or malformed
//! report is represented as unknown rather than as an empty inventory.

use serde_json::Value;
use std::process::Command;

#[derive(Debug, Clone, PartialEq)]
pub struct LvmReport {
    pub status: &'static str,
    pub rows: Vec<Value>,
}

fn parse_report(success: bool, stdout: &str, report_key: &str) -> LvmReport {
    if !success {
        return LvmReport {
            status: "unknown",
            rows: Vec::new(),
        };
    }
    let Ok(value) = serde_json::from_str::<Value>(stdout) else {
        return LvmReport {
            status: "unknown",
            rows: Vec::new(),
        };
    };
    let Some(rows) = value
        .get("report")
        .and_then(Value::as_array)
        .and_then(|reports| reports.iter().find_map(|report| report.get(report_key)))
        .and_then(Value::as_array)
    else {
        return LvmReport {
            status: "unknown",
            rows: Vec::new(),
        };
    };
    if rows.iter().any(|row| !row.is_object()) {
        return LvmReport {
            status: "unknown",
            rows: Vec::new(),
        };
    }
    LvmReport {
        status: "observed",
        rows: rows.clone(),
    }
}

fn collect_report(program: &str, columns: &str, report_key: &str) -> LvmReport {
    let output = Command::new("timeout")
        .args([
            "5s",
            program,
            "--readonly",
            "--reportformat",
            "json",
            "--units",
            "b",
            "--nosuffix",
            "--options",
            columns,
        ])
        .output();
    match output {
        Ok(output) => parse_report(
            output.status.success(),
            &String::from_utf8_lossy(&output.stdout),
            report_key,
        ),
        Err(_) => LvmReport {
            status: "unknown",
            rows: Vec::new(),
        },
    }
}

/// Query one row per LV segment so multi-PV and striped/other layouts are not
/// collapsed into a single LV summary. The raw device field is evidence only:
/// callers must resolve every referenced PV to a canonical physical device
/// before making any safety decision.
fn collect_segment_report() -> LvmReport {
    let output = Command::new("timeout")
        .args([
            "5s",
            "lvs",
            "--readonly",
            "--segments",
            "--reportformat",
            "json",
            "--units",
            "b",
            "--nosuffix",
            "--options",
            "lv_name,vg_name,segtype,seg_start,seg_size,devices",
        ])
        .output();
    match output {
        Ok(output) => parse_report(
            output.status.success(),
            &String::from_utf8_lossy(&output.stdout),
            "lv",
        ),
        Err(_) => LvmReport {
            status: "unknown",
            rows: Vec::new(),
        },
    }
}

/// Parse LVM's segment device list without treating unresolved or malformed
/// tokens as physical-device evidence. LVM appends a PE offset in parentheses.
fn parse_segment_device_paths(devices: &str) -> Option<Vec<String>> {
    let mut paths = Vec::new();
    for token in devices.split(',') {
        let token = token.trim();
        let open = token.rfind('(')?;
        if !token.ends_with(')') || token[open + 1..token.len() - 1].parse::<u64>().is_err() {
            return None;
        }
        let path = &token[..open];
        let mut components = path.split('/');
        if components.next() != Some("")
            || components.next() != Some("dev")
            || components
                .clone()
                .any(|part| part.is_empty() || part == "." || part == "..")
            || components.next().is_none()
        {
            return None;
        }
        paths.push(path.to_string());
    }
    if paths.is_empty() {
        None
    } else {
        Some(paths)
    }
}

/// Preserve raw segment rows and add a separately classified parsed-path view.
/// Parsed paths are not canonicalized and must never be treated as resolved PVs.
fn annotate_segment_rows(report: &mut LvmReport) {
    if report.status != "observed" {
        return;
    }
    for row in &mut report.rows {
        let parsed = row
            .get("devices")
            .and_then(Value::as_str)
            .and_then(parse_segment_device_paths);
        if let Some(object) = row.as_object_mut() {
            object.insert(
                "device_mapping_status".into(),
                Value::String(if parsed.is_some() {
                    "parsed".into()
                } else {
                    "unknown".into()
                }),
            );
            object.insert(
                "device_paths".into(),
                parsed.map_or(Value::Null, |paths| serde_json::json!(paths)),
            );
        }
    }
}

/// Return independent PV, VG, LV, and LV-segment reports. Empty observed
/// arrays mean that the corresponding read-only LVM command succeeded and
/// reported no objects. Segment rows are not yet a physical dependency graph.
pub fn inventory() -> Value {
    let pvs = collect_report("pvs", "pv_name,vg_name,pv_size,pv_free,pv_attr", "pv");
    let vgs = collect_report(
        "vgs",
        "vg_name,pv_count,lv_count,vg_size,vg_free,vg_attr",
        "vg",
    );
    let lvs = collect_report(
        "lvs",
        "lv_name,vg_name,lv_size,lv_attr,segtype,devices",
        "lv",
    );
    let mut segments = collect_segment_report();
    annotate_segment_rows(&mut segments);
    serde_json::json!({
        "read_only": true,
        "mutation_enabled": false,
        "reports": {
            "physical_volumes": { "status": pvs.status, "items": pvs.rows },
            "volume_groups": { "status": vgs.status, "items": vgs.rows },
            "logical_volumes": { "status": lvs.status, "items": lvs.rows },
            "logical_volume_segments": { "status": segments.status, "items": segments.rows }
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_a_valid_empty_inventory_as_observed() {
        let input = r#"{ "report": [{ "pv": [] }] }"#;
        let result = parse_report(true, input, "pv");
        assert_eq!(result.status, "observed");
        assert!(result.rows.is_empty());
    }

    #[test]
    fn parses_structured_rows_without_coercing_values() {
        let input = r#"{ "report": [{ "vg": [{ "vg_name": "cache-vg", "pv_count": "2", "vg_size": "1000" }] }] }"#;
        let result = parse_report(true, input, "vg");
        assert_eq!(result.status, "observed");
        assert_eq!(result.rows[0]["vg_name"], "cache-vg");
        assert_eq!(result.rows[0]["pv_count"], "2");
    }

    #[test]
    fn parses_each_lv_segment_and_preserves_device_mapping() {
        let input = r#"{
            "report": [{
                "lv": [
                    {"lv_name":"cache","vg_name":"vg0","segtype":"linear","seg_start":"0","seg_size":"100","devices":"/dev/sdb(0)"},
                    {"lv_name":"cache","vg_name":"vg0","segtype":"linear","seg_start":"100","seg_size":"100","devices":"/dev/sdc(0)"}
                ]
            }]
        }"#;
        let result = parse_report(true, input, "lv");
        assert_eq!(result.status, "observed");
        assert_eq!(result.rows.len(), 2);
        assert_eq!(result.rows[0]["devices"], "/dev/sdb(0)");
        assert_eq!(result.rows[1]["devices"], "/dev/sdc(0)");
        assert_eq!(result.rows[0]["segtype"], "linear");
    }

    #[test]
    fn parses_multiple_segment_devices_and_strips_pe_offsets() {
        assert_eq!(
            parse_segment_device_paths("/dev/sdb(0), /dev/mapper/cache-pv(128)"),
            Some(vec![
                "/dev/sdb".to_string(),
                "/dev/mapper/cache-pv".to_string()
            ])
        );
    }

    #[test]
    fn malformed_or_unresolved_segment_device_mapping_is_unknown() {
        for input in [
            "",
            "[unknown]",
            "-",
            "/dev/sdb",
            "/dev/sdb(x)",
            "/dev/../sdb(0)",
            "/dev/./sdb(0)",
            "/dev//sdb(0)",
            "/dev/sdb/(0)",
            "/dev(0)",
        ] {
            assert_eq!(parse_segment_device_paths(input), None, "{input}");
        }
    }

    #[test]
    fn annotates_segment_mapping_without_claiming_physical_resolution() {
        let mut report = parse_report(
            true,
            r#"{ "report": [{ "lv": [
                {"devices":"/dev/sdb(0),/dev/sdc(0)"},
                {"devices":"[unknown]"}
            ] }] }"#,
            "lv",
        );
        annotate_segment_rows(&mut report);
        assert_eq!(report.rows[0]["device_mapping_status"], "parsed");
        assert_eq!(report.rows[0]["device_paths"].as_array().unwrap().len(), 2);
        assert_eq!(report.rows[1]["device_mapping_status"], "unknown");
        assert!(report.rows[1]["device_paths"].is_null());
    }

    #[test]
    fn segment_report_failure_is_unknown_not_an_empty_layout() {
        let result = parse_report(false, r#"{ "report": [{ "lv": [] }] }"#, "lv");
        assert_eq!(result.status, "unknown");
        assert!(result.rows.is_empty());
    }

    #[test]
    fn malformed_segment_rows_are_unknown() {
        assert_eq!(
            parse_report(true, r#"{ "report": [{ "lv": [null] }] }"#, "lv").status,
            "unknown"
        );
    }

    #[test]
    fn command_failure_is_unknown_not_empty() {
        let result = parse_report(false, r#"{ "report": [{ "pv": [] }] }"#, "pv");
        assert_eq!(result.status, "unknown");
        assert!(result.rows.is_empty());
    }

    #[test]
    fn malformed_or_missing_report_is_unknown() {
        assert_eq!(parse_report(true, "not json", "pv").status, "unknown");
        assert_eq!(
            parse_report(true, r#"{ "report": [] }"#, "pv").status,
            "unknown"
        );
        assert_eq!(
            parse_report(true, r#"{ "report": [{ "pv": [null] }] }"#, "pv").status,
            "unknown"
        );
    }
}
