# local-hub/ (Runs on Jeff's Dell OptiPlex)

Localhost-only (`127.0.0.1:47821`) FastAPI + WebSocket daemon that keeps the Desktop Companion App and Chrome/Edge Side Panel Extension synchronized in real time:
- Multi-PDF case ingestion (`TR-13A`, `Receipts`, `Title`, `TR-13B`)
- Full-color PyMuPDF rendering & OpenCV alignment/cropping (including red-channel boost)
- Temporary local session storage with manual purge and automatic retention expiry
- Local Officer Static Profile settings (Agency, Rank, Complaint #, Badge #)
