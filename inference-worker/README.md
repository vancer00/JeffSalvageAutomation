# inference-worker/ (Runs on 7950X + RTX 4080 PC)

Stateless, RAM-only FastAPI service wrapping local Ollama (`Qwen2.5-VL-7B`) on the home LAN:
- Classifies uploaded pages (`TR-13A`, `TR-13B`, `Receipt`, `Title`)
- Performs two-pass structured JSON extraction (full page + zoomed crops on flagged fields)
- Boosts red-ink extraction for the top-right TR-13B Control Number
- Requires shared-secret auth header, disables PII request logging, and writes zero files to disk
