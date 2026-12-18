"""Numbered lamp shorthand, complete group validation and ordered power actions."""
import time
import unittest
import uuid
from unittest.mock import patch

from . import test_ha_inventory, test_status_queries
from .home_assistant import HomeAssistantUnavailable


class LampCommandTests(unittest.TestCase):
    tearDown = test_ha_inventory.InventoryTests.tearDown
    refresh = test_ha_inventory.InventoryTests.refresh
    save = test_ha_inventory.InventoryTests.save
    command = test_ha_inventory.InventoryTests.command
    ask = test_status_queries.StatusTests.ask

    def setUp(self):
        test_ha_inventory.InventoryTests.setUp(self)
        for room in ('Living Room', 'Bedroom'):
            for number in (1, 2):
                self.rows.append(dict(entity_id=f'light.{room.lower().replace(" ", "_")}_lamp_{number}', state='off',
                    attributes=dict(friendly_name=f'{room} Lamp {number}', supported_color_modes=['brightness'])))
        self.refresh()

    def lamp_states(self, value):
        for row in self.rows:
            if '_lamp_' in row['entity_id']:
                row['state'] = value
        self.refresh()
        self.actions.clear()

    def actions_sent(self):
        return [(body['entity_id'], path.rsplit('/', 1)[-1]) for path, body in self.actions]

    def test_recorded_number_words_route_without_llm(self):
        self.lamp_states('on')
        self.rows[-4]['state'] = 'off'
        with patch.object(self.app.state.fleet.conversation, 'submit', side_effect=AssertionError('LLM used')):
            result = self.ask('Can you turn on living room lamp one and then turn off living room lamp two?')
        self.assertEqual(result['status'], 'answered', result)
        self.assertEqual(self.actions_sent(), [('light.living_room_lamp_1', 'turn_on'),
                                               ('light.living_room_lamp_2', 'turn_off')])

    def test_unnumbered_lamps_and_compact_spelling_select_both(self):
        for target, room in [('living room lamp', 'living_room'), ('living lamps', 'living_room'),
                             ('bedroom lamp', 'bedroom'), ('bedroomlamp', 'bedroom')]:
            for action, initial in [('on', 'off'), ('off', 'on')]:
                with self.subTest(target=target, action=action):
                    self.lamp_states(initial)
                    result = self.command(f'Turn {action} the {target}')
                    self.assertEqual(result['status'], 'answered', result)
                    self.assertEqual(self.actions_sent(), [(f'light.{room}_lamp_{n}', f'turn_{action}') for n in (1, 2)])

    def test_shared_number_list_and_explicit_number_stay_precise(self):
        for text, expected in [('Turn on living lamp 1 and 2', [1, 2]),
                               ('Turn living room lamps one and two on', [1, 2]),
                               ('Turn on living room lamp two', [2]),
                               ('Turn on living room lamp1', [1])]:
            self.lamp_states('off')
            result = self.command(text)
            self.assertEqual(result['status'], 'answered', result)
            self.assertEqual(self.actions_sent(), [(f'light.living_room_lamp_{n}', 'turn_on') for n in expected])

    def test_explicit_then_allows_group_off_followed_by_on_in_order(self):
        self.lamp_states('on')
        result = self.command('Hey Adam, turn off the living room lamp, then turn on living lamp 1 and 2.')
        self.assertEqual(result['status'], 'answered', result)
        self.assertEqual(self.actions_sent(), [('light.living_room_lamp_1', 'turn_off'),
            ('light.living_room_lamp_2', 'turn_off'), ('light.living_room_lamp_1', 'turn_on'),
            ('light.living_room_lamp_2', 'turn_on')])
        self.assertEqual(len(result['results']), 4)

    def test_contradictions_unknowns_negations_and_expanded_limit_fail_closed(self):
        for text in ('Turn off living room lamp and turn on living lamp 1 and 2',
                     'Turn off living room lamp then turn on living lamp 1 and 3',
                     'Turn on living room lamp then turn off bedroom lamp then turn off living lamp one',
                     'Turn on living room lamp and do not turn off bedroom lamp',
                     'Turn on living room lamp then turn off missing lamp',
                     'Turn on living room lamp then unlock missing door',
                     'Turn on living room lamp then turn it off'):
            self.lamp_states('off')
            result = self.command(text)
            self.assertNotIn(result['status'], ('answered', 'sent'), (text, result))
            self.assertEqual(self.actions, [], text)

    def test_group_is_only_power_and_preserves_other_exact_targets(self):
        for text in ('Dim living room lamp to 30%', 'Unlock living room lamp', 'What is living room lamp?'):
            self.command(text)
            self.assertEqual(self.actions, [])
        self.command('Turn on Living Room Light')
        self.assertEqual(self.actions_sent(), [('light.lounge', 'turn_on')])

    def test_disabled_missing_or_unavailable_member_blocks_whole_group(self):
        eid = 'light.living_room_lamp_2'
        for flags in ({'enabled': False}, {'imported': False}):
            self.save(eid, **flags)
            self.assertEqual(self.command('Turn on living room lamp')['status'], 'unsupported')
            self.assertEqual(self.actions, [])
            self.save(eid, enabled=True, imported=True)
        member = next(r for r in self.rows if r['entity_id'] == eid)
        member['state'] = 'unavailable'
        self.refresh()
        self.assertEqual(self.command('Turn on living room lamp')['status'], 'unsupported')
        self.rows.remove(member)
        self.refresh()
        self.assertEqual(self.command('Turn on living room lamp')['status'], 'unsupported')
        self.assertEqual(self.actions, [])

    def test_alias_collisions_do_not_expand_ambiguous_groups(self):
        self.save('light.bedroom', aliases=['Living Room Lamp 1'])
        self.assertEqual(self.command('Turn on living room lamp')['status'], 'ambiguous')
        self.assertEqual(self.command('Turn on living lamp one')['status'], 'ambiguous')
        self.assertEqual(self.actions, [])

    def test_literal_unnumbered_device_conflicting_with_group_is_ambiguous(self):
        self.save('light.lounge', name='Living Room Lamp')
        self.assertEqual(self.command('Turn on living room lamp')['status'], 'ambiguous')
        self.assertEqual(self.actions, [])

    def test_later_stage_bad_capability_blocks_earlier_actions(self):
        self.assertEqual(self.command('Turn on living room lamp then set Bedroom to 101 percent')['status'], 'unsupported')
        self.assertEqual(self.actions, [])

    def test_unconfirmed_stage_stops_remaining_actions(self):
        with patch.object(self.service.client, 'control', return_value=dict(status='unconfirmed', text='First command was not confirmed.')) as control:
            result = self.command('Turn on living room lamp then turn off bedroom lamp')
        self.assertEqual(control.call_count, 1)
        self.assertEqual(result['status'], 'unconfirmed')
        self.assertIn('Remaining commands were not sent', result['text'])

    def test_network_failure_reports_partial_sequence_without_retry(self):
        with patch.object(self.service.client, 'control', side_effect=[
                dict(status='answered', text='First lamp is on.'), HomeAssistantUnavailable('Connection failed.')]) as control:
            result = self.command('Turn on living room lamp then turn off bedroom lamp')
        self.assertEqual(control.call_count, 2)
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(len(result['results']), 1)
        self.assertIn('earlier actions may have completed', result['text'])

    def test_replay_does_not_repeat_ordered_actions(self):
        self.lamp_states('on')
        body = dict(request_id=uuid.uuid4().hex,
                    text='Turn off living room lamp then turn on living lamp one and two')
        self.assertEqual(self.client.post('/api/commands/text', json=body).status_code, 202)
        for _ in range(200):
            result = self.client.get('/api/commands/text/'+body['request_id']).json()
            if result['reply']['status'] != 'working':
                break
            time.sleep(.01)
        self.assertEqual(result['reply']['status'], 'answered', result)
        self.assertEqual(len(self.actions), 4)
        self.assertEqual(self.client.post('/api/commands/text', json=body).status_code, 202)
        self.assertEqual(len(self.actions), 4)
