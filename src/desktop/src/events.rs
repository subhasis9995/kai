//! Listens to the server's /api/events stream and shows native notifications (morning brief etc.).

use crate::api::Api;
use futures_util::StreamExt;
use std::time::Duration;
use tauri::AppHandle;
use tauri_plugin_notification::NotificationExt;

/// One parsed SSE frame.
#[derive(Debug, PartialEq)]
pub struct Frame {
    pub event: String,
    pub data: String,
}

/// Incremental SSE parser: feed text chunks, get complete frames back.
#[derive(Default)]
pub struct Parser {
    buf: String,
}

impl Parser {
    pub fn feed(&mut self, chunk: &str) -> Vec<Frame> {
        self.buf.push_str(&chunk.replace("\r\n", "\n"));
        let mut out = vec![];
        while let Some(i) = self.buf.find("\n\n") {
            let block: String = self.buf.drain(..i + 2).collect();
            let (mut event, mut data) = (String::from("message"), String::new());
            for line in block.lines() {
                if let Some(v) = line.strip_prefix("event:") {
                    event = v.trim().to_string();
                } else if let Some(v) = line.strip_prefix("data:") {
                    if !data.is_empty() {
                        data.push('\n');
                    }
                    data.push_str(v.trim_start());
                }
            }
            if !data.is_empty() {
                out.push(Frame { event, data });
            }
        }
        out
    }
}

/// Runs forever: connect, show notifications, reconnect with a short back-off.
pub async fn run(app: AppHandle, api: Api) {
    let mut wait = 1u64;
    loop {
        let req = api.client().get(format!("{}/api/events", api.base)).header("X-Kai-Token", &api.token).timeout(Duration::from_secs(60 * 60 * 24));
        match req.send().await {
            Ok(resp) if resp.status().is_success() => {
                wait = 1;
                let mut parser = Parser::default();
                let mut stream = resp.bytes_stream();
                while let Some(Ok(bytes)) = stream.next().await {
                    for f in parser.feed(&String::from_utf8_lossy(&bytes)) {
                        if f.event == "notification" {
                            notify(&app, &api, &f.data).await;
                        }
                    }
                }
            }
            _ => {}
        }
        tokio::time::sleep(Duration::from_secs(wait)).await;
        wait = (wait * 2).min(30);
    }
}

async fn notify(app: &AppHandle, api: &Api, data: &str) {
    if api.muted().await {
        return;
    }
    let v: serde_json::Value = serde_json::from_str(data).unwrap_or_default();
    let title = v["title"].as_str().unwrap_or("Kai");
    let body = v["body"].as_str().unwrap_or("");
    let _ = app.notification().builder().title(title).body(body).show();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_frames_split_across_chunks() {
        let mut p = Parser::default();
        assert!(p.feed("id: 1\nevent: notif").is_empty());
        let f = p.feed("ication\ndata: {\"title\":\"Hi\"}\n\n: keep-alive\n\n");
        assert_eq!(f, vec![Frame { event: "notification".into(), data: "{\"title\":\"Hi\"}".into() }]);
    }

    #[test]
    fn ignores_comments_and_handles_crlf_and_multiline_data() {
        let mut p = Parser::default();
        let f = p.feed("event: jobs\r\ndata: a\r\ndata: b\r\n\r\n");
        assert_eq!(f, vec![Frame { event: "jobs".into(), data: "a\nb".into() }]);
    }
}
