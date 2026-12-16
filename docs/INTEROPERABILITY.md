# Interoperability with existing OSM projects

Reviewed on 2026-12-15. Reuse an existing routing engine and standard representations rather than making an independent map editor, community closure database or routing engine.

## Temporary Road Closures

The canonical project [sosm/temporary-road-closures](https://github.com/sosm/temporary-road-closures) already supplies a community closure application and API. Its [third-party import guide](https://github.com/sosm/temporary-road-closures/blob/master/docs/IMPORT_DATA_FORMAT.md), inspected blob `dff5539fe9749e636236cda32365c2b86cc0577f`, documents GeoJSON and several other formats. It also distinguishes stable-ID/deactivation handling for OST from generic imports. We link to the project and copy none of its AGPL-3.0 code.

This component contributes deterministic official-source intake, provenance, conservative time/direction handling and immediate current-state expiry. Its GeoJSON view can be consumed locally without a database upload. The generic third-party import contract does not by itself prove preservation of warning-only status, unknown direction, exact withdrawals or physical deletion. Consequently there is **no automatic upload** to that service. A future adapter must first demonstrate stable IDs, update/removal semantics, data permission and expiry without retaining a history. Do not let a target's bidirectional default replace an unknown source direction.

## Valhalla

In [the maintainers' discussion of native dynamic closures](https://github.com/valhalla/valhalla/discussions/5944), live traffic is distinguished from incident display and planned time-dependent restrictions. The recommended integration candidate is existing traffic/incident infrastructure with version-matched directed graph edges, rather than a new routing engine. This is a source-based design recommendation; no Valhalla binary overlay or matching implementation is claimed by this repository.

The navigation client remains responsible for exact road identity, ramp versus main carriageway, graph direction, vehicle applicability, current time and a safe alternative. `hard` in the API is only eligibility for that check. Warning-only and uncertain events stay warnings. A coordinate line cannot prove its orientation or edge identity.

## Optional OSM edge association contract

Keep associations in the same volatile overlay, never in the OSM database. An association must bind source ID and source event ID to graph build identity/date, directed edge ID, optional OSM way ID/version, the mapping check time, source/event expiry and travel direction. On graph rebuild, unknown direction, source withdrawal, changed geometry or expiry discard the association. OSM-derived redistribution has its own license requirements. The current service supplies GeoJSON geometry and source/time/direction fields for such an integration; it does not assert that a nearest-road or OpenLR match has been verified.

No map changes, messages to maintainers or live third-party imports were made as part of this review.
