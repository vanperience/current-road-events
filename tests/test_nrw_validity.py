"""Synthetic temporal cases; no agency event bodies or road/user records."""
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
import random
from xml.etree import ElementTree as ET

from test_feeds import nrw_xml, NOW
from traffic import core, feeds
from traffic.nrw_validity import finite_windows


def at(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace('+00:00', 'Z')


def period(start, end, extra='', kind='validPeriod'):
    return f'<{kind}><startOfPeriod>{at(start)}</startOfPeriod><endOfPeriod>{at(end)}</endOfPeriod>{extra}</{kind}>'


class NRWValidity(unittest.TestCase):
    def parse(self, extra, **kwargs):
        return feeds.parse('de-nw-works', nrw_xml('7.1 50.7 7.101 50.701', validity_extension=extra, **kwargs), NOW)

    def snapshot(self, rows):
        f=core.Feed.from_entry('de-nw-works', feeds.FEEDS['de-nw-works'])
        return f, {'schema':1,'created_at':NOW-120,'sources':{f.id:{
            'policy':f.fingerprint,'status':'ready','published_at':NOW-120,'checked_at':NOW-120,
            'fresh_until':NOW+780,'events':core.normalize_events(rows,f)}}}

    def current(self, rows, now):
        f,state=self.snapshot(rows)
        return core.corridor_snapshot(state,{f.id:f},core.Bounds.from_values([7,50.5,7.5,51],corridor=True),now)['events']

    def test_exact_finite_window_and_empty_day_week_month_stays_a_warning(self):
        [row]=self.parse(period(NOW-30,NOW+30,'<recurringDayWeekMonthPeriod/>'))
        self.assertEqual((row['valid_from'],row['valid_until']),(NOW-30,NOW+30))
        self.assertEqual((row['kind'],row['direction'],row['hard']),('restriction','unknown',False))
        self.assertTrue(row['possible_closure'])
        self.assertEqual(len(self.current([row],NOW-30)),1)
        self.assertEqual(self.current([row],NOW+30),[])

    def test_future_window_is_not_current_and_start_is_inclusive(self):
        rows=self.parse(period(NOW+30,NOW+60))
        self.assertEqual(self.current(rows,NOW),[])
        self.assertEqual(len(self.current(rows,NOW+30)),1)
        self.assertEqual(self.current(rows,NOW+60),[])

    def test_overlapping_and_adjacent_periods_are_a_single_continuous_warning(self):
        [row]=self.parse(period(NOW-90,NOW)+period(NOW-30,NOW+30)+period(NOW+30,NOW+60))
        self.assertEqual((row['valid_from'],row['valid_until']),(NOW-90,NOW+60))

    def test_exception_splits_window_without_warning_in_the_excluded_interval(self):
        rows=self.parse(period(NOW-120,NOW+120)+period(NOW-30,NOW+30,kind='exceptionPeriod'))
        self.assertEqual([(r['valid_from'],r['valid_until']) for r in rows],[(NOW-120,NOW-30),(NOW+30,NOW+120)])
        self.assertEqual(len({r['id'] for r in rows}),2)
        self.assertEqual(self.current(rows,NOW),[])
        self.assertEqual(len(self.current(rows,NOW+30)),1)

    def test_unknown_recurrence_timezone_or_extension_retains_outer_possible_warning(self):
        good=period(NOW-30,NOW+30)
        cases=[
            period(NOW-30,NOW+30,'<recurringDayWeekMonthPeriod><applicableDay>tuesday</applicableDay></recurringDayWeekMonthPeriod>'),
            good.replace('Z</startOfPeriod>','</startOfPeriod>'),
            period(NOW-30,NOW+30,'<recurringTimePeriodOfDay/>'),
            good.replace('</validPeriod>','<unexpected/></validPeriod>'),
            '<validPeriod/>',
            good.replace('</startOfPeriod>','</startOfPeriod><startOfPeriod>'+at(NOW-10)+'</startOfPeriod>'),
        ]
        for extra in cases:
            with self.subTest(extra=extra):
                [row]=self.parse(extra)
                self.assertEqual((row['valid_from'],row['valid_until']),(1797352200,1797366600))
                self.assertTrue(row['possible_closure']);self.assertFalse(row['hard'])

    def test_period_outside_outer_is_not_a_current_record_and_clipping_respects_outer(self):
        self.assertEqual(self.parse(period(NOW+20000,NOW+21000)),[])
        [row]=self.parse(period(NOW-20000,NOW+20000))
        self.assertEqual((row['valid_from'],row['valid_until']),(1797352200,1797366600))

    def test_ended_piece_is_physically_removed_without_a_network_fetch(self):
        rows=self.parse(period(NOW-30,NOW+30));f,state=self.snapshot(rows)
        with tempfile.TemporaryDirectory(prefix='synthetic-nrw-expiry-') as name:
            root=Path(name).resolve();core.write_snapshot(root,state)
            core.expire_state(root,{f.id:f},NOW+30)
            self.assertEqual(core.read_snapshot(root)['sources'][f.id]['events'],[])
            self.assertNotIn(rows[0]['id'],(root/core.STATE_FILE).read_text())

    def test_ordinary_works_do_not_acquire_possible_closure(self):
        [row]=self.parse(period(NOW-30,NOW+30),action='laneClosures')
        self.assertNotIn('possible_closure',row);self.assertFalse(row['hard'])

    def test_interval_results_match_an_independent_discrete_set_oracle(self):
        rng=random.Random(2075)
        for _ in range(128):
            valid=[sorted(rng.sample(range(80,171),2)) for _ in range(rng.randrange(6))]
            excluded=[sorted(rng.sample(range(80,171),2)) for _ in range(rng.randrange(6))]
            body='<validityTimeSpecification xmlns="http://datex2.eu/schema/2/2_0">'
            body+=f'<overallStartTime>{at(100)}</overallStartTime><overallEndTime>{at(150)}</overallEndTime>'
            body+=''.join(period(a,b) for a,b in valid)
            body+=''.join(period(a,b,kind='exceptionPeriod') for a,b in excluded)+'</validityTimeSpecification>'
            result=finite_windows(ET.fromstring(body),feeds.instant)
            self.assertIsNotNone(result)
            actual={t for a,b in result for t in range(a,b)}
            expected={t for t in range(100,150) if (not valid or any(a<=t<b for a,b in valid))
                      and not any(a<=t<b for a,b in excluded)}
            self.assertEqual(actual,expected)


if __name__=='__main__':unittest.main()
