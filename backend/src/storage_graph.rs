//! Conservative resolver for block-device dependency graphs.
//!
//! This module is deliberately pure: it consumes an observed graph and never
//! probes or mutates host devices. Callers must mark dependency observations
//! complete only when every required kernel/sysfs edge was read successfully.
//! Any missing node, incomplete edge set, duplicate identity, or cycle makes
//! the result UNKNOWN. A resolved set is evidence, not write authorization.

use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BlockNode {
    /// Canonical kernel device path, e.g. /dev/sdb or /dev/dm-0.
    pub path: String,
    /// True only for a proven physical whole-disk node (not a partition or DM node).
    pub physical_disk: bool,
    /// Every immediate backing-device dependency observed for this node.
    pub dependencies: Vec<String>,
    /// False if any dependency source was unavailable or unsupported.
    pub dependencies_observed: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Resolution {
    /// Sorted, deduplicated physical disk paths found in the complete graph.
    pub physical_disks: Vec<String>,
    /// Stable machine-readable reasons. Non-empty reasons mean UNKNOWN.
    pub reasons: Vec<&'static str>,
}

impl Resolution {
    pub fn is_complete(&self) -> bool {
        self.reasons.is_empty() && !self.physical_disks.is_empty()
    }

    pub fn status(&self) -> &'static str {
        if self.is_complete() {
            "resolved"
        } else {
            "unknown"
        }
    }
}

fn valid_device_path(path: &str) -> bool {
    if !path.starts_with("/dev/") || path.contains('\0') || path.contains('\n') {
        return false;
    }
    let mut parts = path.split('/');
    parts.next() == Some("")
        && parts.next() == Some("dev")
        && parts
            .next()
            .is_some_and(|part| !part.is_empty() && part != "." && part != "..")
        && parts.all(|part| !part.is_empty() && part != "." && part != "..")
}

struct Walker<'a> {
    nodes: &'a BTreeMap<String, &'a BlockNode>,
    visiting: BTreeSet<String>,
    visited: BTreeSet<String>,
    disks: BTreeSet<String>,
    reasons: BTreeSet<&'static str>,
}

impl Walker<'_> {
    fn visit(&mut self, path: &str) {
        if self.visited.contains(path) {
            return;
        }
        if !valid_device_path(path) {
            self.reasons.insert("invalid_device_path");
            return;
        }
        if !self.visiting.insert(path.to_string()) {
            self.reasons.insert("dependency_cycle");
            return;
        }
        let Some((identity_matches, dependencies_observed, physical_disk, dependencies)) = self
            .nodes
            .get(path)
            .map(|node| {
                (
                    node.path == path,
                    node.dependencies_observed,
                    node.physical_disk,
                    node.dependencies.clone(),
                )
            })
        else {
            self.reasons.insert("dependency_node_missing");
            self.visiting.remove(path);
            return;
        };
        if !identity_matches {
            self.reasons.insert("dependency_identity_mismatch");
        }
        if !dependencies_observed {
            self.reasons.insert("dependency_probe_incomplete");
        } else if physical_disk {
            if !dependencies.is_empty() {
                self.reasons.insert("physical_disk_has_dependencies");
            } else {
                self.disks.insert(path.to_string());
            }
        } else if dependencies.is_empty() {
            self.reasons.insert("backing_devices_unresolved");
        } else {
            for dependency in &dependencies {
                self.visit(dependency);
            }
        }
        self.visiting.remove(path);
        self.visited.insert(path.to_string());
    }
}

/// Resolve a starting block node to physical whole disks.
///
/// Multiple physical disks are preserved (e.g. striped or linear LVM).
/// This does not imply redundancy: callers must not infer fault tolerance.
/// A partial traversal never returns a complete resolution.
pub fn resolve_physical_disks(start: &str, observed_nodes: &[BlockNode]) -> Resolution {
    let mut nodes = BTreeMap::new();
    let mut reasons = BTreeSet::new();
    for node in observed_nodes {
        if !valid_device_path(&node.path) {
            reasons.insert("invalid_device_path");
            continue;
        }
        if nodes.insert(node.path.clone(), node).is_some() {
            reasons.insert("duplicate_device_identity");
        }
    }

    let mut walker = Walker {
        nodes: &nodes,
        visiting: BTreeSet::new(),
        visited: BTreeSet::new(),
        disks: BTreeSet::new(),
        reasons,
    };
    walker.visit(start);
    Resolution {
        physical_disks: walker.disks.into_iter().collect(),
        reasons: walker.reasons.into_iter().collect(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn node(path: &str, physical_disk: bool, dependencies: &[&str]) -> BlockNode {
        BlockNode {
            path: path.into(),
            physical_disk,
            dependencies: dependencies.iter().map(|value| (*value).into()).collect(),
            dependencies_observed: true,
        }
    }

    #[test]
    fn resolves_single_physical_disk() {
        let graph = vec![node("/dev/sdb", true, &[])];
        let result = resolve_physical_disks("/dev/sdb", &graph);
        assert_eq!(result.status(), "resolved");
        assert_eq!(result.physical_disks, vec!["/dev/sdb"]);
        assert!(result.reasons.is_empty());
    }

    #[test]
    fn resolves_multi_pv_linear_or_striped_layout_without_claiming_redundancy() {
        let graph = vec![
            node("/dev/mapper/vg-cache", false, &["/dev/dm-0", "/dev/dm-1"]),
            node("/dev/dm-0", false, &["/dev/sdb"]),
            node("/dev/dm-1", false, &["/dev/sdc"]),
            node("/dev/sdb", true, &[]),
            node("/dev/sdc", true, &[]),
        ];
        let result = resolve_physical_disks("/dev/mapper/vg-cache", &graph);
        assert_eq!(result.status(), "resolved");
        assert_eq!(result.physical_disks, vec!["/dev/sdb", "/dev/sdc"]);
    }

    #[test]
    fn resolves_nested_device_mapper_dependencies() {
        let graph = vec![
            node("/dev/dm-2", false, &["/dev/dm-0"]),
            node("/dev/dm-0", false, &["/dev/sdd"]),
            node("/dev/sdd", true, &[]),
        ];
        let result = resolve_physical_disks("/dev/dm-2", &graph);
        assert_eq!(result.physical_disks, vec!["/dev/sdd"]);
        assert!(result.is_complete());
    }

    #[test]
    fn missing_dependency_makes_entire_result_unknown() {
        let graph = vec![node("/dev/dm-0", false, &["/dev/sdz"])];
        let result = resolve_physical_disks("/dev/dm-0", &graph);
        assert_eq!(result.status(), "unknown");
        assert!(result.physical_disks.is_empty());
        assert!(result.reasons.contains(&"dependency_node_missing"));
    }

    #[test]
    fn incomplete_dependency_probe_makes_result_unknown() {
        let mut item = node("/dev/dm-0", false, &["/dev/sdb"]);
        item.dependencies_observed = false;
        let graph = vec![item, node("/dev/sdb", true, &[])];
        let result = resolve_physical_disks("/dev/dm-0", &graph);
        assert_eq!(result.status(), "unknown");
        assert!(result.reasons.contains(&"dependency_probe_incomplete"));
    }

    #[test]
    fn cycles_are_rejected() {
        let graph = vec![
            node("/dev/dm-0", false, &["/dev/dm-1"]),
            node("/dev/dm-1", false, &["/dev/dm-0"]),
        ];
        let result = resolve_physical_disks("/dev/dm-0", &graph);
        assert_eq!(result.status(), "unknown");
        assert!(result.reasons.contains(&"dependency_cycle"));
    }

    #[test]
    fn duplicate_paths_are_rejected() {
        let graph = vec![node("/dev/sdb", true, &[]), node("/dev/sdb", true, &[])];
        let result = resolve_physical_disks("/dev/sdb", &graph);
        assert_eq!(result.status(), "unknown");
        assert!(result.reasons.contains(&"duplicate_device_identity"));
    }

    #[test]
    fn malformed_paths_are_rejected() {
        for path in ["/dev/../sdb", "/dev//sdb", "/dev/sdb/../sdc", "/etc/passwd"] {
            let result = resolve_physical_disks(path, &[]);
            assert_eq!(result.status(), "unknown", "{path}");
            assert!(result.reasons.contains(&"invalid_device_path"));
        }
    }

    #[test]
    fn non_physical_leaf_is_not_assumed_to_be_a_disk() {
        let graph = vec![node("/dev/loop0", false, &[])];
        let result = resolve_physical_disks("/dev/loop0", &graph);
        assert_eq!(result.status(), "unknown");
        assert!(result.reasons.contains(&"backing_devices_unresolved"));
    }
}
