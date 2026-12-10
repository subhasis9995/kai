//! Tiny HTTP client for the local Kai server (token header on every call).

use serde_json::Value;
use std::time::Duration;

#[derive(Clone)]
pub struct Api {
    pub base: String,
    pub token: String,
    client: reqwest::Client,
}

impl Api {
    pub fn new(port: u16, token: &str) -> Self {
        let client = reqwest::Client::builder()
            .connect_timeout(Duration::from_secs(3))
            .timeout(Duration::from_secs(15))
            .build()
            .expect("http client");
        Self { base: format!("http://127.0.0.1:{port}"), token: token.to_string(), client }
    }

    pub fn client(&self) -> &reqwest::Client {
        &self.client
    }

    pub async fn healthy(&self) -> bool {
        matches!(self.client.get(format!("{}/api/health", self.base)).timeout(Duration::from_secs(10)).send().await, Ok(r) if r.status().is_success())
    }

    pub async fn get(&self, path: &str) -> Result<Value, reqwest::Error> {
        self.client.get(format!("{}{}", self.base, path)).header("X-Kai-Token", &self.token).send().await?.error_for_status()?.json().await
    }

    pub async fn post(&self, path: &str, body: Value) -> Result<Value, reqwest::Error> {
        self.client
            .post(format!("{}{}", self.base, path))
            .header("X-Kai-Token", &self.token)
            .json(&body)
            .send()
            .await?
            .error_for_status()?
            .json()
            .await
    }

    pub async fn put(&self, path: &str, body: Value) -> Result<Value, reqwest::Error> {
        self.client
            .put(format!("{}{}", self.base, path))
            .header("X-Kai-Token", &self.token)
            .json(&body)
            .send()
            .await?
            .error_for_status()?
            .json()
            .await
    }

    /// Ask the server to stop loops, unload models and release memory before we kill the process.
    pub async fn shutdown(&self) {
        let _ = self
            .client
            .post(format!("{}/api/system/shutdown", self.base))
            .header("X-Kai-Token", &self.token)
            .timeout(Duration::from_secs(12))
            .send()
            .await;
    }

    pub async fn muted(&self) -> bool {
        self.get("/api/notify/mute").await.ok().and_then(|v| v["muted"].as_bool()).unwrap_or(false)
    }
}
