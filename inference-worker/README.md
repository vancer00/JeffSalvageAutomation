# inference-worker/ (Runs on 7950X + RTX 4080 PC)

Stateless, RAM-only FastAPI service wrapping local Ollama (`qwen3-vl:4b-instruct`) on the home LAN:
- Classifies uploaded pages (`TR-13A`, `TR-13B`, `Receipt`, `Title`)
- Performs two-pass structured JSON extraction (full page + zoomed crops on flagged fields)
- Boosts red-ink extraction for the top-right TR-13B Control Number
- Requires shared-secret auth header, never writes uploaded images or PII to disk, logs only PII-free operational page metadata to `%LOCALAPPDATA%\JeffAutomationServer\logs`, and exposes a loopback-only read-only dashboard at `http://127.0.0.1:47822/monitor`
