#!/usr/bin/env python3
"""Bounded routing tests and a real JVM/JDI smoke test; Android tests are run separately."""
import importlib.util
import json
import os
import shutil
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
import zipfile
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

spec = importlib.util.spec_from_file_location('debugger', Path(__file__).with_name('debugger.py'))
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)


class Routes(unittest.TestCase):
    def setUp(self):
        self.tool_calls = 0
        self.initialized = False
        self.sse = False
        outer = self
        class FakeStudio(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            def log_message(self, *_):
                pass
            def do_POST(self):
                message = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                method = message['method']
                if method != 'initialize' and self.headers.get('Mcp-Session-Id') != 'test-session':
                    self.send_error(400)
                    return
                if method == 'initialize':
                    outer.initialized = False
                    result = {'protocolVersion': '2025-03-26', 'capabilities': {}, 'serverInfo': {'name': 'test', 'version': '1'}}
                elif method == 'notifications/initialized':
                    outer.initialized = True
                    self.send_response(202)
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                elif method == 'tools/list':
                    if not outer.initialized or self.headers.get('MCP-Protocol-Version') != '2025-03-26':
                        self.send_error(400)
                        return
                    result = {'tools': [{'name': name} for name in ['attach_android_debugger', 'set_breakpoint', 'get_debug_session_status', 'wait_for_pause']]}
                else:
                    outer.tool_calls += 1
                    result = {'isError': True, 'content': [{'type': 'text', 'text': 'Ambiguous process selector'}]}
                body = json.dumps({'jsonrpc': '2.0', 'id': message['id'], 'result': result}).encode()
                if outer.sse and method == 'tools/list':
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/event-stream')
                    self.end_headers()
                    self.wfile.write(b'data: {"jsonrpc":"2.0","method":"notice"}\n\ndata: ' + body + b'\n\n')
                    self.wfile.flush()
                    time.sleep(2)
                    self.close_connection = True
                    return
                self.send_response(200)
                self.send_header('mcp-session-id', 'test-session')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), FakeStudio)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = 'http://127.0.0.1:' + str(self.server.server_port) + '/mcp'
        self.temp = tempfile.TemporaryDirectory()
        self.cache = d.private_cache(self.temp.name)
        self.installation = mock.patch.object(d, 'studio_installation', return_value={'present':False})
        self.installation.start()

    def tearDown(self):
        self.installation.stop()
        self.server.shutdown()
        self.server.server_close()
        path = self.cache / 'server.json'
        if path.exists():
            subprocess.run(['python3', str(Path(__file__).with_name('debugger.py')), 'stop', '--cache-dir', str(self.cache)], capture_output=True, timeout=15)
        for process in d.SERVER_CHILDREN:
            process.wait(timeout=5)
        d.SERVER_CHILDREN.clear()
        self.temp.cleanup()

    def test_live_studio_and_business_error_do_not_fallback(self):
        result = d.routed_call('attach_android_debugger', {'process_name': 'ambiguous'}, 'auto', self.url, self.cache)
        self.assertEqual(result['backend'], 'studio')
        self.assertTrue(result['result']['isError'])
        self.assertEqual(self.tool_calls, 1)
        self.assertFalse((self.cache / 'server.json').exists())

    def test_skill_copy_routes_without_old_skill(self):
        copied = Path(self.temp.name) / 'isolated' / 'android-debugger'
        shutil.copytree(Path(__file__).parent.parent, copied, ignore=shutil.ignore_patterns('__pycache__'))
        script = copied / 'scripts/debugger.py'
        self.assertFalse((copied.parent / 'jetbrains-debugger').exists())
        inspected = subprocess.run(['python3', str(script), 'doctor', '--studio-url', self.url, '--cache-dir', str(self.cache)], capture_output=True, text=True, check=True, timeout=12)
        report = json.loads(inspected.stdout)
        self.assertEqual(report['backend'], 'studio')
        self.assertNotIn('originalSkill', report)
        self.assertEqual(Path(report['studioReference']).resolve(), (copied / 'references/studio-android.md').resolve())
        self.assertTrue(Path(report['studioReference']).is_file())
        called = subprocess.run(['python3', str(script), 'call', 'attach_android_debugger', '--studio-url', self.url, '--backend', 'studio', '--args', '{"process_name":"ambiguous"}', '--cache-dir', str(self.cache)], capture_output=True, text=True, check=True, timeout=12)
        self.assertEqual(json.loads(called.stdout)['backend'], 'studio')
        self.assertEqual(self.tool_calls, 1)
        self.assertFalse((self.cache / 'server.json').exists())

    def test_closed_endpoint_selects_standalone(self):
        self.assertFalse(d.studio_probe('http://127.0.0.1:1/mcp')['available'])
        inspected = d.doctor('http://127.0.0.1:1/mcp')
        self.assertFalse(inspected['requiresConfirmation'])
        self.assertEqual(inspected['questions'], [])
        result = d.routed_call('list_debug_sessions', {}, 'auto', 'http://127.0.0.1:1/mcp', self.cache)
        self.assertEqual(result['backend'], 'standalone')
        self.assertFalse(result['result']['isError'])

    def test_detected_studio_requires_upgrade_and_install_decision(self):
        detected = {'present':True,'platformVersion':243,'runtimeMajor':17,'plugin':{'installed':False}}
        with mock.patch.object(d, 'studio_installation', return_value=detected):
            inspected = d.doctor('http://127.0.0.1:1/mcp')
            self.assertEqual(inspected['backend'], 'studio')
            self.assertEqual(inspected['requiredActions'], ['ask_upgrade_studio','ask_install_ide_plugin'])
            with self.assertRaisesRegex(RuntimeError, 'user decision required'):
                d.routed_call('list_debug_sessions', {}, 'auto', 'http://127.0.0.1:1/mcp', self.cache)
        self.assertFalse((self.cache / 'server.json').exists())

    def test_compatible_studio_without_plugin_requires_install_decision(self):
        detected = {'present':True,'platformVersion':262,'runtimeMajor':25,'plugin':{'installed':False}}
        with mock.patch.object(d, 'studio_installation', return_value=detected):
            inspected = d.doctor('http://127.0.0.1:1/mcp')
        self.assertEqual(inspected['requiredActions'], ['ask_install_ide_plugin'])
        self.assertIn('基本算术', inspected['capabilityNote'])

    def test_installed_plugin_offline_requires_start_decision_and_user_can_choose_jdi(self):
        detected = {'present':True,'platformVersion':262,'runtimeMajor':25,'plugin':{'installed':True,'enabled':True}}
        with mock.patch.object(d, 'studio_installation', return_value=detected):
            inspected = d.doctor('http://127.0.0.1:1/mcp')
            self.assertEqual(inspected['requiredActions'], ['ask_start_studio_mcp'])
            selected = d.routed_call('list_debug_sessions', {}, 'standalone', 'http://127.0.0.1:1/mcp', self.cache)
        self.assertEqual(selected['backend'], 'standalone')

    def test_existing_jdi_id_is_not_migrated_to_studio(self):
        result = d.routed_call('get_variables', {'session_id': 'jdi:session:test'}, 'auto', self.url, self.cache)
        self.assertEqual(result['backend'], 'standalone')
        self.assertTrue(result['result']['isError'])
        self.assertEqual(self.tool_calls, 0)

    def test_existing_studio_id_is_not_migrated_to_standalone(self):
        with self.assertRaises(OSError):
            d.routed_call('get_variables', {'session_id': 'studio-owned-id'}, 'auto', 'http://127.0.0.1:1/mcp', self.cache)
        self.assertFalse((self.cache / 'server.json').exists())

    def test_initialized_handshake_and_live_sse(self):
        self.sse = True
        start = time.monotonic()
        self.assertTrue(d.studio_probe(self.url)['available'])
        self.assertLess(time.monotonic() - start, 1.5)
        self.assertTrue(self.initialized)

    def test_explicit_backend_cannot_override_id_and_invalid_url_is_rejected(self):
        for ident, backend in [('studio-id', 'standalone'), ('jdi:session:test', 'studio')]:
            with self.assertRaisesRegex(ValueError, 'ownership'):
                d.routed_call('get_variables', {'session_id': ident}, backend, self.url, self.cache)
        with self.assertRaises(ValueError):
            d.routed_call('list_debug_sessions', {}, 'auto', 'http://example.org:80/mcp', self.cache)
        self.assertFalse((self.cache / 'server.json').exists())

    def test_concurrent_cli_start_has_one_server(self):
        code = 'import sys; sys.path.insert(0, sys.argv[1]); import debugger; print(debugger.ensure_server(debugger.private_cache(sys.argv[2]))["pid"])'
        clients = [subprocess.Popen(['python3', '-c', code, str(Path(__file__).parent), str(self.cache)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(3)]
        results = [process.communicate(timeout=12) for process in clients]
        self.assertTrue(all(process.returncode == 0 for process in clients), results)
        self.assertEqual(len({stdout.strip() for stdout, _ in results}), 1)


class StudioDetection(unittest.TestCase):
    def test_reads_explicit_installation_version_plugin_and_disabled_state(self):
        with tempfile.TemporaryDirectory() as root:
            home = Path(root)
            studio = home / 'Studio.app'
            resources = studio / 'Contents/Resources'
            resources.mkdir(parents=True)
            (resources / 'product-info.json').write_text(json.dumps({'buildNumber':'262.1','dataDirectoryName':'TestStudio'}))
            release = studio / 'Contents/jbr/Contents/Home/release'
            release.parent.mkdir(parents=True)
            release.write_text('JAVA_VERSION="25.0.1"')
            plugins = home / 'plugins'
            library = plugins / 'jetbrains-debugger-mcp-plugin/lib/plugin.jar'
            library.parent.mkdir(parents=True)
            with zipfile.ZipFile(library, 'w') as archive:
                archive.writestr('META-INF/plugin.xml', '<idea-plugin><id>com.github.hechtcarmel.jetbrainsdebuggermcpplugin</id><version>5.5.2</version><idea-version since-build="252"/></idea-plugin>')
            config = home / 'Library/Application Support/Google/TestStudio'
            config.mkdir(parents=True)
            (config / 'disabled_plugins.txt').write_text('com.github.hechtcarmel.jetbrainsdebuggermcpplugin\n')
            with mock.patch.dict(os.environ, {'ANDROID_DEBUGGER_STUDIO_HOME':str(studio),'ANDROID_DEBUGGER_STUDIO_PLUGIN_DIR':str(plugins)}), mock.patch.object(d.Path, 'home', return_value=home), mock.patch.object(d.sys, 'platform', 'darwin'):
                result = d.studio_installation()
            self.assertEqual(result['platformVersion'], 262)
            self.assertEqual(result['runtimeMajor'], 25)
            self.assertTrue(result['plugin']['installed'])
            self.assertFalse(result['plugin']['enabled'])
            self.assertEqual(result['plugin']['sinceBuild'], '252')

    def test_uses_installed_plugin_minimum_platform(self):
        detected = {'present':True,'platformVersion':262,'runtimeMajor':25,'plugin':{'installed':True,'enabled':True,'sinceBuild':'263'}}
        with mock.patch.object(d, 'studio_installation', return_value=detected), mock.patch.object(d, 'studio_probe', return_value={'available':False}):
            inspected = d.doctor(d.DEFAULT_STUDIO)
        self.assertEqual(inspected['requiredActions'], ['ask_upgrade_studio'])


class Cleanup(unittest.TestCase):
    def test_negative_timeout_does_not_write_worker_command(self):
        with tempfile.TemporaryDirectory() as root:
            engine = d.Engine(d.private_cache(root))
            engine.process = mock.Mock()
            with self.assertRaises(ValueError):
                engine.command('wait_for_pause', {'timeout':-21})
            engine.process.stdin.write.assert_not_called()

    def test_stale_server_record_enters_orphan_recovery(self):
        with tempfile.TemporaryDirectory() as root:
            cache = d.private_cache(root)
            (cache / 'server.json').write_text(json.dumps({'pid':1234,'url':'http://127.0.0.1:1/mcp','token':'test'}))
            (cache / 'forward.json').write_text(json.dumps({'owner':'test','pid':1234,'forward':['device','1234']}))
            with mock.patch.object(d, 'process_alive', return_value=False), mock.patch.object(d, 'adb', return_value='') as adb_call:
                d.stop_server(cache)
            adb_call.assert_called_once_with(['-s', 'device', 'forward', '--remove', 'tcp:1234'])
            self.assertFalse((cache / 'server.json').exists())
            self.assertFalse((cache / 'forward.json').exists())
    def test_forward_ownership_survives_failed_cleanup(self):
        with tempfile.TemporaryDirectory() as root:
            engine = d.Engine(d.private_cache(root))
            engine.forward = ('device', '1234')
            engine.forward_path.write_text(json.dumps({'owner':engine.owner, 'pid':os.getpid(), 'forward':engine.forward}))
            with mock.patch.object(d, 'adb', side_effect=RuntimeError('offline')):
                with self.assertRaises(RuntimeError):
                    engine.remove_forward()
            self.assertEqual(engine.forward, ('device', '1234'))
            self.assertTrue(engine.forward_path.exists())
            with mock.patch.object(d, 'adb', return_value=''):
                engine.remove_forward()
            self.assertIsNone(engine.forward)
            self.assertFalse(engine.forward_path.exists())

    def test_idle_engine_does_not_adopt_another_forward(self):
        with tempfile.TemporaryDirectory() as root:
            cache = d.private_cache(root)
            path = cache / 'forward.json'
            path.write_text(json.dumps({'owner':'another', 'pid':os.getpid(), 'forward':['device','1234']}))
            with mock.patch.object(d, 'adb') as adb_call:
                d.Engine(cache).close()
            adb_call.assert_not_called()
            self.assertTrue(path.exists())

    def test_live_unresponsive_server_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as root:
            cache = d.private_cache(root)
            (cache / 'server.json').write_text(json.dumps({'pid':os.getpid(), 'url':'http://127.0.0.1:1/mcp','token':'test'}))
            with mock.patch.object(d.subprocess, 'Popen') as popen:
                with self.assertRaisesRegex(RuntimeError, 'alive but unresponsive'):
                    d.ensure_server(cache)
            popen.assert_not_called()

    def test_orphan_recovery_rejects_live_owner_and_preserves_failed_record(self):
        with tempfile.TemporaryDirectory() as root:
            cache = d.private_cache(root)
            path = cache / 'forward.json'
            path.write_text(json.dumps({'owner':'test','pid':os.getpid(), 'forward':['device','1234']}))
            with self.assertRaisesRegex(RuntimeError, 'still alive'):
                d.recover_forward(cache)
            with mock.patch.object(d, 'process_alive', return_value=False), mock.patch.object(d, 'adb', side_effect=RuntimeError('offline')):
                with self.assertRaises(RuntimeError):
                    d.recover_forward(cache)
            self.assertTrue(path.exists())

    def test_worker_cleanup_failure_still_removes_forward(self):
        with tempfile.TemporaryDirectory() as root:
            engine = d.Engine(d.private_cache(root))
            engine.forward = ('device', '1234')
            engine.process = mock.Mock()
            engine.process.poll.return_value = None
            engine.process.wait.side_effect = OSError('wait failed')
            with mock.patch.object(d, 'adb', return_value='') as adb_call:
                with self.assertRaises(OSError):
                    engine.close()
            adb_call.assert_called_once_with(['-s', 'device', 'forward', '--remove', 'tcp:1234'])


class RealJdi(unittest.TestCase):
    def test_breakpoint_evaluation_write_and_step(self):
        home = d.java_home()
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / 'Fixture.java'
            source.write_text('public class Fixture {\n public static void main(String[] args) throws Exception {\n  int count = 7;\n  count += 1;\n  count += 2;\n  System.out.println(count);\n  Thread.sleep(30000);\n }\n}\n')
            subprocess.run([str(home / 'bin/javac'), '-g', str(source)], check=True, capture_output=True)
            target = subprocess.Popen([str(home / 'bin/java'), '-agentlib:jdwp=transport=dt_socket,server=y,suspend=y,address=127.0.0.1:0', '-cp', str(root), 'Fixture'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            engine = d.Engine(d.private_cache(str(root / 'cache')))
            try:
                port = target.stdout.readline().strip().rsplit(':', 1)[-1].strip()
                self.assertTrue(port.isdigit())
                bp = engine.call('set_breakpoint', {'file_path': str(source), 'line': 5, 'condition': 'count == 8'})
                session = engine.command('attach', {'port': port})['session']['id']
                state = engine.call('wait_for_pause', {'session_id': session, 'timeout': 8})
                self.assertEqual(state['state'], 'paused')
                self.assertEqual(state['currentLocation']['line'], 5)
                self.assertEqual(state['breakpointHit']['breakpointId'], bp['breakpointId'])
                self.assertEqual(engine.call('evaluate_expression', {'expression': 'count * 2'})['result']['value'], '16')
                self.assertEqual(engine.call('evaluate_expression', {'expression': '9007199254740992 == 9007199254740993'})['result']['value'], 'false')
                self.assertEqual(engine.call('evaluate_expression', {'expression': '9007199254740992 < 9007199254740993'})['result']['value'], 'true')
                self.assertEqual(engine.call('get_debug_session_status', {'include_source_context': True})['sourceContext']['currentLine'], 5)
                with self.assertRaisesRegex(RuntimeError, 'Frame index out of range'):
                    engine.call('select_stack_frame', {'frame_index':999})
                self.assertEqual(engine.call('get_debug_session_status', {})['currentLocation']['line'], 5)
                with self.assertRaisesRegex(RuntimeError, 'out of range'):
                    engine.call('set_variable', {'variable_name':'count', 'new_value':'9223372036854775808.0'})
                assigned = engine.call('set_variable', {'variable_name': 'count', 'new_value': '9'})
                self.assertEqual(assigned['newValue'], '9')
                self.assertTrue(assigned['verified'])
                engine.call('remove_breakpoint', {'breakpoint_id': bp['breakpointId']})
                engine.call('step_over', {})
                state = engine.call('wait_for_pause', {'timeout': 8})
                self.assertEqual(state['currentLocation']['line'], 6)
                self.assertEqual(engine.call('evaluate_expression', {'expression': 'count'})['result']['value'], '11')
                with self.assertRaisesRegex(RuntimeError, 'Session not owned'):
                    engine.call('get_variables', {'session_id': 'jdi:session:wrong'})
                with self.assertRaisesRegex(RuntimeError, 'method calls'):
                    engine.call('evaluate_expression', {'expression': 'count.toString()'})
                engine.call('stop_debug_session', {'session_id': session})
                self.assertEqual(engine.call('list_debug_sessions', {})['sessions'], [])
            finally:
                engine.close()
                target.terminate()
                target.communicate(timeout=5)

    def test_multiple_event_threads_resume_and_reconnect(self):
        home = d.java_home()
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / 'Workers.java'
            source.write_text('public class Workers {\n static void work() {\n  int value = 7;\n  value += 1;\n  System.out.println(value);\n }\n public static void main(String[] args) throws Exception {\n  Thread first = new Thread(Workers::work, "first");\n  Thread second = new Thread(Workers::work, "second");\n  first.start(); second.start();\n  first.join(); second.join();\n }\n}\n')
            subprocess.run([str(home / 'bin/javac'), '-g', str(source)], check=True, capture_output=True)
            engine = d.Engine(d.private_cache(str(root / 'cache')))
            targets = []
            try:
                bp = engine.call('set_breakpoint', {'file_path': str(source), 'line': 5, 'suspend_policy': 'thread'})
                for iteration in range(2):
                    target = subprocess.Popen([str(home / 'bin/java'), '-agentlib:jdwp=transport=dt_socket,server=y,suspend=y,address=127.0.0.1:0', '-cp', str(root), 'Workers'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    targets.append(target)
                    port = target.stdout.readline().strip().rsplit(':', 1)[-1].strip()
                    engine.command('attach', {'port': port})
                    state = engine.call('wait_for_pause', {'timeout': 8})
                    self.assertEqual(state['state'], 'paused')
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        threads = engine.call('list_threads', {})['threads']
                        if len([t for t in threads if t['name'] in ('first', 'second') and t['suspended']]) == 2:
                            break
                        time.sleep(0.1)
                    else:
                        self.fail('Both event threads did not suspend')
                    if iteration == 0:
                        # VM dies while requests/event sets exist; the next attach must bind fresh requests.
                        target.terminate()
                        target.communicate(timeout=5)
                    else:
                        engine.call('remove_breakpoint', {'breakpoint_id': bp['breakpointId']})
                        engine.call('resume_execution', {})
                        stdout, stderr = target.communicate(timeout=5)
                        self.assertEqual(target.returncode, 0, stderr)
                        self.assertEqual(stdout.splitlines().count('8'), 2)
                    for _ in range(30):
                        if not engine.call('list_debug_sessions', {})['sessions']:
                            break
                        time.sleep(0.1)
                    self.assertEqual(engine.call('list_debug_sessions', {})['sessions'], [])
            finally:
                engine.close()
                for target in targets:
                    if target.poll() is None:
                        target.terminate()
                    target.communicate(timeout=5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
