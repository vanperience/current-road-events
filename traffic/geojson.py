"""In-memory GeoJSON view of the current response, with expiry and provenance."""
from .core import DataError, epoch


def feature_collection(response, now):
    epoch(now)
    if response.get("schema") != 1 or response.get("valid_until", 0) <= now:
        return {"type": "FeatureCollection", "complete": False, "features": []}
    sources = {s["id"]: s for s in response.get("sources", [])}
    features = []
    for event in response.get("events", []):
        source = sources.get(event.get("source"), {})
        deadline = min(response["valid_until"], source.get("fresh_until", 0), event.get("valid_until") or response["valid_until"])
        if (deadline <= now or source.get("cadence") == "daily"
                or event.get("valid_from", 0) > now):
            continue
        points = event.get("geometry")
        if not isinstance(points, list) or not points:
            raise DataError("missing current geometry")
        features.append({
            "type": "Feature", "id": source["id"] + ":" + event["id"],
            "geometry": {"type": "Point" if len(points) == 1 else "LineString",
                         "coordinates": points[0] if len(points) == 1 else points},
            "properties": {k: event[k] for k in ("source", "kind", "direction", "hard", "road", "valid_from", "valid_until")}
                          | {**({"status": "ongoing"} if event.get("status") == "ongoing" else {}),
                             "possible_closure": event.get("possible_closure", False),
                             "expires_at": deadline, "published_at": source.get("published_at", 0),
                             "status": source.get("status"), "attribution": source.get("attribution", ""),
                             "license": source.get("license", "")},
        })
    return {"type": "FeatureCollection", "complete": False, "features": features,
            "expires_at": response["valid_until"]}
