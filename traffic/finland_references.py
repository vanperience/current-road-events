"""Current version-bound DATEX references. No raw XML or event history is stored."""
import hashlib
import json
import time
from xml.etree import ElementTree as ET

from .finland import FEED, instant, require

URL = 'https://tie.digitraffic.fi/api/traffic-message/v2/traffic-announcements/datex2-3.7.xml'
XSI = '{http://www.w3.org/2001/XMLSchema-instance}type'


def local(element):
    return element.tag.rsplit('}', 1)[-1]


def texts(element, name):
    return [(e.text or '').strip() for e in element.iter() if local(e) == name]


def scope(element, path=()):
    # Direction named in free text never contributes evidence.
    if local(element) in ('alertCAffectedDirection', 'alertCDirectionNamed'):
        return []
    path = path + (local(element),)
    if not len(element):
        return [(path, (element.text or '').strip())]
    return [item for child in element for item in scope(child, path)]


def proofs(data, now):
    require(isinstance(data, bytes) and 0 < len(data) <= 2_000_000, 'Finland DATEX budget')
    text = data.decode('utf-8-sig')
    require('<!DOCTYPE' not in text.upper() and '<!ENTITY' not in text.upper(), 'unsupported XML declaration')
    tree = ET.fromstring(text)
    require(local(tree) == 'payload' and tree.tag.startswith('{http://datex2.eu/schema/3/'), 'unexpected Finland DATEX root')
    require(not texts(tree, 'publicationTruncated'), 'incomplete Finland DATEX')
    output = {}
    for sit in (e for e in tree.iter() if local(e) == 'situation'):
        sid = sit.get('id')
        require(isinstance(sid, str) and 0 < len(sid) <= 256, 'invalid Finland DATEX situation')
        key = 'fi-' + hashlib.sha256(sid.encode()).hexdigest()
        records = [e for e in sit if local(e) == 'situationRecord'
                   and e.get(XSI, '').rsplit(':', 1)[-1] == 'RoadOrCarriagewayOrLaneManagement']
        if len(records) != 1:
            continue
        rec = records[0]
        if texts(rec, 'roadOrCarriagewayOrLaneManagementType') != ['roadClosed'] or texts(rec, 'complianceOption') != ['mandatory']:
            continue
        if texts(rec, 'validityStatus') not in (['active'], ['definedByValidityTimeSpec']):
            continue
        if any('vehicle' in local(e).lower() for e in rec.iter()):
            continue
        starts = texts(rec, 'overallStartTime'); ends = texts(rec, 'overallEndTime')
        if len(starts) != 1 or not 0 < instant(starts[0]) <= now or len(ends) > 1:
            continue
        if ends and (not instant(ends[0]) or instant(ends[0]) <= now):
            continue
        versions = texts(rec, 'situationRecordVersionTime')
        version = rec.get('version', '')
        if not version.isdigit() or int(version) <= 0 or len(versions) != 1 or not 0 < instant(versions[0]) <= now:
            continue
        groups, roads, endpoint_hashes = {}, set(), set()
        for loc in (e for e in rec.iter() if local(e) == 'locationReference' or local(e) == 'locationContainedInGroup'):
            if loc.get(XSI, '').rsplit(':', 1)[-1] != 'SingleRoadLinearLocation':
                continue
            values = texts(loc, 'roadNumber')
            if not values or any(not v.isdigit() or not 0 < int(v) <= 99999 for v in values):
                groups = {}; break
            roads.update(str(int(v)) for v in values)
            references = [e for e in loc.iter() if local(e) == 'alertCLinear']
            if len(references) != 1:
                groups = {}; break
            for ref in references:
                required = ('alertCLocationCountryCode', 'alertCLocationTableNumber', 'alertCLocationTableVersion', 'alertCDirectionCoded')
                if (any(len(texts(ref, name)) != 1 or not texts(ref, name)[0] for name in required)
                        or texts(ref, 'alertCDirectionCoded')[0] not in ('positive', 'negative')
                        or sum('PrimaryPointLocation' in local(e) for e in ref.iter()) != 1
                        or sum('SecondaryPointLocation' in local(e) for e in ref.iter()) != 1):
                    groups = {}; break
                endpoints = [e for e in ref.iter() if 'PrimaryPointLocation' in local(e) or 'SecondaryPointLocation' in local(e)]
                if any(len(texts(e, 'specificLocation')) != 1 or not texts(e, 'specificLocation')[0].isdigit()
                       or int(texts(e, 'specificLocation')[0]) <= 0 for e in endpoints):
                    groups = {}; break
                pair = [texts(e, 'specificLocation')[0] for kind in ('PrimaryPointLocation', 'SecondaryPointLocation')
                        for e in endpoints if kind in local(e)]
                endpoint_hashes.add(signature([str(int(v)) for v in pair]))
                directions = texts(ref, 'alertCAffectedDirection')
                if len(directions) != 1 or directions[0] not in ('aligned', 'opposite', 'both'):
                    groups = {}; break
                identity = json.dumps(scope(ref), sort_keys=True)
                groups.setdefault(identity, set()).add(directions[0])
            else:
                continue
            break
        if len(roads) != 1 or len(endpoint_hashes) != 1 or not groups or not all('both' in d or {'aligned', 'opposite'} <= d for d in groups.values()):
            continue
        require(key not in output, 'duplicate Finland DATEX proof')
        output[key] = {'direction': 'both', 'road': next(iter(roads)), 'version': int(version),
                       'version_time': instant(versions[0]), 'endpoint_digest': next(iter(endpoint_hashes)),
                       'scope_digest': signature(sorted(groups))}
    return output


def signature(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def download(feed, prior, fetch_single):
    from .core import Feed as RegisteredFeed
    from .collector import Download, Stale
    require(feed.url == FEED['url'], 'unexpected Finland primary URL')
    reference = RegisteredFeed.from_entry('fi-datex-references', {**FEED, 'url': URL, 'approved': False, 'max_bytes': 2_000_000})
    previous = prior.get('auxiliary', {})
    if previous.get('policy') != reference.fingerprint:
        previous = {}
    primary = fetch_single(feed, prior)
    secondary = fetch_single(reference, previous)
    now = int(time.time())
    if secondary.not_modified:
        require(previous.get('status') == 'ready' and isinstance(previous.get('proofs'), dict), 'unbound reference revalidation')
        if (secondary.etag and secondary.etag != previous.get('etag') or secondary.last_modified and secondary.last_modified != previous.get('last_modified')):
            raise Stale('reference validator changed')
        auxiliary = {**previous, 'checked_at': now}
    else:
        parsed = proofs(secondary.data, now)
        auxiliary = {'policy': reference.fingerprint, 'status': 'ready', 'proofs': parsed,
                     'signature': signature(parsed), 'etag': secondary.etag,
                     'last_modified': secondary.last_modified, 'full_checked_at': now, 'checked_at': now}
    # A changed reference requires the primary parser again. Never reuse old
    # upgraded events after a new or withdrawn reference under a 304 response.
    total = (primary.transfer_bytes or 0) + (secondary.transfer_bytes or 0)
    if primary.not_modified and previous.get('signature') != auxiliary['signature']:
        primary = fetch_single(feed, {})
        total += primary.transfer_bytes or 0
    return Download(primary.data, max(primary.age, secondary.age), primary.representation_at,
                    primary.etag, primary.last_modified, primary.not_modified, total, auxiliary)
