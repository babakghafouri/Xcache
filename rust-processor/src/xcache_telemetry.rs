//! XCache observational HTTP telemetry. Separate from legacy log ingestion.
//! A request's observed cache status is NOT a per-slice byte attribution.
use serde::Deserialize;
use std::net::IpAddr;

#[derive(Debug, Deserialize, PartialEq, Eq)]
pub struct HttpEvent {
    pub schema_version: u32,
    pub timestamp: String,
    pub request_id: String,
    pub src_address: IpAddr,
    pub src_port: String,
    pub dst_address: IpAddr,
    pub dst_port: String,
    pub upstream_address: String,
    pub host: String,
    pub uri: String,
    pub method: String,
    pub status: u16,
    pub cache_status: String,
    pub body_bytes_sent: u64,
    pub upstream_response_length: String,
    pub request_time: String,
    pub range: String,
}

#[derive(Debug, PartialEq, Eq)]
pub enum ObservedCacheStatus {
    Hit,
    Miss,
    Bypass,
    Expired,
    Stale,
    Updating,
    Revalidated,
    Unknown,
}

impl HttpEvent {
    pub fn parse(line: &str) -> anyhow::Result<Self> {
        anyhow::ensure!(line.len() <= 64 * 1024, "HTTP event exceeds 64 KiB");
        let event: Self = serde_json::from_str(line)?;
        anyhow::ensure!(event.schema_version == 1, "unsupported event schema");
        anyhow::ensure!(
            !event.request_id.is_empty() && event.request_id != "-",
            "missing request ID"
        );
        anyhow::ensure!((100..=599).contains(&event.status), "invalid HTTP status");
        event.src_port.parse::<u16>()?;
        event.dst_port.parse::<u16>()?;
        chrono::DateTime::parse_from_rfc3339(&event.timestamp)?;
        Ok(event)
    }

    pub fn observed_cache_status(&self) -> ObservedCacheStatus {
        use ObservedCacheStatus::*;
        match self.cache_status.as_str() {
            "HIT" => Hit,
            "MISS" => Miss,
            "BYPASS" => Bypass,
            "EXPIRED" => Expired,
            "STALE" => Stale,
            "UPDATING" => Updating,
            "REVALIDATED" => Revalidated,
            _ => Unknown,
        }
    }

    /// Nginx can report multiple attempts. Do not equate missing upstream with a CDN IP.
    pub fn upstream_observed(&self) -> Option<&str> {
        let value = self.upstream_address.trim();
        if value.is_empty() || value == "-" {
            None
        } else {
            Some(value)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn fixture() -> serde_json::Value {
        serde_json::json!({
            "schema_version":1,"timestamp":"2026-01-01T00:00:00+00:00",
            "request_id":"test-id","src_address":"192.0.2.10","src_port":"50000",
            "dst_address":"192.0.2.20","dst_port":"80","upstream_address":"-",
            "host":"cdn.example.test","uri":"/file.bin","method":"GET","status":206,
            "cache_status":"HIT","body_bytes_sent":1048576,
            "upstream_response_length":"-","request_time":"0.042","range":"bytes=0-1048575"
        })
    }
    #[test]
    fn hit_has_no_invented_cdn() {
        let event = HttpEvent::parse(&fixture().to_string()).unwrap();
        assert_eq!(event.observed_cache_status(), ObservedCacheStatus::Hit);
        assert_eq!(event.upstream_observed(), None);
        assert_eq!(event.body_bytes_sent, 1048576);
    }
    #[test]
    fn ipv6_and_retry_list() {
        let mut v = fixture();
        v["src_address"] = serde_json::json!("2001:db8::1");
        v["upstream_address"] = serde_json::json!("[2001:db8::2]:80, 203.0.113.1:80");
        v["cache_status"] = serde_json::json!("MISS");
        let event = HttpEvent::parse(&v.to_string()).unwrap();
        assert!(event.src_address.is_ipv6());
        assert_eq!(event.observed_cache_status(), ObservedCacheStatus::Miss);
        assert!(event.upstream_observed().unwrap().contains(','));
    }
    #[test]
    fn unknown_and_bad_records() {
        let mut v = fixture();
        v["cache_status"] = serde_json::json!("-");
        assert_eq!(
            HttpEvent::parse(&v.to_string())
                .unwrap()
                .observed_cache_status(),
            ObservedCacheStatus::Unknown
        );
        v["schema_version"] = serde_json::json!(2);
        assert!(HttpEvent::parse(&v.to_string()).is_err());
        assert!(HttpEvent::parse("not json").is_err());
        assert!(HttpEvent::parse(&"x".repeat(65537)).is_err());
    }
}

// Request-level counters only. A sliced request may have mixed origins.
// Never label these counters as bytes saved or a byte hit ratio.
#[derive(Debug, Default, PartialEq, Eq, serde::Serialize)]
pub struct RequestSummary {
    pub requests: u64,
    pub downstream_body_bytes: u64,
    pub observed_hit_requests: u64,
    pub observed_miss_requests: u64,
    pub bypass_requests: u64,
    pub expired_requests: u64,
    pub stale_requests: u64,
    pub updating_requests: u64,
    pub revalidated_requests: u64,
    pub unknown_requests: u64,
    pub error_responses: u64,
}

impl RequestSummary {
    /// Add one completed main HTTP request exactly once (deduplication is the caller's duty).
    /// Reject overflow before mutating counters.
    pub fn record(&mut self, event: &HttpEvent) -> anyhow::Result<()> {
        let requests = self
            .requests
            .checked_add(1)
            .ok_or_else(|| anyhow::anyhow!("request counter overflow"))?;
        let bytes = self
            .downstream_body_bytes
            .checked_add(event.body_bytes_sent)
            .ok_or_else(|| anyhow::anyhow!("byte counter overflow"))?;
        let errors = self
            .error_responses
            .checked_add(u64::from(event.status >= 400))
            .ok_or_else(|| anyhow::anyhow!("error counter overflow"))?;
        let counter = match event.observed_cache_status() {
            ObservedCacheStatus::Hit => &mut self.observed_hit_requests,
            ObservedCacheStatus::Miss => &mut self.observed_miss_requests,
            ObservedCacheStatus::Bypass => &mut self.bypass_requests,
            ObservedCacheStatus::Expired => &mut self.expired_requests,
            ObservedCacheStatus::Stale => &mut self.stale_requests,
            ObservedCacheStatus::Updating => &mut self.updating_requests,
            ObservedCacheStatus::Revalidated => &mut self.revalidated_requests,
            ObservedCacheStatus::Unknown => &mut self.unknown_requests,
        };
        *counter = counter
            .checked_add(1)
            .ok_or_else(|| anyhow::anyhow!("status counter overflow"))?;
        self.requests = requests;
        self.downstream_body_bytes = bytes;
        self.error_responses = errors;
        Ok(())
    }

    /// Fraction of observed HIT among all completed main requests, including unknowns.
    /// This is deliberately not the byte hit ratio.
    pub fn observed_hit_request_ratio(&self) -> Option<f64> {
        (self.requests > 0).then_some(self.observed_hit_requests as f64 / self.requests as f64)
    }
}

#[cfg(test)]
mod summary_tests {
    use super::*;
    fn event(status: &str, bytes: u64, code: u16) -> HttpEvent {
        HttpEvent {
            schema_version: 1,
            timestamp: "2026-01-01T00:00:00Z".into(),
            request_id: "fixture".into(),
            src_address: "192.0.2.1".parse().unwrap(),
            src_port: "50000".into(),
            dst_address: "192.0.2.2".parse().unwrap(),
            dst_port: "80".into(),
            upstream_address: "-".into(),
            host: "cdn.example.test".into(),
            uri: "/file".into(),
            method: "GET".into(),
            status: code,
            cache_status: status.into(),
            body_bytes_sent: bytes,
            upstream_response_length: "-".into(),
            request_time: "0.1".into(),
            range: "-".into(),
        }
    }
    #[test]
    fn counts_all_statuses_without_guessing_byte_attribution() {
        let mut summary = RequestSummary::default();
        assert_eq!(summary.observed_hit_request_ratio(), None);
        for status in [
            "HIT",
            "MISS",
            "BYPASS",
            "EXPIRED",
            "STALE",
            "UPDATING",
            "REVALIDATED",
            "-",
        ] {
            summary.record(&event(status, 100, 206)).unwrap();
        }
        summary.record(&event("-", 0, 502)).unwrap();
        assert_eq!(summary.requests, 9);
        assert_eq!(summary.downstream_body_bytes, 800);
        assert_eq!(summary.observed_hit_requests, 1);
        assert_eq!(summary.observed_miss_requests, 1);
        assert_eq!(summary.unknown_requests, 2);
        assert_eq!(summary.error_responses, 1);
        assert_eq!(summary.observed_hit_request_ratio(), Some(1.0 / 9.0));
    }
    #[test]
    fn overflow_does_not_partially_update_summary() {
        let mut summary = RequestSummary {
            downstream_body_bytes: u64::MAX,
            ..Default::default()
        };
        assert!(summary.record(&event("HIT", 1, 200)).is_err());
        assert_eq!(summary.requests, 0);
        assert_eq!(summary.observed_hit_requests, 0);
    }
}

/// Bounded newline framing for an append-only telemetry stream.
/// Partial records survive read boundaries; oversized records are discarded
/// through the next newline. Rotation/checkpoint ownership stays with the caller.
#[derive(Default)]
pub struct LineFramer {
    pending: Vec<u8>,
    discarding: bool,
    offset: u64,
}

impl LineFramer {
    pub fn feed(&mut self, bytes: &[u8], mut emit: impl FnMut(anyhow::Result<HttpEvent>)) {
        self.feed_with_offsets(bytes, |_, result| emit(result))
            .expect("telemetry stream offset overflow");
    }

    /// Start at a durable newline boundary for the same file generation.
    pub fn at_offset(offset: u64) -> Self {
        Self {
            offset,
            ..Self::default()
        }
    }

    /// Emit exclusive byte offsets only at complete record boundaries, including
    /// rejected records. The caller must commit offsets with event persistence.
    pub fn feed_with_offsets(
        &mut self,
        bytes: &[u8],
        mut emit: impl FnMut(u64, anyhow::Result<HttpEvent>),
    ) -> anyhow::Result<()> {
        const MAX: usize = 64 * 1024;
        self.offset
            .checked_add(u64::try_from(bytes.len())?)
            .ok_or_else(|| anyhow::anyhow!("telemetry stream offset overflow"))?;
        for &byte in bytes {
            self.offset += 1;
            if byte == b'\n' {
                if self.discarding {
                    emit(
                        self.offset,
                        Err(anyhow::anyhow!("HTTP event exceeds 64 KiB")),
                    );
                } else {
                    emit(
                        self.offset,
                        std::str::from_utf8(&self.pending)
                            .map_err(anyhow::Error::from)
                            .and_then(HttpEvent::parse),
                    );
                }
                self.pending.clear();
                self.discarding = false;
            } else if !self.discarding {
                if self.pending.len() == MAX {
                    self.pending.clear();
                    self.discarding = true;
                } else {
                    self.pending.push(byte);
                }
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod framing_tests {
    use super::*;
    #[test]
    fn partial_and_oversized_records_recover_at_newline() {
        let mut framer = LineFramer::default();
        let mut errors = 0;
        framer.feed(b"bad", |_| panic!("partial record emitted"));
        framer.feed(b"\n", |r| {
            assert!(r.is_err());
            errors += 1;
        });
        framer.feed(&vec![b'x'; 65537], |_| panic!("partial record emitted"));
        assert!(framer.pending.is_empty());
        framer.feed(b"\ninvalid\n", |r| {
            assert!(r.is_err());
            errors += 1;
        });
        assert_eq!(errors, 3);
        assert!(!framer.discarding);
    }
    #[test]
    fn valid_record_split_across_reads() {
        let line = serde_json::json!({
            "schema_version":1,"timestamp":"2026-01-01T00:00:00Z",
            "request_id":"fixture","src_address":"192.0.2.1","src_port":"50000",
            "dst_address":"192.0.2.2","dst_port":"80","upstream_address":"-",
            "host":"cdn.example.test","uri":"/file","method":"GET","status":200,
            "cache_status":"HIT","body_bytes_sent":42,"upstream_response_length":"-",
            "request_time":"0.1","range":"-"
        })
        .to_string()
            + "\n";
        let mut framer = LineFramer::default();
        let mut count = 0;
        for chunk in line.as_bytes().chunks(7) {
            framer.feed(chunk, |r| {
                assert_eq!(r.unwrap().body_bytes_sent, 42);
                count += 1;
            });
        }
        assert_eq!(count, 1);
    }
}

#[cfg(test)]
mod checkpoint_boundary_tests {
    use super::*;

    #[test]
    fn offsets_include_rejected_records_but_not_partial_tail() {
        let mut framer = LineFramer::at_offset(100);
        let mut boundaries = Vec::new();
        framer
            .feed_with_offsets(b"bad", |_, _| panic!("partial"))
            .unwrap();
        framer
            .feed_with_offsets(b"\nno\npartial", |offset, result| {
                assert!(result.is_err());
                boundaries.push(offset);
            })
            .unwrap();
        assert_eq!(boundaries, vec![104, 107]);
        let mut restarted = LineFramer::at_offset(107);
        restarted
            .feed_with_offsets(b"partial\n", |offset, result| {
                assert!(result.is_err());
                assert_eq!(offset, 115);
            })
            .unwrap();
    }

    #[test]
    fn offset_overflow_rejected_before_consuming_input() {
        let mut framer = LineFramer::at_offset(u64::MAX - 1);
        assert!(framer
            .feed_with_offsets(b"xx", |_, _| panic!("unexpected"))
            .is_err());
        assert_eq!(framer.offset, u64::MAX - 1);
        assert!(framer.pending.is_empty());
    }
}

/// Linux file identity, taken from the opened descriptor rather than a path lookup.
/// Persist the identity with the checkpoint; inode reuse and copytruncate followed
/// by regrowth can still require additional fingerprinting or a loss warning.
#[cfg(unix)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FileGeneration {
    pub device: u64,
    pub inode: u64,
}

#[cfg(unix)]
impl FileGeneration {
    pub fn from_metadata(metadata: &std::fs::Metadata) -> Self {
        use std::os::unix::fs::MetadataExt;
        Self {
            device: metadata.dev(),
            inode: metadata.ino(),
        }
    }

    pub fn checkpoint_state(self, offset: u64, current: &std::fs::Metadata) -> CheckpointState {
        if self != Self::from_metadata(current) {
            CheckpointState::DifferentFile
        } else if current.len() < offset {
            CheckpointState::Truncated
        } else {
            CheckpointState::Resume
        }
    }
}

#[cfg(unix)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CheckpointState {
    Resume,
    DifferentFile,
    Truncated,
}

#[cfg(all(test, unix))]
mod file_generation_tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn rename_rotation_preserves_old_descriptor_but_changes_path_identity() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("access.log");
        let mut old = std::fs::File::create(&path).unwrap();
        old.write_all(b"first\n").unwrap();
        let generation = FileGeneration::from_metadata(&old.metadata().unwrap());
        std::fs::rename(&path, dir.path().join("access.log.1")).unwrap();
        let mut new = std::fs::File::create(&path).unwrap();
        new.write_all(b"second\n").unwrap();
        assert_eq!(
            generation.checkpoint_state(6, &old.metadata().unwrap()),
            CheckpointState::Resume
        );
        assert_eq!(
            generation.checkpoint_state(6, &new.metadata().unwrap()),
            CheckpointState::DifferentFile
        );
    }

    #[test]
    fn append_and_observed_copytruncate() {
        let mut file = tempfile::tempfile().unwrap();
        file.write_all(b"first\nsecond\n").unwrap();
        let generation = FileGeneration::from_metadata(&file.metadata().unwrap());
        assert_eq!(
            generation.checkpoint_state(6, &file.metadata().unwrap()),
            CheckpointState::Resume
        );
        file.set_len(0).unwrap();
        assert_eq!(
            generation.checkpoint_state(6, &file.metadata().unwrap()),
            CheckpointState::Truncated
        );
    }
}

/// Parse observed upstream response body lengths, including retries.
/// Missing or malformed attempts make the total unknown, not zero.
/// This is not wire traffic or per-slice cache attribution.
pub fn observed_upstream_body_bytes(value: &str) -> Option<u64> {
    value.split([',', ':']).try_fold(0u64, |sum, attempt| {
        sum.checked_add(attempt.trim().parse::<u64>().ok()?)
    })
}

#[cfg(test)]
mod upstream_length_tests {
    use super::*;

    #[test]
    fn sums_known_attempts_without_inventing_missing_bytes() {
        assert_eq!(observed_upstream_body_bytes("12, 30 : 8"), Some(50));
        assert_eq!(observed_upstream_body_bytes("0"), Some(0));
        for value in ["-", "", "12, -", "12,", "bad", "18446744073709551615, 1"] {
            assert_eq!(observed_upstream_body_bytes(value), None);
        }
    }
}

/// Bounded checkpoint witness. Detects changed bytes immediately before a
/// committed boundary even when copytruncate has already regrown the file.
/// Returns a SHA-256 digest rather than retaining raw log bytes.
/// Identical replacement bytes are indistinguishable; prefer rename rotation.
#[cfg(unix)]
pub fn checkpoint_witness(file: &std::fs::File, offset: u64) -> std::io::Result<[u8; 32]> {
    use sha2::{Digest, Sha256};
    use std::os::unix::fs::FileExt;
    let length = offset.min(256) as usize;
    let mut bytes = vec![0; length];
    file.read_exact_at(&mut bytes, offset - length as u64)?;
    Ok(Sha256::digest(&bytes).into())
}

#[cfg(all(test, unix))]
mod witness_tests {
    use super::*;
    use sha2::Digest;
    use std::io::{Seek, SeekFrom, Write};

    #[test]
    fn witness_is_fixed_size_and_uses_only_last_256_bytes() {
        let mut file = tempfile::tempfile().unwrap();
        file.write_all(&[1; 300]).unwrap();
        let digest = checkpoint_witness(&file, 300).unwrap();
        assert_eq!(digest.len(), 32);
        file.seek(SeekFrom::Start(0)).unwrap();
        file.write_all(&[2; 44]).unwrap();
        assert_eq!(checkpoint_witness(&file, 300).unwrap(), digest);
        file.write_all(&[2]).unwrap();
        assert_ne!(checkpoint_witness(&file, 300).unwrap(), digest);
        let empty: [u8; 32] = sha2::Sha256::digest(b"").into();
        assert_eq!(checkpoint_witness(&file, 0).unwrap(), empty);
    }

    #[test]
    fn append_preserves_witness_but_regrown_truncate_changes_it() {
        let mut file = tempfile::tempfile().unwrap();
        file.write_all(b"first\nsecond\n").unwrap();
        let witness = checkpoint_witness(&file, 6).unwrap();
        file.write_all(b"third\n").unwrap();
        assert_eq!(checkpoint_witness(&file, 6).unwrap(), witness);
        file.set_len(0).unwrap();
        file.seek(SeekFrom::Start(0)).unwrap();
        file.write_all(b"other\nreplacement\n").unwrap();
        assert_ne!(checkpoint_witness(&file, 6).unwrap(), witness);
        assert!(checkpoint_witness(&file, 100).is_err());
    }
}
