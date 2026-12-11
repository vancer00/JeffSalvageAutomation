# shared/

Shared Python modules used by both `local-hub/` (Jeff's OptiPlex) and `inference-worker/` (LAN RTX 4080 PC):
- Exact Stage A (4-page TR-13A) and Stage B (7-page TR-13B) Pydantic schemas
- Receipt and Vehicle Title extraction models + Repair-to-Receipt cross-check models
- Offline ISO 3779 VIN check-digit validator, WMI decoder, and handwriting confusion repairer
- Business vs. Individual ownership classifier
- Unambiguous US handwritten date parser (`YYYY-MM-DD` internal) & configurable portal date formatter (default `DD-MM-YYYY`)
