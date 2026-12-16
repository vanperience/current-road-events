# Contributing

Keep one adapter per agency profile and prefer national access points, consolidated DATEX II, documented push subscriptions or versioned deltas. For deltas prove sequence-gap detection, reconnect and full reconciliation before enabling them. For polling use validators and appropriate source intervals. Never bypass access restrictions or automatically clear a 401/403/429 hold.

Each source proposal needs a primary documentation URL, precise data license and attribution, publication semantics, road/vehicle/direction scope, byte/time limits and explicit coverage gaps. A fetch timestamp cannot turn old agency data into a new publication. Unknown direction, partial lane counts, access exemptions, time schedules and unbound geometry remain warnings. Do not copy data or code from a source with unverified distribution rights.

All tests must use invented records and coordinates. Include publication regression, changed data under the same timestamp, complete empty withdrawal, cancellation, duplicate IDs, expired/unknown end, source failure, network loss, restart, ramp/opposite direction and ordinary works that must not become full closures. Test physical deletion, including an independently running expirer and its restart. Never upload real event samples, routes, user information, secrets or runtime state to an issue or repository.

Run `python3 -B -m unittest discover -s tests`. Document changes to the public schema and update operator selection together. Code review must distinguish parser evidence, service deployment, public HTTP delivery and actual navigation behavior. A backend test does not prove a device routing decision.

Do not post to OSM, send community messages, edit the map or import agency data into a third-party service as part of testing. Coordinate separately with their maintainers if an owner later authorizes outreach. Respect third-party code licenses; linking to an AGPL project does not authorize silently copying it under this project's future license.
