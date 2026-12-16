"""Durable provider holds and volatile anonymous limits, with synthetic inputs."""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from email.message import Message
from unittest.mock import patch

from test_traffic_core import source, event, NOW
from traffic import collector, core, controls, http_service
from traffic.rate_limit import RateLimit, CLIENT_HEADER


class DurableHolds(unittest.TestCase):
    def test_existing_operator_marker_is_held_without_any_runtime_snapshot(self):
        with tempfile.TemporaryDirectory(prefix='synthetic-operator-hold-') as name:
            base=Path(name).resolve();control=base/'controls';control.mkdir();runtime=base/'run';runtime.mkdir();f=source()
            marker=control/(f.id+'.hold');marker.touch(mode=0o600)
            def forbidden(_):self.fail('operator hold was bypassed')
            result=collector.collect(runtime,{f.id:f},lambda *_:[],download=forbidden,clock=lambda:NOW,control_dir=control)
            self.assertEqual(result['sources'][f.id],'held')
            self.assertEqual(core.read_snapshot(runtime)['sources'][f.id]['status'],'blocked')
            self.assertEqual(list(control.iterdir()),[marker]);self.assertEqual(marker.read_bytes(),b'')

    def test_hold_survives_a_completely_new_volatile_runtime_directory(self):
        with tempfile.TemporaryDirectory(prefix='synthetic-controls-') as name:
            base=Path(name).resolve(); control=base/'controls';control.mkdir()
            first=base/'run-first';first.mkdir();second=base/'run-after-reboot';second.mkdir()
            f=source();calls=[]
            def blocked(feed):calls.append(feed.id);raise collector.Blocked('synthetic denial')
            result=collector.collect(first,{f.id:f},lambda *_:[],download=blocked,clock=lambda:NOW,control_dir=control)
            self.assertEqual(result['sources'][f.id],'blocked')
            self.assertTrue(controls.held(control,f.id))
            self.assertEqual([p.stat().st_size for p in control.iterdir()],[0])
            changed=source(url='https://other.example.invalid/feed',ttl=180)
            result=collector.collect(second,{changed.id:changed},lambda *_:[],download=blocked,clock=lambda:NOW+1000,control_dir=control)
            self.assertEqual(result['sources'][f.id],'held')
            self.assertEqual(calls,[f.id])
            state=core.read_snapshot(second)['sources'][f.id]
            self.assertEqual((state['status'],state['events']),('blocked',[]))

    def test_legacy_volatile_hold_is_migrated_without_another_request(self):
        with tempfile.TemporaryDirectory(prefix='synthetic-migrate-') as name:
            base=Path(name).resolve();control=base/'controls';control.mkdir();runtime=base/'run';runtime.mkdir()
            f=source()
            collector.collect(runtime,{f.id:f},lambda *_:[],download=lambda _: (_ for _ in ()).throw(collector.Blocked()),clock=lambda:NOW)
            def forbidden(_):self.fail('held source was contacted')
            collector.collect(runtime,{f.id:f},lambda *_:[],download=forbidden,clock=lambda:NOW+100,control_dir=control)
            self.assertTrue(controls.held(control,f.id))

    def test_control_error_and_symlink_are_fail_closed_before_network(self):
        with tempfile.TemporaryDirectory(prefix='synthetic-control-error-') as name:
            base=Path(name).resolve();runtime=base/'run';runtime.mkdir();control=base/'controls';control.mkdir();f=source()
            (control/(f.id+'.hold')).symlink_to(base/'missing')
            def forbidden(_):self.fail('unsafe control storage allowed a request')
            with self.assertRaises((core.DataError,OSError)):
                collector.collect(runtime,{f.id:f},lambda *_:[],download=forbidden,control_dir=control,clock=lambda:NOW)
            with self.assertRaises(core.DataError):
                collector.collect(runtime,{f.id:f},lambda *_:[],download=forbidden,control_dir=runtime,clock=lambda:NOW)

    def test_all_provider_denial_codes_create_only_durable_empty_markers(self):
        for code in (401,403,429):
            with self.subTest(code=code),tempfile.TemporaryDirectory(prefix='synthetic-code-') as name:
                base=Path(name).resolve();runtime=base/'run';runtime.mkdir();control=base/'controls';control.mkdir();f=source()
                response=type('Response',(),{'status':code})()
                def denied(_):return collector.read_response(response,f,deadline=1)
                collector.collect(runtime,{f.id:f},lambda *_:[],download=denied,clock=lambda:NOW,control_dir=control)
                self.assertTrue(controls.held(control,f.id))
                self.assertEqual(next(control.iterdir()).read_bytes(),b'')


class RequestLimits(unittest.TestCase):
    def setUp(self):self.now=100.0
    def make(self,**kw):return RateLimit(rate=1,burst=2,total_rate=100,total_burst=100,clock=lambda:self.now,**kw)

    def test_burst_refill_and_separate_clients(self):
        limit=self.make()
        self.assertTrue(limit.allow('192.0.2.1'));self.assertTrue(limit.allow('192.0.2.1'));self.assertFalse(limit.allow('192.0.2.1'))
        self.assertTrue(limit.allow('192.0.2.2'))
        self.now+=1
        self.assertTrue(limit.allow('192.0.2.1'))
        self.assertTrue(all(isinstance(key,bytes) and len(key)==16 for key in limit.clients))
        self.assertNotIn('192.0.2.',str(limit.clients))

    def test_operator_defaults_preserve_six_initial_requests_and_two_per_second(self):
        limit=RateLimit(clock=lambda:self.now)
        self.assertEqual(limit.maximum,8192);self.assertEqual(limit.ttl,10)
        self.assertTrue(all(limit.allow('192.0.2.1') for _ in range(6)))
        self.assertFalse(limit.allow('192.0.2.1'))
        self.assertTrue(limit.allow('192.0.2.2'))
        self.now+=.5
        self.assertTrue(limit.allow('192.0.2.1'))
        self.assertFalse(limit.allow('192.0.2.1'))

    def test_memory_bound_expiry_and_malformed_identity_share_one_bucket(self):
        limit=self.make(maximum=2,ttl=2)
        self.assertTrue(limit.allow(None));self.assertTrue(limit.allow('forged-not-an-ip'));self.assertFalse(limit.allow('another-invalid'))
        self.assertTrue(limit.allow('192.0.2.1'));self.assertFalse(limit.allow('192.0.2.2'))
        self.assertLessEqual(len(limit.clients),2)
        self.now+=3
        self.assertTrue(limit.allow('192.0.2.2'))
        self.assertEqual(len(limit.clients),1)

    def test_http_rejection_happens_before_snapshot_or_query_processing(self):
        class FakeLimit:
            def allow(self,value):return False
        handler=http_service.Handler.__new__(http_service.Handler)
        handler.server=type('Server',(),{'request_limit':FakeLimit()})()
        handler.headers=Message();handler.headers[CLIENT_HEADER]='192.0.2.1'
        with patch.object(handler,'_emit') as emit,patch('traffic.http_service.response_for') as response:
            handler.do_GET()
        response.assert_not_called();emit.assert_called_once_with(429,{'error':'request_rate_limited'})

    def test_global_limit_and_fractional_refill(self):
        limit=RateLimit(rate=100,burst=100,total_rate=1,total_burst=2,clock=lambda:self.now)
        self.assertTrue(limit.allow('192.0.2.1'));self.assertTrue(limit.allow('192.0.2.2'));self.assertFalse(limit.allow('192.0.2.3'))
        self.now+=.5;self.assertFalse(limit.allow('192.0.2.3'))
        self.now+=.5;self.assertTrue(limit.allow('192.0.2.3'))

    def test_idle_reader_physically_removes_peer_hashes_without_another_request(self):
        server=http_service._Reader(('127.0.0.1',0),http_service.Handler)
        server.request_limit=RateLimit(ttl=.05)
        self.assertTrue(server.request_limit.allow('192.0.2.1'))
        self.assertEqual(len(server.request_limit.clients),1)
        thread=threading.Thread(target=lambda:server.serve_forever(poll_interval=.02),daemon=True)
        thread.start()
        try:
            deadline=time.monotonic()+1
            while server.request_limit.clients and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertEqual(len(server.request_limit.clients),0)
        finally:
            server.shutdown();server.server_close();thread.join(timeout=3)

    def test_prune_drops_only_idle_hashes_exactly_at_ttl_and_keeps_tokens(self):
        limit=self.make(ttl=10)
        self.assertTrue(limit.allow('192.0.2.1'));self.assertTrue(limit.allow('192.0.2.1'));self.assertFalse(limit.allow('192.0.2.1'))
        drained=list(limit.clients.values())
        self.now+=5;self.assertTrue(limit.allow('192.0.2.2'))
        limit.prune()
        self.assertEqual(list(limit.clients.values())[0],drained[0])
        self.now+=4.999;limit.prune()
        self.assertEqual(len(limit.clients),2)
        self.now+=.001;limit.prune()
        self.assertEqual(len(limit.clients),1)
        self.assertEqual(list(limit.clients.values())[0][1],105.0)
        self.now+=10;limit.prune()
        self.assertEqual(len(limit.clients),0)

    def test_reader_service_actions_never_raises(self):
        class Broken:
            def prune(self):raise RuntimeError('synthetic')
        server=http_service._Reader.__new__(http_service._Reader)
        server.request_limit=Broken()
        server.service_actions()

    def test_real_loopback_reader_returns_429_without_echoing_query_or_client(self):
        with tempfile.TemporaryDirectory(prefix='synthetic-reader-rate-') as name:
            root=Path(name).resolve();f=source();now=int(time.time())
            row=event(valid_from=now-1,valid_until=now+600)
            core.write_snapshot(root,{'schema':1,'created_at':now,'sources':{f.id:{
                'policy':f.fingerprint,'status':'ready','published_at':now,'checked_at':now,
                'fresh_until':now+120,'events':[row]}}})
            server=http_service._Reader(('127.0.0.1',0),http_service.Handler)
            server.state_dir=root;server.feeds={f.id:f};server.request_limit=RateLimit(rate=.001,burst=2)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            url=f'http://127.0.0.1:{server.server_port}'+http_service.PATH+'?west=7.1&south=50.7&east=7.2&north=50.8'
            try:
                for _ in range(2):
                    with urlopen(Request(url,headers={CLIENT_HEADER:'192.0.2.1'}),timeout=2) as r:self.assertEqual(r.status,200)
                with self.assertRaises(HTTPError) as caught:
                    urlopen(Request(url+'&synthetic_private_marker=do-not-echo',headers={CLIENT_HEADER:'192.0.2.1'}),timeout=2)
                err=caught.exception;self.assertEqual(err.code,429);body=err.read()
                self.assertEqual(json.loads(body),{'error':'request_rate_limited'})
                self.assertEqual(err.headers['Retry-After'],'1')
                self.assertNotIn(b'192.0.2.1',body);self.assertNotIn(b'do-not-echo',body)
                err.close()
            finally:
                server.shutdown();server.server_close();thread.join(timeout=3)


if __name__=='__main__':unittest.main()
