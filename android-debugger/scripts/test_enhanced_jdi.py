#!/usr/bin/env python3
"""Real JVM/JDI regression cases for expressions, logs and breakpoint selection."""
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import debugger as d


class ExplicitStandaloneRouting(unittest.TestCase):
    def test_explicit_backend_skips_ide_discovery_even_on_tool_error(self):
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.object(d, 'doctor', side_effect=AssertionError('IDE discovery forbidden')), \
                 mock.patch.object(d, 'studio_probe', side_effect=AssertionError('IDE probe forbidden')), \
                 mock.patch.object(d, 'studio_installation', side_effect=AssertionError('IDE check forbidden')), \
                 mock.patch.object(d, 'ensure_server', return_value={'url': 'http://127.0.0.1:1/mcp', 'token': 'test'}), \
                 mock.patch.object(d, 'rpc', return_value={'result': {'isError': True}}) as rpc:
                result = d.routed_call('evaluate_expression', {'expression': 'count = 9'}, 'standalone', d.DEFAULT_STUDIO, d.private_cache(root))
                self.assertEqual(result['backend'], 'standalone')
                self.assertTrue(result['result']['isError'])
                self.assertEqual(rpc.call_args.args[0], 'http://127.0.0.1:1/mcp')


class EnhancedExpressions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='jdi-enhanced-')
        root = Path(self.temp.name)
        self.source = root / 'Fixture.java'
        self.source.write_text(getattr(self, 'fixture_source', '''public class Fixture {
 static class Box { int count=4; String text="old"; Box next=null; final int fixed=3; }
 public static void main(String[] args) throws Exception {
  Box box=new Box();
  int count=7;
  boolean ready=true;
  String text="old";
  int[] values={10,20};
  count+=1;
  count+=2;
  System.out.println(count);
  Thread.sleep(30000);
 }
}
'''))
        self.home = d.java_home()
        subprocess.run([str(self.home / 'bin/javac'), getattr(self, 'debug_flag', '-g'), str(self.source)], check=True, capture_output=True)
        self.target = subprocess.Popen([str(self.home / 'bin/java'), '-agentlib:jdwp=transport=dt_socket,server=y,suspend=y,address=127.0.0.1:0',
                                        '-cp', str(root), 'Fixture'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.port = self.target.stdout.readline().strip().rsplit(':', 1)[-1].strip()
        self.engine = d.Engine(d.private_cache(str(root / 'cache')))
        self.bp = self.engine.call('set_breakpoint', {'file_path': str(self.source), 'line': 9})
        self.session = self.engine.command('attach', {'port': self.port})['session']['id']
        self.assertEqual(self.engine.call('wait_for_pause', {'timeout': 8})['currentLocation']['line'], 9)

    def tearDown(self):
        self.engine.close()
        self.target.terminate()
        self.target.communicate(timeout=5)
        self.temp.cleanup()

    def value(self, expression, **args):
        return self.engine.call('evaluate_expression', {'expression': expression, **args})['result']['value']

    def test_assignment_default_and_lvalues(self):
        self.assertEqual(self.value('count = 9'), '9')
        self.assertEqual(self.value('count += 2'), '11')
        self.assertEqual(self.value('count++'), '11')
        self.assertEqual(self.value('++count'), '13')
        self.assertEqual(self.value('box.count = 6'), '6')
        self.assertEqual(self.value('values[1] += 3'), '23')
        self.assertEqual(self.value('values[1]'), '23')
        self.assertEqual(self.engine.call('set_variable', {'variable_name': 'box.count', 'new_value': '8'})['newValue'], '8')
        self.assertEqual(self.engine.call('set_variable', {'variable_name': 'values[0]', 'new_value': '12'})['newValue'], '12')

    def test_read_only_and_type_errors_leave_values_unchanged(self):
        for expression in ('count = 9', 'false && (++count > 0)'):
            with self.assertRaises(RuntimeError):
                self.value(expression, read_only=True)
        self.assertEqual(self.value('count'), '7')
        for expression in ('count = false', 'count = 2147483648', 'count = 1.5', 'count = null',
                           'ready = 1', 'box.fixed = 4', 'values[99] = 2', 'values.length = 1', 'count = 9 trailing'):
            with self.assertRaises(RuntimeError, msg=expression):
                self.value(expression)
        self.assertEqual(self.value('count'), '7')

    def test_common_syntax_literals_and_short_circuit(self):
        examples = {'false && unknown': 'false', 'true || unknown': 'true',
                    'ready ? 3 : unknown': '3', 'box.next?.count ?: 9': '9',
                    'text + count': 'old7', 'values[0] + values.length': '12',
                    '0x10 + 0b10 + 1_000L': '1018', '1e2 + 0.5': '100.5',
                    "'A'": 'A', '8 >> 1': '4', '5 & 3': '1',
                    '9007199254740992 < 9007199254740993': 'true'}
        for expression, expected in examples.items():
            with self.subTest(expression=expression):
                self.assertEqual(self.value(expression), expected)
        with self.assertRaises(RuntimeError):
            self.value('box.toString()')

    def test_filtered_wait_preserves_or_resumes_unmatched_explicitly(self):
        target = self.engine.call('set_breakpoint', {'file_path': str(self.source), 'line': 10})
        state = self.engine.call('wait_for_pause', {'timeout': 2, 'breakpoint_ids': [target['breakpointId']]})
        self.assertEqual(state['waitResult'], 'non_target_pause')
        self.assertEqual(state['currentLocation']['line'], 9)
        state = self.engine.call('wait_for_pause', {'timeout': 8, 'breakpoint_ids': [target['breakpointId']], 'resume_unmatched': True})
        self.assertEqual(state['breakpointHit']['breakpointId'], target['breakpointId'])
        self.assertEqual(state['currentLocation']['line'], 10)

    def test_logpoint_readonly_template_and_non_stopping(self):
        self.engine.call('remove_breakpoint', {'breakpoint_id': self.bp['breakpointId']})
        bp = self.engine.call('set_breakpoint', {'file_path': str(self.source), 'line': 10,
                                               'log_message': 'count={count}, next={count + 1}',
                                               'suspend_policy': 'none', 'temporary': True,
                                               'condition': 'count >= 8 && ready'})
        self.engine.call('resume_execution', {})
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            output = self.engine.call('get_console_output', {'lines': 50})['output']
            if 'count=8, next=9' in output:
                break
            time.sleep(0.05)
        self.assertIn('count=8, next=9', output)
        self.assertEqual(self.engine.call('get_debug_session_status', {})['state'], 'running')
        self.assertNotIn(bp['breakpointId'], [b['breakpointId'] for b in self.engine.call('list_breakpoints', {})['breakpoints']])

    def test_condition_error_is_reported_without_writing(self):
        self.engine.call('remove_breakpoint', {'breakpoint_id': self.bp['breakpointId']})
        bp = self.engine.call('set_breakpoint', {'file_path': str(self.source), 'line': 10,
                                               'condition': '(count = 99) > 0'})
        self.engine.call('resume_execution', {})
        state = self.engine.call('wait_for_pause', {'timeout': 8, 'breakpoint_ids': [bp['breakpointId']]})
        self.assertEqual(state['pausedReason'], 'condition_error')
        self.assertEqual(self.value('count'), '8')
        state = self.engine.call('wait_for_pause', {'timeout': 1, 'breakpoint_ids': [self.bp['breakpointId']], 'resume_unmatched': True})
        self.assertEqual(state['waitResult'], 'non_target_pause')
        self.assertEqual(self.value('count'), '8')

    def test_log_error_does_not_resume_or_write(self):
        self.engine.call('remove_breakpoint', {'breakpoint_id': self.bp['breakpointId']})
        bp = self.engine.call('set_breakpoint', {'file_path': str(self.source), 'line': 10,
                                               'log_message': 'bad={count++}', 'suspend_policy': 'none'})
        self.engine.call('resume_execution', {})
        state = self.engine.call('wait_for_pause', {'timeout': 8})
        self.assertEqual(state['pausedReason'], 'log_error')
        self.assertEqual(state['breakpointHit']['breakpointId'], bp['breakpointId'])
        self.assertEqual(self.value('count'), '8')

    def test_expansion_selection_pagination_and_step_protection(self):
        variables = self.engine.call('get_variables', {'expand_depth': 2, 'max_children': 1})['variables']
        box = next(item for item in variables if item['name'] == 'box')
        self.assertEqual(len(box['children']), 1)
        self.assertTrue(box['childrenTruncated'])
        values = next(item for item in variables if item['name'] == 'values')
        self.assertEqual(values['children'][0]['value'], '10')
        threads = self.engine.call('list_threads', {})['threads']
        main = next(t for t in threads if t['name'] == 'main')
        selected = self.engine.call('select_thread', {'thread_id': str(main['id'])})
        self.assertEqual(selected['pausedReason'], 'thread_selected')
        self.assertIsNone(selected['breakpointHit'])
        state = self.engine.call('wait_for_pause', {'timeout': 1, 'breakpoint_ids': [self.bp['breakpointId']], 'resume_unmatched': True})
        self.assertEqual(state['waitResult'], 'non_target_pause')
        page = self.engine.call('get_console_output', {'lines': 1, 'offset': 0, 'max_chars': 5})
        self.assertEqual(len(page['output']), 5)
        self.assertTrue(page['truncated'])
        self.assertEqual(page['nextOffset'], 1)
        self.engine.call('remove_breakpoint', {'breakpoint_id': self.bp['breakpointId']})
        self.engine.call('step_over', {})
        state = self.engine.call('wait_for_pause', {'timeout': 8, 'breakpoint_ids': [self.bp['breakpointId']], 'resume_unmatched': True})
        self.assertEqual(state['pausedReason'], 'step')
        self.assertEqual(state['waitResult'], 'non_target_pause')

    def test_set_variable_type_validation_and_schema(self):
        for name, value in [('count', 'false'), ('ready', '1'), ('values[0]', '1.2'), ('box.fixed', '9')]:
            with self.assertRaises(RuntimeError):
                self.engine.call('set_variable', {'variable_name': name, 'new_value': value})
        self.assertEqual(self.value('count'), '7')
        self.assertEqual(self.value('ready'), 'true')
        self.assertEqual(self.value('values[0]'), '10')
        for ids in [[], ['bad\nid'], [1], 'id']:
            with self.assertRaises(ValueError):
                self.engine.call('wait_for_pause', {'timeout': 1, 'breakpoint_ids': ids})


class ExpansionBudget(unittest.TestCase):
    fixture_source = '''public class Fixture {
 public static void main(String[] args) throws Exception {
  int[][] wide=new int[10][100];
  int count=7;
  int[] tail={3,4};
  Object missing=null;
  boolean ready=true;
  String text="tail";
  count+=1;
  Thread.sleep(30000);
 }
}
'''
    setUp = EnhancedExpressions.setUp
    tearDown = EnhancedExpressions.tearDown

    def test_wide_first_root_never_hides_later_locals(self):
        before = self.engine.call('get_variables', {'expand_depth': 0})
        expanded = self.engine.call('get_variables', {'expand_depth': 2, 'max_children': 100})
        self.assertEqual([v['name'] for v in expanded['variables']], [v['name'] for v in before['variables']])
        count = next(v for v in expanded['variables'] if v['name'] == 'count')
        self.assertEqual(count['value'], '7')
        self.assertTrue(expanded['variablesComplete'])
        self.assertTrue(expanded['expansionTruncated'])
        self.assertIn('node_budget', expanded['expansionTruncationReasons'])
        self.assertLessEqual(expanded['expandedNodeCount'], 500)
        tail = next(v for v in expanded['variables'] if v['name'] == 'tail')
        self.assertTrue(tail['childrenTruncated'])
        self.assertIn('node_budget', tail['truncationReasons'])

    def test_depth_and_child_limits_are_explicit(self):
        depth = self.engine.call('get_variables', {'expand_depth': 1, 'max_children': 100})
        self.assertIn('max_depth', depth['expansionTruncationReasons'])
        child = self.engine.call('get_variables', {'expand_depth': 2, 'max_children': 1})
        self.assertIn('max_children', child['expansionTruncationReasons'])
        self.assertTrue(child['variablesComplete'])

    def test_plain_locals_do_not_consume_child_budget(self):
        plain = self.engine.call('get_variables', {'expand_depth': 0})
        self.assertFalse(plain['expansionTruncated'])
        self.assertEqual(plain['expandedNodeCount'], 0)
        self.assertTrue(plain['variablesComplete'])
        self.assertEqual(plain['expansionTruncationReasons'], [])


class MissingLocalInformation(unittest.TestCase):
    fixture_source = ExpansionBudget.fixture_source
    debug_flag = '-g:lines'
    setUp = EnhancedExpressions.setUp
    tearDown = EnhancedExpressions.tearDown

    def test_missing_symbols_are_not_reported_as_complete_locals(self):
        result = self.engine.call('get_variables', {'expand_depth': 2})
        self.assertFalse(result['variablesComplete'])
        self.assertFalse(result['localInformationAvailable'])
        self.assertEqual(result['variables'], [])
        self.assertFalse(result['expansionTruncated'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
