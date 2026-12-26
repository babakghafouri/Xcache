//! Conservative, read-only admission policy for discovered block devices.
//! Missing evidence is always UNKNOWN, never safe. This module performs no I/O.

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DiskEvidence {
    pub stable_device_id: Option<String>,
    pub whole_disk: Option<bool>,
    pub system_disk_or_ancestor: Option<bool>,
    pub mounted: Option<bool>,
    pub swap: Option<bool>,
    pub raid_member: Option<bool>,
    pub partitioned: Option<bool>,
    pub signatures_present: Option<bool>,
    pub lvm_physical_volume: Option<bool>,
    pub read_only: Option<bool>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Eligibility {
    EligibleForPreview,
    NotEligible { reasons: Vec<&'static str> },
    Unknown { reasons: Vec<&'static str> },
}


/// Accept only a single alias name beneath /dev/disk/by-id.
/// This validates the identity's form, not the symlink target; discovery must
/// still resolve and revalidate the target against the live block topology.
fn is_stable_device_id(value: &str) -> bool {
    let Some(alias) = value.strip_prefix("/dev/disk/by-id/") else {
        return false;
    };
    !alias.is_empty()
        && alias != "."
        && alias != ".."
        && !alias.contains('/')
        && !alias.chars().any(char::is_whitespace)
        && !alias.chars().any(char::is_control)
}

impl DiskEvidence {
    /// Eligibility is not authorization to modify, format, or mount a device.
    pub fn eligibility(&self) -> Eligibility {
        let mut rejected = Vec::new();
        let mut unknown = Vec::new();

        if !self
            .stable_device_id
            .as_deref()
            .is_some_and(is_stable_device_id)
        {
            unknown.push("stable_device_identity_unavailable");
        }

        check_whole_disk(self.whole_disk, &mut rejected, &mut unknown);
        check(
            self.system_disk_or_ancestor,
            "system_disk_or_ancestor",
            "system_ancestry_unknown",
            &mut rejected,
            &mut unknown,
        );
        check(
            self.mounted,
            "mounted",
            "mount_state_unknown",
            &mut rejected,
            &mut unknown,
        );
        check(
            self.swap,
            "swap_device",
            "swap_state_unknown",
            &mut rejected,
            &mut unknown,
        );
        check(
            self.raid_member,
            "raid_member",
            "raid_state_unknown",
            &mut rejected,
            &mut unknown,
        );
        check(
            self.partitioned,
            "has_partitions",
            "partition_state_unknown",
            &mut rejected,
            &mut unknown,
        );
        check(
            self.signatures_present,
            "filesystem_or_raid_signature_present",
            "signature_scan_unknown",
            &mut rejected,
            &mut unknown,
        );
        check(
            self.lvm_physical_volume,
            "existing_lvm_physical_volume",
            "lvm_state_unknown",
            &mut rejected,
            &mut unknown,
        );
        check(
            self.read_only,
            "device_is_read_only",
            "read_only_state_unknown",
            &mut rejected,
            &mut unknown,
        );

        if !rejected.is_empty() {
            Eligibility::NotEligible { reasons: rejected }
        } else if !unknown.is_empty() {
            Eligibility::Unknown { reasons: unknown }
        } else {
            Eligibility::EligibleForPreview
        }
    }
}

fn check_whole_disk(
    value: Option<bool>,
    rejected: &mut Vec<&'static str>,
    unknown: &mut Vec<&'static str>,
) {
    match value {
        Some(true) => {}
        Some(false) => rejected.push("not_a_whole_disk"),
        None => unknown.push("disk_type_unknown"),
    }
}

fn check(
    value: Option<bool>,
    rejection: &'static str,
    missing: &'static str,
    rejected: &mut Vec<&'static str>,
    unknown: &mut Vec<&'static str>,
) {
    match value {
        Some(true) => rejected.push(rejection),
        Some(false) => {}
        None => unknown.push(missing),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn clean() -> DiskEvidence {
        DiskEvidence {
            stable_device_id: Some("/dev/disk/by-id/wwn-test".into()),
            whole_disk: Some(true),
            system_disk_or_ancestor: Some(false),
            mounted: Some(false),
            swap: Some(false),
            raid_member: Some(false),
            partitioned: Some(false),
            signatures_present: Some(false),
            lvm_physical_volume: Some(false),
            read_only: Some(false),
        }
    }

    #[test]
    fn clean_raw_disk_is_only_eligible_for_preview() {
        assert_eq!(clean().eligibility(), Eligibility::EligibleForPreview);
    }

    #[test]
    fn root_disk_and_ancestor_are_rejected() {
        let mut evidence = clean();
        evidence.system_disk_or_ancestor = Some(true);
        assert_eq!(
            evidence.eligibility(),
            Eligibility::NotEligible {
                reasons: vec!["system_disk_or_ancestor"]
            }
        );
    }

    #[test]
    fn every_hazard_blocks_preview() {
        let setters: [fn(&mut DiskEvidence); 8] = [
            |e| e.mounted = Some(true),
            |e| e.swap = Some(true),
            |e| e.raid_member = Some(true),
            |e| e.partitioned = Some(true),
            |e| e.signatures_present = Some(true),
            |e| e.lvm_physical_volume = Some(true),
            |e| e.read_only = Some(true),
            |e| e.whole_disk = Some(false),
        ];

        for set_hazard in setters {
            let mut evidence = clean();
            set_hazard(&mut evidence);
            assert!(matches!(
                evidence.eligibility(),
                Eligibility::NotEligible { .. }
            ));
        }
    }

    #[test]
    fn missing_stable_identity_is_unknown() {
        let mut evidence = clean();
        evidence.stable_device_id = None;
        assert!(matches!(
            evidence.eligibility(),
            Eligibility::Unknown { .. }
        ));
    }

    #[test]
    fn missing_probe_is_unknown_not_eligible() {
        let mut evidence = clean();
        evidence.signatures_present = None;
        assert_eq!(
            evidence.eligibility(),
            Eligibility::Unknown {
                reasons: vec!["signature_scan_unknown"]
            }
        );
    }

    #[test]
    fn known_hazard_precedes_unknown_evidence() {
        let mut evidence = clean();
        evidence.mounted = Some(true);
        evidence.raid_member = None;
        assert!(matches!(
            evidence.eligibility(),
            Eligibility::NotEligible { .. }
        ));
    }

    #[test]
    fn empty_stable_identity_is_unknown() {
        let mut evidence = clean();
        evidence.stable_device_id = Some(String::new());
        assert!(matches!(
            evidence.eligibility(),
            Eligibility::Unknown { .. }
        ));
    }

    #[test]
    fn unstable_or_malformed_device_paths_are_unknown() {
        for value in [
            "/dev/sdb",
            "/dev/disk/by-id/",
            "/dev/disk/by-id/../sdb",
            "/dev/disk/by-id/nested/alias",
            "/dev/disk/by-id/alias with spaces",
        ] {
            let mut evidence = clean();
            evidence.stable_device_id = Some(value.into());
            assert!(
                matches!(evidence.eligibility(), Eligibility::Unknown { .. }),
                "{value}"
            );
        }
    }

    #[test]
    fn by_id_alias_name_is_required_for_preview_eligibility() {
        let mut evidence = clean();
        evidence.stable_device_id =
            Some("/dev/disk/by-id/wwn-0x5000c500abcd1234".into());
        assert_eq!(evidence.eligibility(), Eligibility::EligibleForPreview);
    }

    #[test]
    fn unknown_whole_disk_type_is_not_eligible() {
        let mut evidence = clean();
        evidence.whole_disk = None;
        assert_eq!(
            evidence.eligibility(),
            Eligibility::Unknown {
                reasons: vec!["disk_type_unknown"]
            }
        );
    }
}
