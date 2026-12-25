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
    let segments = collect_segment_report();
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
