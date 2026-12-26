pub mod storage_graph;
pub mod storage_lvm;
pub mod storage_policy;

use axum::{
    extract::State,
    http::{header, HeaderMap, StatusCode},
    response::Html,
    routing::get,
    Json, Router,
};
use serde::Serialize;
use serde_json::Value;