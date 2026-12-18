"""Planning work is bounded and reused without weakening queued-action checks."""
import re
import time
import unittest
import uuid
from unittest.mock import patch

from . import test_ha_inventory, test_status_queries
from .ha_devices import _intent_pattern, intent


class PlanningTests(unittest.TestCase):
    setUp = test_ha_inventory.InventoryTests.setUp
    tearDown = test_ha_inventory.InventoryTests.tearDown
    refresh = test_ha_inventory.InventoryTests.refresh
    save = test_ha_inventory.InventoryTests.save
    ask = test_status_queries.StatusTests.ask

    def test_large_name_set_keeps_compiled_patterns_after_other_regex_work(self):
        _intent_pattern.cache_clear()
        names = [f'Fixture Light {index}' for index in range(70)]
        def scan():
            return [name for name in names if intent('What is Fixture Light 37?', name, 'light.fixture')]
        self.assertEqual(scan(), ['Fixture Light 37'])
        before = _intent_pattern.cache_info()
        # More unrelated patterns than fit in Python's normal regex cache.
        for index in range(700):
            re.compile(f'unrelated fixture {index}')
        self.assertEqual(scan(), ['Fixture Light 37'])
        self.assertEqual(_intent_pattern.cache_info().misses, before.misses)
        self.assertLessEqual(_intent_pattern.cache_info().currsize, 4096)

    def test_compound_plan_reads_inventory_once(self):
        with patch.object(self.service.inventory, 'rows', wraps=self.service.inventory.rows) as rows:
            plan = self.service.resolve_plan('Turn on Living Room then turn off Bedroom', self.service.settings())
        self.assertEqual(plan['kind'], 'compound')
        self.assertEqual(rows.call_count, 1)

    def test_normal_dispatch_builds_plan_only_once(self):
        with patch.object(self.service, 'resolve_plan', wraps=self.service.resolve_plan) as planner:
            result = self.ask('Turn on Living Room then turn off Bedroom')
        self.assertEqual(result['status'], 'answered', result)
        self.assertEqual(planner.call_count, 1)

    def queued(self, text):
        entry = dict(id=uuid.uuid4().hex, unit_id=None, trigger='text', started=time.time(),
                     processing_started_monotonic=time.monotonic())
        with patch.object(self.service.pool, 'submit') as submit:
            self.assertTrue(self.service.submit(entry, dict(status='done', text=text)))
        return entry, submit.call_args.args

    def test_queued_plan_cannot_survive_inventory_changes(self):
        entry, work = self.queued('Turn on Living Room then turn on Bedroom')
        self.save('light.bedroom', enabled=False)
        work[0](*work[1:])
        self.assertEqual(entry['reply']['status'], 'ignored')
        self.assertEqual(self.actions, [])

    def test_reused_plan_still_rechecks_live_device_capability(self):
        entry, work = self.queued('Turn on Living Room and set it to 30 percent')
        # The cached inventory is still dimmable, but the live device is not.
        self.rows[0]['attributes']['supported_color_modes'] = ['onoff']
        work[0](*work[1:])
        self.assertEqual(entry['reply']['status'], 'unsupported')
        self.assertEqual(self.actions, [])
        self.assertIn('ha_planned', entry['timings_ms'])
        self.assertIn('ha_started', entry['timings_ms'])
