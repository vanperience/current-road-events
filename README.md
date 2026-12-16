# Current Road Events

A small deterministic service for current official road closures and restrictions, with bounded HTTPS intake, source provenance, direction and time semantics, an anonymous corridor API, and physical expiry. Python 3.11+ and the standard library are enough. No language model runs in production.

This is an independently deployable component intended to work with the OpenStreetMap ecosystem. It neither edits the OSM map nor includes a navigation app. European coverage is a goal, not an existing guarantee. The initial operator profile enables selected German feeds, Luxembourg and Finnish traffic announcements; city feeds and road classes remain partial.

## Run and check

```sh
python3 -B -m unittest discover -s tests
python3 -B -m traffic.feeds_probe de-be-berlin de-nw-works lu-cita fi-traffic-announcements nl-ndw-closures fr-dir-events es-dgt-incidents be-vl-verkeerscentrum cy-cynap-events it-bz-roadworks is-vegagerdin es-navarra-incidencias
```

The probe makes a fresh, bounded request and prints anonymous counts, provider timestamps and checksums. It retains no raw response, road record, route or location history. Tests contain invented events, identifiers and coordinate sequences.

For deployment use the systemd units under `ops/` and `docs/DEPLOYMENT.md`. On Linux keep the single current state in private tmpfs under `/run/vanperience-traffic`, excluded from backups. Run collector, independent expirer and loopback reader together. A separate private policy directory retains only empty per-source provider-stop markers across reboot. Existing HTTPS infrastructure exposes the documented API and overwrites the trusted peer header for the reader's anonymous request limit. Inspect existing timers first; do not install duplicate collectors or stacked request limits.

```sh
python3 -B -m examples.client --base-url http://127.0.0.1:8123 --bbox 13.3 52.4 13.5 52.6
```

The neutral example client keeps state only in memory, replaces every response completely, discards state after network errors and expires it without a network connection. It prints warning counts, not event data. `traffic.geojson.feature_collection` provides an in-memory GeoJSON view with source license, direction, warning status and expiry for integrations.

## Semantics

`GET /v1/navigation/traffic/closures?west=...&south=...&east=...&north=...` takes a corridor no larger than one degree per axis. Times are integer UTC epoch seconds, coordinates longitude then latitude. `hard` is eligibility for a separate, proven road/graph/direction/vehicle match; it never closes an arbitrary nearby road by itself. `possible_closure=true` is a warning of possible carriageway closure, including conditional operating periods. Daily sources are disabled in live operation. `complete=false` means empty, expired or missing data cannot establish that a road is open.

See `docs/API.md`, `schema/closures-v1.schema.json`, `docs/SOURCES.md` and `docs/INTEROPERABILITY.md`. The code license does not relicense agency data or OSM-derived data. No runtime events, raw feed samples, event backups, user coordinates or private app code belong in this repository. Only technical cursors and anonymous health counts persist across collection runs.

## Licence and publication status

The code is licensed under the Apache License, Version 2.0 (`LICENSE`, `NOTICE`); the repository owner is Vanperience. The code licence does not relicense agency data: each source keeps its own licence, given per source in `docs/SOURCES.md` and in every response. No public repository link is asserted here until the repository exists.
