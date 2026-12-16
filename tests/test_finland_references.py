"""Synthetic DATEX cross-reference, cache and geometry counterexamples."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_finland import NOW, stamp, record, document
from traffic.core import Feed, Bounds, read_snapshot, corridor_snapshot, expire_state
from traffic.collector import Download, collect
from traffic.feeds import FEEDS, parse, published_at
from traffic.finland import SOURCE, FEED, distance
from traffic.finland_references import proofs, download


def xml(*, second='opposite', second_code='200', version=1, vehicle='', state='active'):
    def location(direction, code):
        return f'''<locationContainedInGroup xsi:type="loc:SingleRoadLinearLocation"><roadNumber>42</roadNumber>
          <alertCLinear><alertCLocationCountryCode>synthetic</alertCLocationCountryCode>
          <alertCLocationTableNumber>7</alertCLocationTableNumber><alertCLocationTableVersion>1</alertCLocationTableVersion>
          <alertCDirection><alertCDirectionCoded>positive</alertCDirectionCoded><alertCAffectedDirection>{direction}</alertCAffectedDirection></alertCDirection>
          <alertCMethod2PrimaryPointLocation><specificLocation>100</specificLocation></alertCMethod2PrimaryPointLocation>
          <alertCMethod2SecondaryPointLocation><specificLocation>{code}</specificLocation></alertCMethod2SecondaryPointLocation>
          </alertCLinear></locationContainedInGroup>'''
    return f'''<payload xmlns="http://datex2.eu/schema/3/d2Payload" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:loc="http://datex2.eu/schema/3/locationReferencing">
      <situation id="invented-finnish-closure"><situationRecord xsi:type="sit:RoadOrCarriagewayOrLaneManagement" version="{version}">
      <situationRecordVersionTime>{stamp(-10)}</situationRecordVersionTime><validityStatus>{state}</validityStatus>
      <overallStartTime>{stamp(-30)}</overallStartTime><overallEndTime>{stamp(600)}</overallEndTime>
      <complianceOption>mandatory</complianceOption><roadOrCarriagewayOrLaneManagementType>roadClosed</roadOrCarriagewayOrLaneManagementType>
      <locationReference xsi:type="loc:LocationGroupByList">{location('aligned','200')}{location(second,second_code)}</locationReference>{vehicle}
      </situationRecord></situation></payload>'''.encode()


def unknown_record():
    r = record(); r['properties']['announcements'][0]['locationDetails']['roadAddressLocation']['direction'] = 'unknown'
    loc=r['properties']['announcements'][0]['locationDetails']['roadAddressLocation']
    loc['primaryPoint']['alertCLocation']={'locationCode':100}
    loc['secondaryPoint']['alertCLocation']={'locationCode':200}
    return r


class ReferenceTests(unittest.TestCase):
    def test_same_version_and_same_alertc_scope_opposites_prove_both(self):
        proof = proofs(xml(), NOW)
        [e] = parse(SOURCE, document(unknown_record()), NOW, supplement=proof)
        self.assertEqual((e['direction'], e['hard']), ('both', True))

    def test_coded_direction_alone_different_scope_version_or_vehicle_never_upgrades(self):
        variants = [xml(second='aligned'), xml(second='unknown'), xml(second_code='201'),
                    xml(version=2), xml(vehicle='<forVehiclesWithCharacteristics/>'), xml(state='inactive')]
        for body in variants:
            with self.subTest(body_length=len(body)):
                [e] = parse(SOURCE, document(unknown_record()), NOW, supplement=proofs(body, NOW))
                self.assertEqual((e['direction'], e['hard']), ('unknown', False))
        p = proofs(xml(), NOW)
        next(iter(p.values()))['version_time'] -= 1
        self.assertFalse(parse(SOURCE, document(unknown_record()), NOW, supplement=p)[0]['hard'])
        row=unknown_record();row['properties']['announcements'][0]['locationDetails']['roadAddressLocation']['secondaryPoint']['alertCLocation']['locationCode']=201
        self.assertFalse(parse(SOURCE,document(row),NOW,supplement=proofs(xml(),NOW))[0]['hard'])

    def test_unknown_reference_or_missing_endpoint_cannot_prove_both(self):
        for body in (xml().replace(b'<specificLocation>200</specificLocation>', b''),
                     b'<!DOCTYPE example>' + xml(), xml().decode().encode('utf-16')):
            try:
                p = proofs(body, NOW)
            except (ValueError, UnicodeError):
                continue
            self.assertFalse(parse(SOURCE, document(unknown_record()), NOW, supplement=p)[0]['hard'])

    def test_long_line_is_split_at_real_vertices_without_bridging_or_loss(self):
        r = record(); points = [[24.9 + i * .0002, 60.1] for i in range(513)]
        r['geometry'] = {'type':'LineString','coordinates':points}
        result = parse(SOURCE, document(r), NOW)
        self.assertGreater(len(result), 1)
        recovered = result[0]['geometry'][:]
        for part in result[1:]:
            self.assertEqual(recovered[-1], part['geometry'][0])
            recovered.extend(part['geometry'][1:])
        self.assertEqual(recovered, points)
        self.assertTrue(all(2 <= len(e['geometry']) <= 512 and e['hard'] for e in result))
        self.assertTrue(all(sum(distance(a,b) for a,b in zip(e['geometry'],e['geometry'][1:])) <= 5000 for e in result))

    def test_one_sparse_long_edge_does_not_invent_geometry_or_hard_eligibility(self):
        r = record(); points = [[24.9,60.1],[25.3,60.1]];r['geometry']['coordinates'] = points
        [e] = parse(SOURCE, document(r), NOW)
        self.assertEqual(e['geometry'], points)
        self.assertFalse(e['hard'])

    def test_304_requires_unchanged_reference_or_refetches_primary(self):
        feed = Feed.from_entry(SOURCE, FEED)
        body = document(unknown_record())
        def first(f, _prior):
            return Download(xml(), etag='"r"', transfer_bytes=100) if f.id != SOURCE else Download(body, etag='"p"', transfer_bytes=200)
        with patch('traffic.finland_references.time.time',return_value=NOW):
            wire = download(feed, {}, first)
            prior = {'status':'ready','auxiliary':wire.auxiliary}
            def revalidate(f,_prior): return Download(b'',etag='"p"' if f.id==SOURCE else '"r"',not_modified=True,transfer_bytes=0)
            same = download(feed, prior, revalidate)
            self.assertTrue(same.not_modified)
            calls=[]
            def changed(f,_prior):
                calls.append(f.id)
                if f.id != SOURCE:return Download(xml(version=2),etag='"r2"',transfer_bytes=100)
                return Download(b'',etag='"p"',not_modified=True,transfer_bytes=0) if len(calls)==1 else Download(body,etag='"p"',transfer_bytes=200)
            changed_wire=download(feed,prior,changed)
            self.assertEqual(calls,[SOURCE,'fi-datex-references',SOURCE])
            self.assertFalse(changed_wire.not_modified)
            self.assertFalse(parse(SOURCE,changed_wire.data,NOW,supplement=changed_wire.auxiliary['proofs'])[0]['hard'])

    def test_current_proof_data_stays_private_and_expires_physically_with_events(self):
        f = Feed.from_entry(SOURCE,FEED); aux={'status':'ready','proofs':proofs(xml(),NOW)}
        with tempfile.TemporaryDirectory(prefix='synthetic-references-') as name:
            root=Path(name).resolve()
            collect(root,{SOURCE:f},parse,download=lambda _:Download(document(unknown_record()),auxiliary=copy.deepcopy(aux)),published_at=published_at,clock=lambda:NOW)
            state=read_snapshot(root)
            reply=corridor_snapshot(state,{SOURCE:f},Bounds.from_values([24.89,60.09,24.92,60.12],corridor=True),NOW)
            self.assertTrue(reply['events'][0]['hard'])
            self.assertNotIn('auxiliary',json.dumps(reply))
            self.assertNotIn('version_time',json.dumps(reply))
            expire_state(root,{SOURCE:f},NOW+180)
            current=read_snapshot(root)['sources'][SOURCE]
            self.assertEqual(current['events'],[])
            self.assertEqual(current['auxiliary']['proofs'],{})

    def test_time_window_byte_drift_cannot_change_current_routing_under_old_publication(self):
        f=Feed.from_entry(SOURCE,FEED);now=NOW;body=document(record())
        with tempfile.TemporaryDirectory(prefix='synthetic-window-') as name:
            root=Path(name).resolve()
            def run():return collect(root,{SOURCE:f},parse,download=lambda _:Download(body),published_at=published_at,clock=lambda:now)
            self.assertEqual(run()['sources'][SOURCE],'ready')
            now+=61
            data=json.loads(body);data['features'][0]['properties']['contact']={'name':'changed synthetic metadata'};body=json.dumps(data).encode()
            self.assertEqual(run()['sources'][SOURCE],'ready')
            self.assertEqual(read_snapshot(root)['sources'][SOURCE]['published_at'],NOW-5)
            now+=61
            data['features'][0]['geometry']['coordinates'][0][0]+=.001;body=json.dumps(data).encode()
            self.assertEqual(run()['sources'][SOURCE],'stale')


if __name__ == '__main__':
    unittest.main()
