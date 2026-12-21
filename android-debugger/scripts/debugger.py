#!/usr/bin/env python3
"""Route Android debugging to the existing IDE MCP or an isolated JDK JDI service."""
import argparse
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import secrets
import signal
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = Path(__file__).resolve().parent
DEFAULT_STUDIO = 'http://127.0.0.1:29191/debugger-mcp/streamable-http'
MCP_SESSIONS = {}
MCP_PROTOCOLS = {}
SERVER_CHILDREN = []
UNSUPPORTED = {'jump_to_line', 'list_run_configurations', 'execute_run_configuration',
               'start_debug_session', 'list_run_sessions', 'get_run_console_output', 'stop_run_session'}
FIELDS = {
    'attach_android_debugger': ('', 'process_id process_name device_serial debugger_id'),
    'set_breakpoint': ('file_path line', 'condition suspend_policy enabled temporary class_name log_message'),
    'remove_breakpoint': ('breakpoint_id', ''),
    'list_breakpoints': ('', ''), 'list_android_processes': ('', 'device_serial'),
    'list_debug_sessions': ('', ''), 'stop_debug_session': ('', ''),
    'get_debug_session_status': ('', 'include_variables include_source_context max_stack_frames'),
    'get_console_output': ('', 'lines offset max_chars'), 'pause_execution': ('', ''), 'resume_execution': ('', ''),
    'wait_for_pause': ('timeout', 'breakpoint_ids resume_unmatched'), 'step_over': ('', ''), 'step_into': ('', ''), 'step_out': ('', ''),
    'get_stack_trace': ('', 'max_frames'), 'list_threads': ('', ''),
    'select_stack_frame': ('frame_index', ''), 'select_thread': ('thread_id', ''), 'get_variables': ('', 'frame_index expand_depth max_children'),
    'get_source_context': ('', 'file_path line lines_before lines_after'),
    'evaluate_expression': ('expression', 'frame_index read_only'), 'set_variable': ('variable_name new_value', ''),
    'run_to_line': ('file_path line', 'class_name'),
}


def tools_catalog():
    """Expose the same core tool names while keeping unsupported IDE features explicit."""
    integer = {'process_id', 'line', 'timeout', 'frame_index', 'max_frames', 'max_stack_frames', 'lines', 'lines_before', 'lines_after', 'offset', 'max_chars', 'expand_depth', 'max_children'}
    boolean = {'enabled', 'temporary', 'include_variables', 'include_source_context', 'read_only', 'resume_unmatched'}
    result = []
    for name, (required, optional) in FIELDS.items():
        properties = {key: {'type': 'integer' if key in integer else 'boolean' if key in boolean else 'string'}
                      for key in ('project_path session_id ' + required + ' ' + optional).split()}
        if 'breakpoint_ids' in properties:
            properties['breakpoint_ids'] = {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 64}
        result.append({'name': name, 'description': 'Standalone Android JDI ' + name,
                       'inputSchema': {'type': 'object', 'properties': properties, 'required': required.split(), 'additionalProperties': False}})
    return result


def java_home():
    """Select a standalone JDK; never locate Java by opening or depending on Studio."""
    for key in ('ANDROID_DEBUGGER_JAVA_HOME', 'JAVA_HOME'):
        path = os.environ.get(key)
        if path and (Path(path) / 'bin/javac').is_file():
            return Path(path)
    if sys.platform == 'darwin':
        result = subprocess.run(['/usr/libexec/java_home'], capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            return Path(result.stdout.strip())
    compiler = shutil.which('javac')
    if compiler:
        return Path(compiler).resolve().parent.parent
    raise RuntimeError('Standalone JDK 17+ is required; set ANDROID_DEBUGGER_JAVA_HOME')


def validate_url(url):
    """Reject invalid or non-local endpoints before probing or routing."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost', '::1') or parsed.username or parsed.password or not parsed.port:
        raise ValueError('Only loopback MCP endpoints are accepted')


def rpc(url, payload, token=None, timeout=3):
    """Complete MCP initialization and read SSE by request ID without waiting for EOF."""
    validate_url(url)
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    elif payload.get('method') != 'initialize':
        if url not in MCP_PROTOCOLS:
            initialized = rpc(url, {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
                'protocolVersion': '2024-11-05', 'capabilities': {}, 'clientInfo': {'name': 'android-debugger-router', 'version': '1.0'}}}, timeout=timeout)
            if 'error' in initialized:
                return initialized
        if url in MCP_SESSIONS:
            headers['Mcp-Session-Id'] = MCP_SESSIONS[url]
        headers['MCP-Protocol-Version'] = MCP_PROTOCOLS[url]
    request = urllib.request.Request(url, json.dumps(payload).encode(), headers, method='POST')
    with urllib.request.urlopen(request, timeout=timeout) as response:
        session = response.headers.get('mcp-session-id')
        if session:
            MCP_SESSIONS[url] = session
        if response.headers.get_content_type() == 'text/event-stream':
            deadline, size, data = time.monotonic() + timeout, 0, []
            while time.monotonic() < deadline:
                line = response.readline(1_000_001)
                size += len(line)
                if size > 4_000_000:
                    raise RuntimeError('MCP SSE response exceeds size limit')
                if not line:
                    break
                line = line.decode().rstrip('\r\n')
                if line.startswith('data:'):
                    data.append(line[5:].lstrip())
                elif not line and data:
                    event = json.loads('\n'.join(data))
                    data = []
                    if event.get('id') == payload.get('id'):
                        result = event
                        break
            else:
                raise RuntimeError('MCP SSE response timed out')
            if 'result' not in locals():
                raise RuntimeError('MCP SSE response has no matching request ID')
        else:
            body = response.read(4_000_001)
            if len(body) > 4_000_000:
                raise RuntimeError('MCP response exceeds size limit')
            result = json.loads(body) if body.strip() else {}
    if payload.get('method') == 'initialize' and 'result' in result:
        MCP_PROTOCOLS[url] = result['result']['protocolVersion']
        rpc(url, {'jsonrpc': '2.0', 'method': 'notifications/initialized'}, token, timeout)
    return result


def studio_probe(url):
    """Probe initialized tool discovery twice on transport failure, without launching any IDE."""
    validate_url(url)
    last = None
    for attempt in range(2):
        try:
            init = rpc(url, {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
                'protocolVersion': '2024-11-05', 'capabilities': {}, 'clientInfo': {'name': 'android-debugger-router', 'version': '1.0'}}})
            if 'error' in init:
                return {'available': False, 'reason': 'MCP initialization rejected', 'error': init['error']}
            response = rpc(url, {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}})
            names = {tool['name'] for tool in response.get('result', {}).get('tools', [])}
            expected = {'attach_android_debugger', 'set_breakpoint', 'get_debug_session_status', 'wait_for_pause'}
            return {'available': expected <= names, 'reason': 'debugger tool catalog ready' if expected <= names else 'endpoint lacks debugger tools', 'toolCount': len(names)}
        except (OSError, ValueError, RuntimeError) as error:
            last = type(error).__name__ + ': ' + str(error)
            if attempt == 0:
                time.sleep(0.15)
    return {'available': False, 'reason': last}


def studio_installation():
    """Inspect standard IDE installations and plugin metadata without starting the IDE."""
    explicit = os.environ.get('ANDROID_DEBUGGER_STUDIO_HOME')
    home = Path.home()
    candidates = [Path(explicit).expanduser()] if explicit else []
    if sys.platform == 'darwin':
        candidates += list(Path('/Applications').glob('Android Studio*.app')) + list((home / 'Applications').glob('Android Studio*.app'))
    elif sys.platform == 'win32':
        candidates += [Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Android/Android Studio',
                       Path(os.environ.get('LOCALAPPDATA', str(home))) / 'Programs/Android Studio']
    else:
        candidates += [Path('/opt/android-studio'), Path('/usr/local/android-studio'), home / 'android-studio']
    launcher = shutil.which('studio') or shutil.which('studio64') or shutil.which('android-studio')
    if launcher:
        candidates.append(Path(launcher).resolve().parent.parent)
    found = []
    for base in dict.fromkeys(candidates):
        info_path = next((p for p in [base / 'Contents/Resources/product-info.json', base / 'product-info.json'] if p.is_file()), None)
        if not info_path and not any((base / p).is_file() for p in ['Contents/MacOS/studio', 'bin/studio.sh', 'bin/studio64.exe']):
            continue
        try:
            info = json.loads(info_path.read_text()) if info_path else {}
        except (OSError, ValueError):
            info = {}
        build = str(info.get('buildNumber', ''))
        match = re.match(r'(?:AI-)?(\d{3})(?:\.|$)', build)
        found.append((base, info, int(match[1]) if match else None))
    if not found:
        return {'present': False, 'detectionScope': 'standard locations, PATH and ANDROID_DEBUGGER_STUDIO_HOME'}
    base, info, platform = found[0] if explicit and found[0][0] == Path(explicit).expanduser() else max(found, key=lambda item: item[2] or 0)
    data_name = info.get('dataDirectoryName')
    roots, disabled = [], set()
    if os.environ.get('ANDROID_DEBUGGER_STUDIO_PLUGIN_DIR'):
        roots.append(Path(os.environ['ANDROID_DEBUGGER_STUDIO_PLUGIN_DIR']).expanduser())
    if data_name:
        if sys.platform == 'darwin':
            config = home / 'Library/Application Support/Google' / data_name
            roots.append(config / 'plugins')
        elif sys.platform == 'win32':
            config = Path(os.environ.get('APPDATA', str(home))) / 'Google' / data_name
            roots.append(config / 'plugins')
        else:
            config = Path(os.environ.get('XDG_CONFIG_HOME', str(home / '.config'))) / 'Google' / data_name
            roots.append(Path(os.environ.get('XDG_DATA_HOME', str(home / '.local/share'))) / 'Google' / data_name / 'plugins')
        disabled_path = config / 'disabled_plugins.txt'
        if disabled_path.is_file():
            disabled = set(disabled_path.read_text().splitlines())
    plugin = {'installed': False, 'enabled': False}
    for root in roots:
        for jar in root.glob('*debugger*/lib/*.jar'):
            try:
                with zipfile.ZipFile(jar) as archive:
                    metadata = ET.fromstring(archive.read('META-INF/plugin.xml'))
                ident = metadata.findtext('id')
                if ident == 'com.github.hechtcarmel.jetbrainsdebuggermcpplugin':
                    required = metadata.find('idea-version')
                    plugin = {'installed': True, 'enabled': ident not in disabled,
                              'version': metadata.findtext('version'), 'path': str(jar),
                              'sinceBuild': required.get('since-build') if required is not None else None}
            except (OSError, ValueError, KeyError, zipfile.BadZipFile, ET.ParseError):
                continue
    runtime = None
    for release in [base / 'Contents/jbr/Contents/Home/release', base / 'jbr/release']:
        if release.is_file():
            match = re.search(r'JAVA_VERSION="(\d+)', release.read_text())
            if match:
                runtime = int(match[1])
                break
    return {'present': True, 'path': str(base), 'build': info.get('buildNumber'),
            'platformVersion': platform, 'runtimeMajor': runtime, 'plugin': plugin,
            'detectionScope': 'standard locations, PATH and explicit environment paths'}


def doctor(url):
    """Prefer a detected Studio and report required user decisions before fallback."""
    probe = studio_probe(url)
    installation = studio_installation()
    present = installation['present'] or probe['available']
    actions = []
    if installation['present']:
        platform, runtime = installation.get('platformVersion'), installation.get('runtimeMajor')
        plugin = installation.get('plugin', {})
        minimum = re.match(r'(\d{3})', str(plugin.get('sinceBuild', '')))
        minimum = max(252, int(minimum[1])) if minimum else 252
        if (platform is not None and platform < minimum) or (runtime is not None and runtime < 21):
            actions.append('ask_upgrade_studio')
        elif platform is None and not probe['available']:
            actions.append('ask_check_studio_version')
        if not probe['available']:
            if not plugin.get('installed'):
                actions.append('ask_install_ide_plugin')
            elif not plugin.get('enabled'):
                actions.append('ask_enable_ide_plugin')
            elif not actions:
                actions.append('ask_start_studio_mcp')
    try:
        home = java_home()
        version = subprocess.run([str(home / 'bin/java'), '-version'], capture_output=True, text=True, timeout=5)
        jdk = version.returncode == 0 and (home / 'bin/javac').is_file()
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        home, jdk = None, False
    note = 'Studio 提供更完整的 Java/Kotlin 表达式、方法调用与运行配置（受后端和安全设置限制）；独立 JDI 支持局部变量/字段/数组读写、默认表达式赋值与常用受限语法，不支持任意 Kotlin 代码或方法调用。'
    prompts = {
        'ask_upgrade_studio': '检测到 Studio 版本或 IDE 运行时不满足要求，是否升级兼容版本，还是使用独立 JDI？',
        'ask_check_studio_version': '检测到 Studio，但无法确认 Build，是否核对版本并准备 Studio 调试，还是使用独立 JDI？',
        'ask_install_ide_plugin': '检测到 Studio，但没有发现 Debugger MCP Server 插件，是否安装，还是使用独立 JDI？',
        'ask_enable_ide_plugin': 'Debugger MCP Server 插件已安装但被禁用，是否启用，还是使用独立 JDI？',
        'ask_start_studio_mcp': 'Studio 和插件已就绪但 MCP 服务不可用，是否启动/启用服务，还是使用独立 JDI？',
    }
    return {'backend': 'studio' if present else 'standalone', 'studio': probe,
            'studioInstallation': installation, 'requiresConfirmation': bool(actions),
            'requiredActions': actions, 'questions': [prompts[action] for action in actions],
            'nextAction': actions[0] if actions else 'use_studio' if present else 'use_standalone',
            'capabilityNote': note, 'studioSetupReference': str(HERE.parent / 'references/studio-setup.md'),
            'studioSetupScript': str(HERE / 'setup_studio.py'),
            'studioSetupAction': {
                'ask_upgrade_studio': 'studio-upgrade',
                'ask_install_ide_plugin': 'plugin-install',
                'ask_enable_ide_plugin': 'plugin-enable',
                'ask_start_studio_mcp': 'studio-start',
            }.get(actions[0]) if actions else None,
            'jdkAvailable': jdk, 'javaHome': str(home) if home else None, 'adbAvailable': bool(shutil.which('adb')),
            'studioReference': str(HERE.parent / 'references/studio-android.md')}


def adb(arguments, timeout=8):
    result = subprocess.run(['adb', *arguments], capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError('ADB failed: ' + result.stderr.strip())
    return result.stdout.strip()


def android_processes(serial=None):
    """Read only debuggable processes; bound the otherwise streaming adb jdwp command."""
    devices = [line.split()[0] for line in adb(['devices']).splitlines()[1:] if len(line.split()) == 2 and line.split()[1] == 'device']
    if serial:
        devices = [device for device in devices if device == serial]
        if not devices:
            raise RuntimeError('Requested device is not connected')
    processes = []
    for device in devices:
        try:
            jdwp = subprocess.run(['adb', '-s', device, 'jdwp'], capture_output=True, timeout=0.8)
            output = jdwp.stdout
        except subprocess.TimeoutExpired as error:
            output = error.stdout or b''
        pids = {int(line) for line in output.decode().splitlines() if line.isdigit()}
        for line in adb(['-s', device, 'shell', 'ps', '-A', '-o', 'PID,NAME']).splitlines()[1:]:
            fields = line.split()
            if len(fields) == 2 and fields[0].isdigit() and int(fields[0]) in pids:
                processes.append({'deviceSerial': device, 'processId': int(fields[0]), 'processName': fields[1]})
    return {'processes': processes}


class Engine:
    """Keep one persistent JDI worker and remove only forwards created by this instance."""
    def __init__(self, cache):
        self.cache = cache
        self.process = None
        self.outputs = queue.Queue()
        self.lock = threading.Lock()
        self.owner = secrets.token_hex(16)
        self.engine_lock = None
        self.forward_path = cache / 'forward.json'
        self.forward = None

    def start(self):
        """Compile/start our JDI worker while holding exclusive cache ownership."""
        if self.process and self.process.poll() is None:
            return
        if self.engine_lock is None:
            self.engine_lock = open(self.cache / 'engine.lock', 'a')
            try:
                fcntl.flock(self.engine_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                self.engine_lock.close()
                self.engine_lock = None
                raise RuntimeError('Another standalone engine owns this cache')
        if self.forward is None and self.forward_path.exists():
            raise RuntimeError('Unreleased owned forward exists; recover it with stop before attaching')
        home = java_home()
        sources = [HERE / 'JdiDebugger.java', HERE / 'JdiExpression.java', HERE / 'JdiParser.java']
        digest = hashlib.sha256(b''.join(path.read_bytes() for path in sources) + str(home).encode()).hexdigest()
        build = self.cache / ('classes-' + digest[:16])
        if not (build / 'JdiDebugger.class').exists():
            build.mkdir(parents=True, exist_ok=True)
            result = subprocess.run([str(home / 'bin/javac'), '--add-modules', 'jdk.jdi', '-d', str(build), *map(str, sources)], capture_output=True, text=True, timeout=45)
            (self.cache / 'compile.log').write_text(result.stdout + result.stderr)
            if result.returncode:
                raise RuntimeError('JDI compilation failed; read ' + str(self.cache / 'compile.log'))
        log = open(self.cache / 'jdi.log', 'a')
        self.process = subprocess.Popen([str(home / 'bin/java'), '--add-modules', 'jdk.jdi', '-cp', str(build), 'JdiDebugger'],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True, bufsize=1)
        log.close()
        process = self.process
        self.outputs = queue.Queue()
        outputs = self.outputs
        def read():
            for line in process.stdout:
                outputs.put(line)
            outputs.put(None)
        threading.Thread(target=read, daemon=True).start()

    def command(self, name, args):
        """Send one validated command and consume exactly its serialized response."""
        if 'timeout' in args and (type(args['timeout']) is not int or not 1 <= args['timeout'] <= 60):
            raise ValueError('timeout must be an integer between 1 and 60 seconds')
        self.start()
        fields = [name]
        for key, value in args.items():
            if key == 'breakpoint_ids':
                if not isinstance(value, list) or not 1 <= len(value) <= 64 or any(not isinstance(item, str) or not item or '\n' in item or '\r' in item for item in value):
                    raise ValueError('breakpoint_ids must contain 1..64 nonempty single-line strings')
                value = '\n'.join(value)
            if isinstance(value, (dict, list)):
                raise ValueError('Standalone tool does not accept structured parameter ' + key)
            fields.extend([key, base64.b64encode(str(value).lower().encode() if isinstance(value, bool) else str(value).encode()).decode()])
        self.process.stdin.write('\t'.join(fields) + '\n')
        self.process.stdin.flush()
        try:
            output = self.outputs.get(timeout=min(int(args.get('timeout', 10)), 60) + 20)
        except queue.Empty:
            # Preserve our worker stack before detaching, so a transport stall can be diagnosed.
            stack_tool = java_home() / 'bin/jstack'
            if stack_tool.is_file():
                try:
                    stack = subprocess.run([str(stack_tool), str(self.process.pid)], capture_output=True, text=True, timeout=5)
                    (self.cache / 'timeout-stack.log').write_text(stack.stdout + stack.stderr)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            self.close()
            raise RuntimeError('JDI worker timed out; worker detached to prevent ambiguous replay')
        if output is None:
            self.remove_forward()
            raise RuntimeError('JDI worker exited; inspect jdi.log')
        envelope = json.loads(output)
        if not envelope['ok']:
            raise RuntimeError(envelope['error'])
        return envelope['result']

    def call(self, name, args):
        """Validate tool parameters, create owned forwards, and dispatch JDI calls."""
        with self.lock:
            if name in UNSUPPORTED:
                raise NotImplementedError('Standalone backend does not implement ' + name)
            if name not in FIELDS:
                raise ValueError('Unknown tool ' + name)
            schema = next(tool['inputSchema'] for tool in tools_catalog() if tool['name'] == name)
            missing = [key for key in schema['required'] if key not in args]
            if missing:
                raise ValueError('Missing parameters: ' + ', '.join(missing))
            unknown = set(args) - set(schema['properties'])
            if unknown:
                raise ValueError('Unsupported parameters: ' + ', '.join(sorted(unknown)))
            for key, value in args.items():
                kind = schema['properties'][key]['type']
                if (kind == 'integer' and type(value) is not int) or (kind == 'boolean' and type(value) is not bool) or (kind == 'string' and not isinstance(value, str)):
                    raise ValueError('Invalid parameter type: ' + key)
                if kind == 'array' and (not isinstance(value, list) or not 1 <= len(value) <= 64 or any(not isinstance(item, str) or not item or '\n' in item or '\r' in item for item in value)):
                    raise ValueError('Invalid parameter type: ' + key)
            if name == 'list_android_processes':
                return android_processes(args.get('device_serial'))
            if name == 'attach_android_debugger':
                if self.forward:
                    raise RuntimeError('An owned session already exists; stop it before attaching')
                if args.get('debugger_id', 'Java') != 'Java':
                    raise ValueError('Standalone supports only Java/Kotlin JDWP')
                choices = android_processes(args.get('device_serial'))['processes']
                choices = [p for p in choices if ('process_id' not in args or p['processId'] == args['process_id']) and ('process_name' not in args or p['processName'] == args['process_name'])]
                if not args.get('process_id') and not args.get('process_name'):
                    raise ValueError('Provide process_id or process_name')
                if len(choices) != 1:
                    raise ValueError('Process selector must match one debuggable process: ' + json.dumps(choices))
                target = choices[0]
                serial = target['deviceSerial']
                self.start()
                port = adb(['-s', serial, 'forward', 'tcp:0', 'jdwp:' + str(target['processId'])])
                self.forward = (serial, port)
                self.forward_path.write_text(json.dumps({'owner': self.owner, 'pid': os.getpid(), 'forward': self.forward}))
                os.chmod(self.forward_path, 0o600)
                try:
                    result = self.command('attach', {'port': port, 'process_id': target['processId']})
                    result['process'] = target
                    return result
                except Exception:
                    self.remove_forward()
                    raise
            result = self.command(name, args)
            if name == 'stop_debug_session' or (name == 'list_debug_sessions' and not result.get('sessions')):
                self.remove_forward()
            return result

    def remove_forward(self):
        """Delete only our forward, preserving its record when ADB cleanup fails."""
        if self.forward:
            if self.forward_path.exists() and json.loads(self.forward_path.read_text()).get('owner') != self.owner:
                raise RuntimeError('Forward ownership changed; refusing cleanup')
            serial, port = self.forward
            try:
                adb(['-s', serial, 'forward', '--remove', 'tcp:' + port])
            except (OSError, RuntimeError, subprocess.TimeoutExpired):
                print('[android-debugger] owned forward cleanup failed', file=sys.stderr)
                raise
            self.forward = None
            self.forward_path.unlink(missing_ok=True)

    def close(self):
        """Release the worker, streams, forward and cache lock even after failures."""
        try:
            if self.process and self.process.poll() is None:
                self.process.stdin.close()
                try:
                    self.process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    self.process.terminate()
                    self.process.wait(timeout=4)
        finally:
            try:
                if self.process:
                    self.process.stdout.close()
                    if not self.process.stdin.closed:
                        self.process.stdin.close()
            finally:
                try:
                    self.remove_forward()
                finally:
                    if self.engine_lock:
                        self.engine_lock.close()
                        self.engine_lock = None


def dispatch(engine, message):
    """Implement MCP JSON-RPC. Tool errors stay tool errors and never trigger routing fallback."""
    ident = message.get('id')
    method = message.get('method')
    if ident is None:
        return None
    try:
        if method == 'initialize':
            result = {'protocolVersion': '2024-11-05', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 'android-debugger-jdi', 'version': '1.1.2'}}
        elif method == 'tools/list':
            result = {'tools': tools_catalog()}
        elif method == 'ping':
            result = {}
        elif method == 'tools/call':
            params = message['params']
            try:
                output = engine.call(params['name'], params.get('arguments', {}))
                result = {'content': [{'type': 'text', 'text': json.dumps(output)}], 'isError': False}
            except Exception as error:
                result = {'content': [{'type': 'text', 'text': str(error)}], 'isError': True}
        else:
            return {'jsonrpc': '2.0', 'id': ident, 'error': {'code': -32601, 'message': 'Unknown method'}}
        return {'jsonrpc': '2.0', 'id': ident, 'result': result}
    except Exception as error:
        return {'jsonrpc': '2.0', 'id': ident, 'error': {'code': -32602, 'message': str(error)}}


def private_cache(path=None):
    directory = Path(path or os.environ.get('ANDROID_DEBUGGER_CACHE', str(Path.home() / '.cache/android-debugger'))).expanduser()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_uid != os.getuid():
        raise RuntimeError('Cache must be an owned regular directory')
    os.chmod(directory, 0o700)
    return directory


def serve(cache):
    engine = Engine(cache)
    token = secrets.token_urlsafe(32)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_POST(self):
            if self.headers.get('Authorization') != 'Bearer ' + token or self.path != '/mcp' or self.headers.get('Origin'):
                self.send_error(403)
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 1_000_000:
                    raise ValueError('Request length out of bounds')
                result = dispatch(engine, json.loads(self.rfile.read(size)))
                payload = b'' if result is None else json.dumps(result).encode()
                self.send_response(202 if result is None else 200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except (ValueError, KeyError):
                self.send_error(400)
        def do_GET(self):
            self.send_error(405)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    state = {'pid': os.getpid(), 'url': 'http://127.0.0.1:' + str(server.server_port) + '/mcp', 'token': token}
    state_path = cache / 'server.json'
    state_path.write_text(json.dumps(state))
    os.chmod(state_path, 0o600)
    try:
        server.serve_forever()
    finally:
        try:
            engine.close()
        finally:
            server.server_close()
            if state_path.exists() and json.loads(state_path.read_text()).get('pid') == os.getpid():
                state_path.unlink()


def ensure_server(cache):
    """Serialize discovery/start across CLI processes sharing the same cache."""
    with open(cache / 'start.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _ensure_server(cache)


def _ensure_server(cache):
    path = cache / 'server.json'
    if path.exists():
        try:
            state = json.loads(path.read_text())
            response = rpc(state['url'], {'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}, state['token'])
            if response.get('result') == {}:
                return state
        except (OSError, ValueError, KeyError):
            # A slow but live server retains ownership; never create a competing instance.
            state = json.loads(path.read_text())
            if process_alive(state['pid']):
                raise RuntimeError('Existing standalone server is alive but unresponsive; refusing replacement')
    if (cache / 'forward.json').exists():
        raise RuntimeError('Unreleased forward exists; run stop to verify recovery')
    with open(cache / 'server.log', 'a') as log:
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '_serve', '--cache-dir', str(cache)],
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        SERVER_CHILDREN.append(process)
    for _ in range(60):
        if process.poll() is not None:
            raise RuntimeError('Standalone server exited; inspect server.log')
        if path.exists():
            try:
                state = json.loads(path.read_text())
                if state['pid'] == process.pid:
                    return state
            except (ValueError, KeyError):
                pass
        time.sleep(0.05)
    process.terminate()
    raise RuntimeError('Standalone server did not become ready')


def process_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def recover_forward(cache):
    """Retry only an orphaned forward recorded by this skill after its owner has exited."""
    path = cache / 'forward.json'
    if path.exists():
        record = json.loads(path.read_text())
        if process_alive(record['pid']):
            raise RuntimeError('Forward owner is still alive; refusing recovery')
        serial, port = record['forward']
        adb(['-s', serial, 'forward', '--remove', 'tcp:' + port])
        path.unlink()


def stop_server(cache):
    """Handle both authenticated live shutdown and stale records after an owner crash."""
    with open(cache / 'start.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = cache / 'server.json'
        if path.exists():
            state = json.loads(path.read_text())
            if not process_alive(state['pid']):
                path.unlink()
                recover_forward(cache)
                return
            response = rpc(state['url'], {'jsonrpc': '2.0', 'id': 19, 'method': 'ping'}, state['token'])
            if response.get('result') != {}:
                raise RuntimeError('Cannot verify ownership of standalone server')
            rpc(state['url'], {'jsonrpc': '2.0', 'id': 20, 'method': 'tools/call', 'params': {'name': 'stop_debug_session', 'arguments': {}}}, state['token'])
            os.kill(state['pid'], 15)
            for _ in range(100):
                if not path.exists():
                    break
                time.sleep(0.05)
            if path.exists():
                raise RuntimeError('Owned server shutdown is not yet verified')
            if (cache / 'forward.json').exists():
                raise RuntimeError('Server exited but owned forward cleanup failed; retry stop after owner exits')
        recover_forward(cache)


def routed_call(name, args, backend, url, cache):
    """Pin JDI-owned IDs; never migrate existing IDE IDs on an unavailable IDE endpoint."""
    validate_url(url)
    owners = {'standalone' if str(args[key]).startswith('jdi:') else 'studio'
              for key in ('session_id', 'breakpoint_id') if args.get(key)}
    if len(owners) > 1:
        raise ValueError('Session and breakpoint belong to different backends')
    if owners:
        owner = owners.pop()
        if backend != 'auto' and backend != owner:
            raise ValueError('Explicit backend conflicts with existing ID ownership')
        backend = owner
    elif backend == 'auto':
        inspected = doctor(url)
        if inspected['requiresConfirmation']:
            raise RuntimeError('Studio detected; user decision required: ' + json.dumps({
                'requiredActions': inspected['requiredActions'], 'questions': inspected['questions'],
                'capabilityNote': inspected['capabilityNote']}, ensure_ascii=False))
        backend = inspected['backend']
    payload = {'jsonrpc': '2.0', 'id': 10, 'method': 'tools/call', 'params': {'name': name, 'arguments': args}}
    if backend == 'studio':
        result = rpc(url, payload, timeout=min(int(args.get('timeout', 10)), 60) + 20)
    else:
        state = ensure_server(cache)
        result = rpc(state['url'], payload, state['token'], timeout=min(int(args.get('timeout', 10)), 60) + 55)
    if 'error' in result:
        raise RuntimeError('MCP protocol error: ' + json.dumps(result['error']))
    return {'backend': backend, 'result': result['result']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['doctor', 'call', 'tools', 'start', 'stop', 'stdio', '_serve'])
    parser.add_argument('tool', nargs='?')
    parser.add_argument('--args', default='{}')
    parser.add_argument('--backend', choices=['auto', 'studio', 'standalone'], default='auto')
    parser.add_argument('--studio-url', default=os.environ.get('ANDROID_DEBUGGER_STUDIO_URL', DEFAULT_STUDIO))
    parser.add_argument('--cache-dir')
    options = parser.parse_args()
    cache = private_cache(options.cache_dir)
    if options.action == 'doctor':
        result = doctor(options.studio_url)
    elif options.action == 'tools':
        result = tools_catalog()
    elif options.action == 'call':
        if not options.tool:
            parser.error('call requires a tool name')
        result = routed_call(options.tool, json.loads(options.args), options.backend, options.studio_url, cache)
    elif options.action == 'start':
        state = ensure_server(cache)
        result = {'backend': 'standalone', 'url': state['url'], 'stateFile': str(cache / 'server.json')}
    elif options.action == 'stop':
        stop_server(cache)
        result = {'status': 'stopped'}
    elif options.action == '_serve':
        serve(cache)
        return
    else:
        engine = Engine(cache)
        try:
            for line in sys.stdin:
                response = dispatch(engine, json.loads(line))
                if response is not None:
                    print(json.dumps(response), flush=True)
        finally:
            engine.close()
        return
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'isError': True, 'error': str(error)}))
        sys.exit(1)
