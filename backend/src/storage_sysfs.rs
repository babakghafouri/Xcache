//! Read-only Linux sysfs block topology collector.
//!
//! Sysfs is evidence only. Missing or unreadable edges remain unknown; this
//! module never writes to devices or grants storage-mutation authorization.

use crate::storage_graph::BlockNode;
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io;
use std::os::unix::fs::{FileTypeExt, MetadataExt};
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SysfsSnapshot {
    pub nodes: Vec<BlockNode>,
    pub stable_aliases: BTreeMap<String, Vec<String>>,
    pub status: &'static str,
    pub reasons: Vec<&'static str>,
}

#[derive(Debug)]
struct ObservedNode {
    path: String,
    sysfs_path: PathBuf,
    dev_number: String,
    partition: bool,
    has_device: bool,
    slaves: Vec<String>,
    dependencies_observed: bool,
}

fn read_trimmed(path: &Path) -> io::Result<String> {
    Ok(fs::read_to_string(path)?.trim().to_string())
}

fn valid_dev_number(value: &str) -> bool {
    let Some((major, minor)) = value.split_once(':') else {
        return false;
    };
    !major.is_empty()
        && !minor.is_empty()
        && major.bytes().all(|b| b.is_ascii_digit())
        && minor.bytes().all(|b| b.is_ascii_digit())
}

// Linux dev_t encoding (glibc major/minor layout).
fn linux_device_number(raw: u64) -> String {
    let major = ((raw >> 8) & 0xfff) | ((raw >> 32) & 0xfffff000);
    let minor = (raw & 0xff) | ((raw >> 12) & 0xffffff00);
    format!("{major}:{minor}")
}

fn collect_node(entry: &fs::DirEntry, dev_root: &Path) -> Result<ObservedNode, &'static str> {
    let sysfs_path = fs::canonicalize(entry.path()).map_err(|_| "sysfs_node_unreadable")?;
    let dev_number =
        read_trimmed(&sysfs_path.join("dev")).map_err(|_| "sysfs_dev_number_unreadable")?;
    if !valid_dev_number(&dev_number) {
        return Err("sysfs_dev_number_invalid");
    }

    if entry.file_name().to_str() != Some(dev_number.as_str()) {
        return Err("sysfs_dev_number_mismatch");
    }

    let name = sysfs_path
        .file_name()
        .and_then(|v| v.to_str())
        .ok_or("sysfs_node_name_invalid")?;
    if name.is_empty() || name.contains('/') {
        return Err("sysfs_node_name_invalid");
    }
    let path = dev_root.join(name).to_string_lossy().into_owned();
    let partition = sysfs_path.join("partition").exists();
    let has_device = sysfs_path.join("device").exists();
    let slaves_dir = sysfs_path.join("slaves");
    let (slaves, dependencies_observed) = match fs::read_dir(&slaves_dir) {
        Ok(entries) => {
            let mut values = Vec::new();
            for slave in entries {
                let slave = slave.map_err(|_| "sysfs_slave_entry_unreadable")?;
                let target =
                    fs::canonicalize(slave.path()).map_err(|_| "sysfs_slave_unreadable")?;
                let slave_name = target
                    .file_name()
                    .and_then(|v| v.to_str())
                    .ok_or("sysfs_slave_name_invalid")?;
                values.push(dev_root.join(slave_name).to_string_lossy().into_owned());
            }
            values.sort();
            values.dedup();
            (values, true)
        }
        Err(error) if error.kind() == io::ErrorKind::NotFound => (Vec::new(), false),
        Err(_) => (Vec::new(), false),
    };

    Ok(ObservedNode {
        path,
        sysfs_path,
        dev_number,
        partition,
        has_device,
        slaves,
        dependencies_observed,
    })
}

/// Scan injected sysfs/dev roots. Injection makes tests independent of host disks.
pub fn collect_from(sys_dev_block: &Path, dev_root: &Path, by_id_dir: &Path) -> SysfsSnapshot {
    let mut reasons = BTreeSet::new();
    let entries = match fs::read_dir(sys_dev_block) {
        Ok(entries) => entries,
        Err(_) => {
            return SysfsSnapshot {
                nodes: Vec::new(),
                stable_aliases: BTreeMap::new(),
                status: "unknown",
                reasons: vec!["sysfs_block_directory_unreadable"],
            }
        }
    };

    let mut observed = Vec::new();
    for entry in entries {
        match entry {
            Ok(entry) => match collect_node(&entry, dev_root) {
                Ok(node) => observed.push(node),
                Err(reason) => {
                    reasons.insert(reason);
                }
            },
            Err(_) => {
                reasons.insert("sysfs_entry_unreadable");
            }
        }
    }

    let mut by_number = BTreeMap::new();
    for node in &observed {
        if by_number
            .insert(node.dev_number.clone(), node.path.clone())
            .is_some()
        {
            reasons.insert("duplicate_sysfs_device_number");
        }
    }

    let mut nodes = Vec::new();
    for node in &observed {
        let mut dependencies = node.slaves.clone();
        if node.partition && dependencies.is_empty() {
            if let Some(parent) = node.sysfs_path.parent() {
                if let Ok(number) = read_trimmed(&parent.join("dev")) {
                    if let Some(parent_path) = by_number.get(&number) {
                        dependencies.push(parent_path.clone());
                    } else {
                        reasons.insert("partition_parent_missing");
                    }
                } else {
                    reasons.insert("partition_parent_unresolved");
                }
            } else {
                reasons.insert("partition_parent_unresolved");
            }
        }
        dependencies.sort();
        dependencies.dedup();
        // A sysfs "device" directory does not prove that the backing medium
        // is physical; virtual disks (including ESXi VMDKs) expose one too.
        // Keep this leaf unresolved until transport/device identity evidence is
        // collected by a dedicated, independently tested probe.
        let physical_disk = false;
        if node.has_device && !node.partition && node.slaves.is_empty() {
            reasons.insert("physical_device_identity_unproven");
        }
        nodes.push(BlockNode {
            path: node.path.clone(),
            physical_disk,
            dependencies,
            dependencies_observed: node.dependencies_observed,
        });
        if !node.dependencies_observed {
            reasons.insert("sysfs_slaves_unreadable");
        }
    }
    nodes.sort_by(|a, b| a.path.cmp(&b.path));

    let mut stable_aliases = BTreeMap::<String, Vec<String>>::new();
    match fs::read_dir(by_id_dir) {
        Ok(entries) => {
            for entry in entries {
                let Ok(entry) = entry else {
                    reasons.insert("stable_alias_entry_unreadable");
                    continue;
                };
                if !entry
                    .file_type()
                    .map(|kind| kind.is_symlink())
                    .unwrap_or(false)
                {
                    continue;
                }
                match fs::canonicalize(entry.path()) {
                    Ok(target) if target.starts_with(dev_root) => {
                        let target = target.to_string_lossy().into_owned();
                        let Some(node) = observed.iter().find(|node| node.path == target) else {
                            reasons.insert("stable_alias_target_unknown");
                            continue;
                        };
                        let Ok(metadata) = fs::symlink_metadata(&target) else {
                            reasons.insert("stable_alias_target_unreadable");
                            continue;
                        };
                        if !metadata.file_type().is_block_device() {
                            reasons.insert("stable_alias_target_not_block_device");
                            continue;
                        }
                        if linux_device_number(metadata.rdev()) != node.dev_number {
                            reasons.insert("stable_alias_device_number_mismatch");
                            continue;
                        }
                        stable_aliases
                            .entry(target)
                            .or_default()
                            .push(entry.path().to_string_lossy().into_owned());
                    }
                    Ok(_) => {
                        reasons.insert("stable_alias_target_outside_dev");
                    }
                    Err(_) => {
                        reasons.insert("stable_alias_target_unresolved");
                    }
                }
            }
        }
        Err(error) if error.kind() == io::ErrorKind::NotFound => {
            reasons.insert("stable_alias_directory_missing");
        }
        Err(_) => {
            reasons.insert("stable_alias_directory_unreadable");
        }
    }
    for aliases in stable_aliases.values_mut() {
        aliases.sort();
    }

    let status = if reasons.is_empty() {
        "observed"
    } else {
        "unknown"
    };
    SysfsSnapshot {
        nodes,
        stable_aliases,
        status,
        reasons: reasons.into_iter().collect(),
    }
}

/// Collect the live Linux sysfs block graph. This operation is read-only.
pub fn collect() -> SysfsSnapshot {
    collect_from(
        Path::new("/sys/dev/block"),
        Path::new("/dev"),
        Path::new("/dev/disk/by-id"),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;
    use std::time::{SystemTime, UNIX_EPOCH};

    struct Fixture(PathBuf);
    impl Fixture {
        fn new() -> Self {
            let id = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap()
                .as_nanos();
            let root = std::env::temp_dir().join(format!("xcache-sysfs-{id}"));
            fs::create_dir_all(&root).unwrap();
            Self(root)
        }
        fn path(&self, value: &str) -> PathBuf {
            self.0.join(value)
        }
        fn node(&self, name: &str, number: &str, physical: bool) -> PathBuf {
            let node = self.path(&format!("devices/{name}"));
            fs::create_dir_all(&node).unwrap();
            fs::write(node.join("dev"), number).unwrap();
            if physical {
                fs::create_dir_all(node.join("device")).unwrap();
            }
            fs::create_dir_all(node.join("slaves")).unwrap();
            node
        }
    }
    impl Drop for Fixture {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn rejects_regular_file_stable_alias() {
        let f = Fixture::new();
        let disk = f.node("sdb", "8:16", true);
        let sys = f.path("sys/dev/block");
        let dev = f.path("dev");
        let aliases = f.path("dev/disk/by-id");
        fs::create_dir_all(&sys).unwrap();
        fs::create_dir_all(&dev).unwrap();
        fs::create_dir_all(&aliases).unwrap();
        fs::write(dev.join("sdb"), "").unwrap();
        symlink(&disk, sys.join("8:16")).unwrap();
        symlink(dev.join("sdb"), aliases.join("wwn-test")).unwrap();
        let snapshot = collect_from(&sys, &dev, &aliases);
        assert_eq!(snapshot.status, "unknown");
        assert_eq!(snapshot.nodes.len(), 1);
        assert!(!snapshot.nodes[0].physical_disk);
        assert!(snapshot
            .reasons
            .contains(&"physical_device_identity_unproven"));
        assert!(snapshot.stable_aliases.is_empty());
        assert!(snapshot
            .reasons
            .contains(&"stable_alias_target_not_block_device"));
    }

    #[test]
    fn linux_device_number_decodes_extended_fields() {
        assert_eq!(linux_device_number(0x810), "8:16");
        assert_eq!(
            linux_device_number(0x1000000000000 | 0x100000 | 0x810),
            "65544:272"
        );
    }

    #[test]
    fn partition_is_linked_to_parent_and_not_a_whole_disk() {
        let f = Fixture::new();
        let disk = f.node("sdb", "8:16", true);
        let partition = f.node("sdb/sdb1", "8:17", false);
        fs::write(partition.join("partition"), "1").unwrap();
        let sys = f.path("sys/dev/block");
        let dev = f.path("dev");
        let aliases = f.path("dev/disk/by-id");
        fs::create_dir_all(&sys).unwrap();
        fs::create_dir_all(&dev).unwrap();
        fs::create_dir_all(&aliases).unwrap();
        symlink(&disk, sys.join("8:16")).unwrap();
        symlink(&partition, sys.join("8:17")).unwrap();
        let snapshot = collect_from(&sys, &dev, &aliases);
        let part = snapshot
            .nodes
            .iter()
            .find(|node| node.path.ends_with("sdb1"))
            .unwrap();
        assert!(!part.physical_disk);
        assert_eq!(part.dependencies, vec![dev.join("sdb").to_string_lossy()]);
    }

    #[test]
    fn missing_slaves_directory_keeps_dependency_graph_unknown() {
        let f = Fixture::new();
        let disk = f.node("sdb", "8:16", true);
        fs::remove_dir_all(disk.join("slaves")).unwrap();
        let sys = f.path("sys/dev/block");
        let dev = f.path("dev");
        let aliases = f.path("dev/disk/by-id");
        fs::create_dir_all(&sys).unwrap();
        fs::create_dir_all(&dev).unwrap();
        fs::create_dir_all(&aliases).unwrap();
        symlink(&disk, sys.join("8:16")).unwrap();

        let snapshot = collect_from(&sys, &dev, &aliases);
        assert_eq!(snapshot.status, "unknown");
        assert_eq!(snapshot.nodes.len(), 1);
        assert!(!snapshot.nodes[0].dependencies_observed);
        assert!(snapshot.reasons.contains(&"sysfs_slaves_unreadable"));
    }

    #[test]
    fn mismatched_device_number_is_excluded_from_inventory() {
        let f = Fixture::new();
        let disk = f.node("sdb", "8:16", true);
        let sys = f.path("sys/dev/block");
        let dev = f.path("dev");
        let aliases = f.path("dev/disk/by-id");
        fs::create_dir_all(&sys).unwrap();
        fs::create_dir_all(&dev).unwrap();
        fs::create_dir_all(&aliases).unwrap();
        symlink(&disk, sys.join("8:32")).unwrap();

        let snapshot = collect_from(&sys, &dev, &aliases);
        assert_eq!(snapshot.status, "unknown");
        assert!(snapshot.nodes.is_empty());
        assert!(snapshot.reasons.contains(&"sysfs_dev_number_mismatch"));
    }

    #[test]
    fn missing_sysfs_directory_is_unknown_not_empty_inventory() {
        let f = Fixture::new();
        let snapshot = collect_from(&f.path("missing"), &f.path("dev"), &f.path("by-id"));
        assert_eq!(snapshot.status, "unknown");
        assert!(snapshot
            .reasons
            .contains(&"sysfs_block_directory_unreadable"));
    }
}
