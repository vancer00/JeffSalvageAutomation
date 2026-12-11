# local-hub/ (Runs on Jeff's Dell OptiPlex)

Localhost-only (`127.0.0.1:47821`) FastAPI + WebSocket daemon that keeps the Desktop Companion App and Chrome/Edge Side Panel Extension synchronized in real time:
- Multi-PDF case ingestion (`TR-13A`, `Receipts`, `Title`, `TR-13B`)
- Full-color PyMuPDF rendering & Pillow/NumPy cropping (including red-channel boost for `TR-13B` Control Number)
- Temporary local session storage with End-Shift wipe and automatic 24-hour purge
- Local Officer Static Profile settings (Agency, Rank, Complaint #, Badge #)
