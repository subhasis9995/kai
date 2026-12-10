# ADR-005: Cutover to Tauri + React
Status: accepted. Old vanilla-JS/HTML-string UI, pywebview shell and launcher removed. Python stays as the sidecar backend
(see ADR-003/004). Desktop app = Tauri shell; `python -m kai serve|work|doctor` remains for headless use.
