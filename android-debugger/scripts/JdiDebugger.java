import com.sun.jdi.*;
import com.sun.jdi.connect.*;
import com.sun.jdi.event.*;
import com.sun.jdi.request.*;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;

/** Standalone Android JDWP engine. Only JDK JDI is used; no IDE classes are loaded. */
public final class JdiDebugger {
    private static final String STATE_STOPPED = "stopped";
    private static final int MAX_LOG_ENTRIES = 200;
    private static final int KEY_VALUE_PAIR_SIZE = 2;
    private static final String METHOD_ATTACH = "attach";
    private static final String METHOD_SET_BREAKPOINT = "set_breakpoint";
    private static final String METHOD_REMOVE_BREAKPOINT = "remove_breakpoint";
    private static final String METHOD_LIST_BREAKPOINTS = "list_breakpoints";
    private static final String METHOD_LIST_DEBUG_SESSIONS = "list_debug_sessions";
    private static final String METHOD_GET_SOURCE_CONTEXT = "get_source_context";
    private static final String KEY_FILE_PATH = "file_path";
    private static final String STATE_PAUSED = "paused";
    private static final String PACKAGE_PREFIX = "package ";
    private static final String INNER_CLASS_SEPARATOR = "$";
    private static final String KOTLIN_FACADE_SUFFIX = "Kt";
    private static final String KOTLIN_INNER_CLASS_SUFFIX = "Kt$";
    private static final int FIRST_PRINTABLE_CHARACTER = 32;

    private VirtualMachine vm;
    private String sessionId;
    private String state = STATE_STOPPED, reason;
    private ThreadReference thread;
    private int frameIndex;
    private final List<EventSet> suspendedEvents = new ArrayList<>();
    private int manualSuspends;
    private final Object monitor = new Object();
    private final Map<String, Breakpoint> breakpoints = new LinkedHashMap<>();
    private String hit;
    private final List<String> logs = new ArrayList<>();

    private static final class Breakpoint {
        String id = "jdi:bp:" + UUID.randomUUID(), file, className, policy, condition, logMessage;
        long hitCount;
        int line, bindings;
        boolean temporary, enabled;
        ClassPrepareRequest prepare;
        final List<BreakpointRequest> requests = new ArrayList<>();
    }

    private static Map<String, Object> obj(Object... pairs) {
        Map<String, Object> out = new LinkedHashMap<>();
        for (int i = 0; i < pairs.length; i += KEY_VALUE_PAIR_SIZE) {
            out.put((String) pairs[i], pairs[i + 1]);
        }
        return out;
    }

    private static String arg(Map<String, String> a, String k, String d) {
        return a.getOrDefault(k, d);
    }

    private static int number(Map<String, String> a, String k, int d) {
        return Integer.parseInt(arg(a, k, "" + d));
    }

    private static boolean flag(Map<String, String> a, String k, boolean d) {
        return Boolean.parseBoolean(arg(a, k, "" + d));
    }

    private static void require(boolean ok, String message) {
        if (!ok) {
            throw new IllegalStateException(message);
        }
    }

    private void log(String message) {
        synchronized (monitor) {
            logs.add(message);
            if (logs.size() > MAX_LOG_ENTRIES) {
                logs.remove(0);
            }
        }
        System.err.println("[jdi] " + message);
    }

    /** Serve serialized commands, while a separate thread consumes JDWP events. */
    public static void main(String[] args) throws Exception {
        JdiDebugger engine = new JdiDebugger();
        Runtime.getRuntime().addShutdownHook(new Thread(engine::dispose));
        BufferedReader input =
                new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        try {
            for (String line; (line = input.readLine()) != null; ) {
                try {
                    String[] fields = line.split("\t", -1);
                    Map<String, String> parameters = new HashMap<>();
                    for (int i = 1; i + 1 < fields.length; i += KEY_VALUE_PAIR_SIZE) {
                        parameters.put(
                                fields[i],
                                new String(
                                        Base64.getDecoder().decode(fields[i + 1]),
                                        StandardCharsets.UTF_8));
                    }
                    Object result = engine.call(fields[0], parameters);
                    System.out.println(json(obj("ok", true, "result", result)));
                } catch (Throwable error) {
                    System.err.println(
                            "[jdi] command failed: "
                                    + error.getClass().getSimpleName()
                                    + ": "
                                    + error.getMessage());
                    System.out.println(
                            json(
                                    obj(
                                            "ok",
                                            false,
                                            "error",
                                            error.getClass().getSimpleName()
                                                    + ": "
                                                    + error.getMessage())));
                }
                System.out.flush();
            }
        } finally {
            engine.dispose();
        }
    }

    /** Dispatch the subset with a meaningful standalone implementation. */
    private Object call(String method, Map<String, String> a) throws Exception {
        if (method.equals(METHOD_ATTACH)) {
            return attach(a);
        }
        if (method.equals(METHOD_SET_BREAKPOINT)) {
            return setBreakpoint(a);
        }
        if (method.equals(METHOD_REMOVE_BREAKPOINT)) {
            String id = a.get("breakpoint_id");
            synchronized (monitor) {
                Breakpoint b = breakpoints.remove(id);
                require(b != null, "Unknown owned breakpoint " + id);
                deleteRequests(b);
            }
            return obj("breakpointId", id, "status", "removed");
        }
        if (method.equals(METHOD_LIST_BREAKPOINTS)) {
            synchronized (monitor) {
                List<Object> list = new ArrayList<>();
                for (Breakpoint b : breakpoints.values()) {
                    list.add(breakpointInfo(b));
                }
                return obj("breakpoints", list, "totalCount", list.size());
            }
        }
        if (method.equals(METHOD_LIST_DEBUG_SESSIONS)) {
            synchronized (monitor) {
                return obj(
                        "sessions",
                        vm == null
                                ? List.of()
                                : List.of(
                                        obj(
                                                "id",
                                                sessionId,
                                                "state",
                                                state,
                                                "name",
                                                "Standalone JDWP")),
                        "currentSessionId",
                        vm == null ? null : sessionId);
            }
        }
        if (method.equals(METHOD_GET_SOURCE_CONTEXT) && a.containsKey(KEY_FILE_PATH)) {
            return source(
                    a.get(KEY_FILE_PATH),
                    number(a, "line", 1),
                    number(a, "lines_before", 5),
                    number(a, "lines_after", 5));
        }
        active(a);
        switch (method) {
            case "get_debug_session_status":
                return status(a);
            case "wait_for_pause":
                return waitForPause(a);
            case "stop_debug_session":
                dispose();
                return obj("sessionId", sessionId, "status", STATE_STOPPED);
            case "get_console_output":
                synchronized (monitor) {
                    int offset = number(a, "offset", 0),
                            limit = number(a, "lines", 50),
                            max = number(a, "max_chars", 20000);
                    require(
                            offset >= 0 && limit > 0 && limit <= 200 && max > 0 && max <= 100000,
                            "Invalid console page bounds");
                    int start = Math.min(offset, logs.size()),
                            end = Math.min(start + limit, logs.size());
                    String output = String.join("\n", logs.subList(start, end));
                    boolean truncated = output.length() > max;
                    return obj(
                            "output",
                            truncated ? output.substring(0, max) : output,
                            "offset",
                            start,
                            "nextOffset",
                            end,
                            "totalLines",
                            logs.size(),
                            "hasMore",
                            end < logs.size(),
                            "truncated",
                            truncated,
                            "source",
                            "debugger events only; application logs are available through adb"
                                    + " logcat");
                }
            case "pause_execution":
                synchronized (monitor) {
                    require(!state.equals(STATE_PAUSED), "Session already paused");
                    vm.suspend();
                    manualSuspends++;
                    thread =
                            vm.allThreads().stream()
                                    .filter(t -> t.name().equals("main"))
                                    .findFirst()
                                    .orElse(vm.allThreads().get(0));
                    state = STATE_PAUSED;
                    reason = "manual";
                    hit = null;
                    frameIndex = 0;
                    monitor.notifyAll();
                }
                return status(a);
            case "resume_execution":
                resume();
                return obj("status", "success", "newState", "running");
            case "get_stack_trace":
                paused();
                return obj("frames", frames(number(a, "max_frames", 50)));
            case "list_threads":
                return threads();
            case "select_thread":
                synchronized (monitor) {
                    paused();
                    ThreadReference selected =
                            vm.allThreads().stream()
                                    .filter(
                                            t ->
                                                    Long.toString(t.uniqueID())
                                                            .equals(a.get("thread_id")))
                                    .findFirst()
                                    .orElse(null);
                    require(
                            selected != null && selected.isSuspended() && selected.frameCount() > 0,
                            "Select a suspended thread with frames");
                    thread = selected;
                    frameIndex = 0;
                    hit = null;
                    reason = "thread_selected";
                    return status(a);
                }
            case "select_stack_frame":
                paused();
                int selectedIndex = number(a, "frame_index", 0);
                require(
                        selectedIndex >= 0 && selectedIndex < thread.frameCount(),
                        "Frame index out of range");
                frameIndex = selectedIndex;
                return obj(
                        "frameIndex",
                        frameIndex,
                        "frame",
                        location(thread.frame(frameIndex).location()));
            case "get_variables":
                paused();
                int variableFrame = number(a, "frame_index", frameIndex);
                VariableInspection inspection =
                        inspectVariables(
                                variableFrame,
                                number(a, "expand_depth", 0),
                                number(a, "max_children", 50));
                return obj(
                        "frameIndex",
                        variableFrame,
                        "variables",
                        inspection.variables,
                        "variablesComplete",
                        inspection.localsAvailable,
                        "localInformationAvailable",
                        inspection.localsAvailable,
                        "expansionTruncated",
                        !inspection.budget.reasons.isEmpty(),
                        "expansionTruncationReasons",
                        new ArrayList<>(inspection.budget.reasons),
                        "expandedNodeCount",
                        500 - inspection.budget.remaining,
                        "maxExpandedNodes",
                        500);
            case METHOD_GET_SOURCE_CONTEXT:
                paused();
                Location l = thread.frame(frameIndex).location();
                return source(
                        resolve(l),
                        l.lineNumber(),
                        number(a, "lines_before", 5),
                        number(a, "lines_after", 5));
            case "evaluate_expression":
                paused();
                Value value =
                        new JdiParser(vm, thread.frame(number(a, "frame_index", frameIndex)))
                                .evaluate(a.get("expression"), flag(a, "read_only", false));
                log("Expression evaluated; read_only=" + flag(a, "read_only", false));
                return obj(
                        "result",
                        obj(
                                "expression",
                                a.get("expression"),
                                "value",
                                display(value),
                                "type",
                                value == null ? "null" : value.type().name(),
                                "error",
                                null));
            case "set_variable":
                return setVariable(a);
            case "step_over":
            case "step_into":
            case "step_out":
                return step(method);
            case "run_to_line":
                paused();
                Map<String, String> temp = new HashMap<>(a);
                temp.put("temporary", "true");
                temp.put("suspend_policy", "thread");
                Breakpoint b = makeBreakpoint(temp);
                synchronized (monitor) {
                    breakpoints.put(b.id, b);
                    for (ReferenceType type : vm.allClasses()) {
                        bind(b, type);
                    }
                    if (b.bindings == 0) {
                        breakpoints.remove(b.id);
                        throw new IllegalStateException(
                                "Target line has no loaded executable location");
                    }
                }
                resume();
                return obj("status", "requested", "breakpointId", b.id, "newState", "running");
            default:
                throw new UnsupportedOperationException(
                        "No standalone implementation for " + method);
        }
    }

    private Object attach(Map<String, String> a) throws Exception {
        synchronized (monitor) {
            require(
                    vm == null,
                    "One active session supported; stop the owned session before attaching again");
        }
        AttachingConnector connector =
                Bootstrap.virtualMachineManager().attachingConnectors().stream()
                        .filter(c -> c.name().equals("com.sun.jdi.SocketAttach"))
                        .findFirst()
                        .orElseThrow();
        Map<String, Connector.Argument> ca = connector.defaultArguments();
        ca.get("hostname").setValue("127.0.0.1");
        ca.get("port").setValue(a.get("port"));
        ca.get("timeout").setValue("5000");
        log("Starting JDWP socket attachment");
        VirtualMachine connected = connector.attach(ca);
        log("JDWP socket connected; binding owned breakpoints");
        try {
            synchronized (monitor) {
                vm = connected;
                sessionId = "jdi:session:" + UUID.randomUUID();
                state = "running";
                frameIndex = 0;
                thread = null;
                hit = null;
                reason = null;
                for (Breakpoint b : breakpoints.values()) {
                    watch(b);
                    for (ReferenceType type : vm.allClasses()) {
                        bind(b, type);
                    }
                }
                log("Owned breakpoint bindings ready");
            }
            Thread events = new Thread(() -> eventLoop(connected), "jdwp-events");
            events.setDaemon(true);
            events.start();
            log("Connected to Android VM " + connected.version());
            return obj(
                    "status",
                    "connected",
                    "session",
                    obj(
                            "id",
                            sessionId,
                            "state",
                            state,
                            "name",
                            "Standalone JDWP",
                            "processId",
                            number(a, "process_id", 0)));
        } catch (Throwable error) {
            synchronized (monitor) {
                if (vm == connected) {
                    clearVmState();
                }
            }
            try {
                connected.dispose();
            } catch (VMDisconnectedException ignored) {
            }
            throw error;
        }
    }

    private void active(Map<String, String> a) {
        synchronized (monitor) {
            require(vm != null, "No active standalone session");
            require(
                    !a.containsKey("session_id") || a.get("session_id").equals(sessionId),
                    "Session not owned by this backend");
        }
    }

    private void paused() {
        require(state.equals(STATE_PAUSED) && thread != null, "Session must be paused");
    }

    private Object setBreakpoint(Map<String, String> a) throws Exception {
        Breakpoint b = makeBreakpoint(a);
        synchronized (monitor) {
            breakpoints.put(b.id, b);
            if (vm != null) {
                watch(b);
                for (ReferenceType type : vm.allClasses()) {
                    bind(b, type);
                }
            }
        }
        log(
                "Breakpoint registered "
                        + Paths.get(b.file).getFileName()
                        + ":"
                        + b.line
                        + " bound="
                        + b.bindings);
        return breakpointInfo(b);
    }

    private Breakpoint makeBreakpoint(Map<String, String> a) throws Exception {
        Breakpoint b = new Breakpoint();
        b.file = Paths.get(a.get(KEY_FILE_PATH)).toAbsolutePath().normalize().toString();
        require(Files.isRegularFile(Paths.get(b.file)), "Source file not found");
        b.line = number(a, "line", 0);
        List<String> source = Files.readAllLines(Paths.get(b.file));
        require(b.line > 0 && b.line <= source.size(), "Line out of source range");
        String pkg = "";
        for (String text : source) {
            if (text.trim().startsWith(PACKAGE_PREFIX)) {
                pkg = text.trim().substring(8).replace(";", "").trim();
                break;
            }
        }
        String base = Paths.get(b.file).getFileName().toString().replaceFirst("\\.(kt|java)$", "");
        b.className = arg(a, "class_name", (pkg.isEmpty() ? "" : pkg + ".") + base);
        b.policy = arg(a, "suspend_policy", "all");
        b.logMessage = a.get("log_message");
        require(
                b.policy.equals("all")
                        || b.policy.equals("thread")
                        || (b.policy.equals("none") && b.logMessage != null),
                "suspend_policy none requires log_message");
        require(b.logMessage == null || b.logMessage.length() <= 2048, "Log template too long");
        b.condition = a.get("condition");
        b.temporary = flag(a, "temporary", false);
        b.enabled = flag(a, "enabled", true);
        return b;
    }

    private void watch(Breakpoint b) {
        b.prepare = vm.eventRequestManager().createClassPrepareRequest();
        b.prepare.addClassFilter(b.className + "*");
        b.prepare.setSuspendPolicy(EventRequest.SUSPEND_ALL);
        b.prepare.enable();
    }

    private void bind(Breakpoint b, ReferenceType type) {
        String name = type.name();
        if (!(name.equals(b.className)
                || name.startsWith(b.className + INNER_CLASS_SEPARATOR)
                || name.equals(b.className + KOTLIN_FACADE_SUFFIX)
                || name.startsWith(b.className + KOTLIN_INNER_CLASS_SUFFIX))) {
            return;
        }
        try {
            List<Location> locations = type.locationsOfLine(b.line);
            for (Location l : locations) {
                if (b.requests.stream().anyMatch(r -> r.location().equals(l))) {
                    continue;
                }
                BreakpointRequest request = vm.eventRequestManager().createBreakpointRequest(l);
                request.putProperty("owned_id", b.id);
                request.setSuspendPolicy(
                        !b.policy.equals("all")
                                ? EventRequest.SUSPEND_EVENT_THREAD
                                : EventRequest.SUSPEND_ALL);
                if (b.enabled) {
                    request.enable();
                }
                b.requests.add(request);
                b.bindings++;
            }
        } catch (AbsentInformationException | ClassNotPreparedException ignored) {
            log("No line table available for " + name);
        }
    }

    private Map<String, Object> breakpointInfo(Breakpoint b) {
        return obj(
                "breakpointId",
                b.id,
                "file",
                b.file,
                "line",
                b.line,
                "verified",
                b.bindings > 0,
                "bindings",
                b.bindings,
                "status",
                b.bindings > 0 ? "bound" : "pending_class_or_line",
                "enabled",
                b.enabled,
                "hitCount",
                b.hitCount,
                "suspendPolicy",
                b.policy,
                "logMessage",
                b.logMessage);
    }

    private void deleteRequests(Breakpoint b) {
        if (vm != null && !b.requests.isEmpty()) {
            try {
                vm.eventRequestManager().deleteEventRequests(b.requests);
            } catch (VMDisconnectedException ignored) {
            }
        }
        if (vm != null && b.prepare != null) {
            try {
                vm.eventRequestManager().deleteEventRequest(b.prepare);
            } catch (VMDisconnectedException ignored) {
            }
        }
        b.prepare = null;
        b.requests.clear();
        b.bindings = 0;
    }

    /**
     * Retain every stopping EventSet; independent event-thread suspensions must all be released.
     */
    private void eventLoop(VirtualMachine target) {
        try {
            while (true) {
                EventSet set = target.eventQueue().remove();
                boolean stop = false;
                ThreadReference stoppedThread = null;
                String stoppedHit = null, stoppedReason = null;
                synchronized (monitor) {
                    if (vm != target) {
                        return;
                    }
                    for (Event event : set) {
                        if (event instanceof VMDeathEvent || event instanceof VMDisconnectEvent) {
                            throw new VMDisconnectedException();
                        }
                        if (event instanceof ClassPrepareEvent) {
                            for (Breakpoint b : breakpoints.values()) {
                                bind(b, ((ClassPrepareEvent) event).referenceType());
                            }
                        }
                        if (event instanceof BreakpointEvent) {
                            BreakpointEvent bp = (BreakpointEvent) event;
                            String id = (String) bp.request().getProperty("owned_id");
                            Breakpoint b = breakpoints.get(id);
                            if (b == null) {
                                continue;
                            }
                            b.hitCount++;
                            String failure = null;
                            if (b.condition != null) {
                                try {
                                    Value condition =
                                            new JdiExpression(vm, bp.thread().frame(0))
                                                    .evaluateReadOnly(b.condition);
                                    require(
                                            condition instanceof BooleanValue,
                                            "Condition must be boolean");
                                    if (!((BooleanValue) condition).value()) {
                                        continue;
                                    }
                                } catch (Exception error) {
                                    failure = "condition_error";
                                    log("Condition error for " + id + ": " + error.getMessage());
                                }
                            }
                            if (failure == null && b.logMessage != null) {
                                try {
                                    log(
                                            "Logpoint "
                                                    + id
                                                    + ": "
                                                    + logTemplate(
                                                            b.logMessage, bp.thread().frame(0)));
                                } catch (Exception error) {
                                    failure = "log_error";
                                    log("Logpoint error for " + id + ": " + error.getMessage());
                                }
                            }
                            if (b.temporary) {
                                deleteRequests(b);
                                breakpoints.remove(id);
                            }
                            if (failure == null && b.policy.equals("none")) continue;
                            stoppedThread = bp.thread();
                            stoppedHit = id;
                            stoppedReason = failure == null ? "breakpoint" : failure;
                            stop = true;
                        }
                        if (event instanceof StepEvent) {
                            stoppedThread = ((StepEvent) event).thread();
                            stoppedHit = null;
                            stoppedReason = "step";
                            stop = true;
                            target.eventRequestManager().deleteEventRequest(event.request());
                        }
                    }
                    if (stop) {
                        suspendedEvents.add(set);
                        // Keep the first selected thread stable while other threads also reach
                        // breakpoints.
                        if (!state.equals(STATE_PAUSED)) {
                            thread = stoppedThread;
                            hit = stoppedHit;
                            reason = stoppedReason;
                            frameIndex = 0;
                        }
                        state = STATE_PAUSED;
                        monitor.notifyAll();
                    } else {
                        set.resume();
                    }
                }
            }
        } catch (Throwable error) {
            log("VM event stream ended: " + error.getClass().getSimpleName());
        } finally {
            try {
                target.dispose();
            } catch (VMDisconnectedException ignored) {
            } finally {
                synchronized (monitor) {
                    if (vm == target) {
                        clearVmState();
                    }
                }
            }
        }
    }

    private void resume() {
        synchronized (monitor) {
            paused();
            state = "running";
            reason = null;
            hit = null;
            for (EventSet set : suspendedEvents) {
                set.resume();
            }
            suspendedEvents.clear();
            while (manualSuspends > 0) {
                vm.resume();
                manualSuspends--;
            }
            thread = null;
            monitor.notifyAll();
        }
    }

    /** Interpolate read-only expressions; failed templates keep the event suspended. */
    private String logTemplate(String template, StackFrame frame) throws Exception {
        StringBuilder out = new StringBuilder();
        for (int i = 0; i < template.length(); ) {
            if (template.startsWith("{{", i)) {
                out.append('{');
                i += 2;
                continue;
            }
            if (template.startsWith("}}", i)) {
                out.append('}');
                i += 2;
                continue;
            }
            if (template.charAt(i) == '{') {
                int end = template.indexOf('}', i + 1);
                require(end >= 0, "Unclosed log expression");
                out.append(
                        display(
                                new JdiExpression(vm, frame)
                                        .evaluateReadOnly(template.substring(i + 1, end))));
                i = end + 1;
            } else {
                require(template.charAt(i) != '}', "Unexpected log brace");
                out.append(template.charAt(i++));
            }
            require(out.length() <= 8192, "Rendered log too long");
        }
        return out.toString();
    }

    private Object step(String method) throws Exception {
        synchronized (monitor) {
            paused();
            EventRequestManager rm = vm.eventRequestManager();
            for (StepRequest old : new ArrayList<>(rm.stepRequests())) {
                rm.deleteEventRequest(old);
            }
            int depth =
                    method.equals("step_into")
                            ? StepRequest.STEP_INTO
                            : method.equals("step_out")
                                    ? StepRequest.STEP_OUT
                                    : StepRequest.STEP_OVER;
            StepRequest request = rm.createStepRequest(thread, StepRequest.STEP_LINE, depth);
            request.addCountFilter(1);
            request.setSuspendPolicy(EventRequest.SUSPEND_EVENT_THREAD);
            request.enable();
            resume();
        }
        return obj("status", "requested", "newState", "running");
    }

    private Object waitForPause(Map<String, String> a) throws Exception {
        int timeout = number(a, "timeout", 10);
        require(timeout > 0 && timeout <= 60, "timeout must be between 1 and 60 seconds");
        long end = System.nanoTime() + timeout * 1_000_000_000L;
        synchronized (monitor) {
            Set<String> targets =
                    a.containsKey("breakpoint_ids")
                            ? new HashSet<>(Arrays.asList(a.get("breakpoint_ids").split("\n")))
                            : Set.of();
            boolean unmatched = false;
            while (!state.equals(STATE_STOPPED)) {
                if (state.equals(STATE_PAUSED)) {
                    if (targets.isEmpty() || targets.contains(hit)) break;
                    if (!flag(a, "resume_unmatched", false) || !"breakpoint".equals(reason)) {
                        unmatched = true;
                        break;
                    }
                    if (System.nanoTime() >= end) {
                        unmatched = true;
                        break;
                    }
                    resume();
                }
                long left = end - System.nanoTime();
                if (left <= 0) {
                    break;
                }
                monitor.wait(Math.max(1, left / 1_000_000));
            }
            Map<String, Object> result = status(a);
            result.put(
                    "waitResult",
                    unmatched
                            ? "non_target_pause"
                            : state.equals(STATE_PAUSED)
                                    ? STATE_PAUSED
                                    : state.equals(STATE_STOPPED) ? "session_stopped" : "timeout");
            return result;
        }
    }

    private Map<String, Object> status(Map<String, String> a) throws Exception {
        synchronized (monitor) {
            boolean paused = state.equals(STATE_PAUSED) && thread != null;
            Object current = null;
            if (paused && thread.frameCount() > 0) {
                current = location(thread.frame(frameIndex).location());
            }
            Location selected =
                    paused && current != null ? thread.frame(frameIndex).location() : null;
            String file = selected == null ? null : resolve(selected);
            return obj(
                    "sessionId",
                    sessionId,
                    "state",
                    state,
                    "pausedReason",
                    reason,
                    "breakpointHit",
                    hit == null ? null : obj("breakpointId", hit),
                    "currentLocation",
                    current,
                    "currentThread",
                    paused ? obj("id", "" + thread.uniqueID(), "name", thread.name()) : null,
                    "sourceContext",
                    flag(a, "include_source_context", false) && file != null
                            ? source(file, selected.lineNumber(), 5, 5)
                            : null,
                    "stackSummary",
                    paused ? frames(number(a, "max_stack_frames", 10)) : List.of(),
                    "variables",
                    paused && flag(a, "include_variables", true)
                            ? variables(frameIndex)
                            : List.of());
        }
    }

    private List<Object> frames(int max) throws Exception {
        List<Object> out = new ArrayList<>();
        int i = 0;
        for (StackFrame frame : thread.frames(0, Math.min(max, thread.frameCount()))) {
            Map<String, Object> entry = location(frame.location());
            entry.put("index", i++);
            out.add(entry);
        }
        return out;
    }

    private Map<String, Object> location(Location l) {
        return obj(
                "className",
                l.declaringType().name(),
                "methodName",
                l.method().name(),
                "line",
                l.lineNumber(),
                "file",
                resolve(l));
    }

    private String resolve(Location l) {
        for (Breakpoint b : breakpoints.values()) {
            if (l.declaringType().name().equals(b.className)
                    || l.declaringType().name().startsWith(b.className + INNER_CLASS_SEPARATOR)) {
                return b.file;
            }
        }
        return null;
    }

    private Object source(String file, int line, int before, int after) throws Exception {
        require(file != null, "No confirmed source mapping; supply an explicit file_path");
        List<String> text = Files.readAllLines(Paths.get(file));
        require(line > 0 && line <= text.size(), "Source line out of range");
        List<Object> lines = new ArrayList<>();
        for (int i = Math.max(1, line - before); i <= Math.min(text.size(), line + after); i++) {
            lines.add(obj("number", i, "content", text.get(i - 1), "isCurrent", i == line));
        }
        return obj("file", file, "currentLine", line, "lines", lines);
    }

    private Object threads() {
        List<Object> out = new ArrayList<>();
        for (ThreadReference t : vm.allThreads()) {
            out.add(
                    obj(
                            "id",
                            "" + t.uniqueID(),
                            "name",
                            t.name(),
                            "suspended",
                            t.isSuspended(),
                            "status",
                            t.status()));
        }
        return obj("threads", out);
    }

    private List<Object> variables(int index) throws Exception {
        return inspectVariables(index, 0, 50).variables;
    }

    private static final class ExpansionBudget {
        int remaining = 500;
        final Set<String> reasons = new LinkedHashSet<>();
    }

    private static final class VariableInspection {
        final List<Object> variables = new ArrayList<>();
        final ExpansionBudget budget = new ExpansionBudget();
        boolean localsAvailable = true;
    }

    /** Collect every visible root first; only descendants consume the expansion budget. */
    private VariableInspection inspectVariables(int index, int depth, int maxChildren)
            throws Exception {
        require(
                depth >= 0 && depth <= 2 && maxChildren > 0 && maxChildren <= 100,
                "Invalid variable expansion bounds");
        StackFrame f = thread.frame(index);
        VariableInspection inspection = new VariableInspection();
        List<Map.Entry<String, Value>> roots = new ArrayList<>();
        if (f.thisObject() != null) {
            roots.add(new AbstractMap.SimpleImmutableEntry<>("this", f.thisObject()));
        }
        try {
            for (LocalVariable local : f.visibleVariables()) {
                roots.add(new AbstractMap.SimpleImmutableEntry<>(local.name(), f.getValue(local)));
            }
        } catch (AbsentInformationException missing) {
            inspection.localsAvailable = false;
            log("Local variable names unavailable for current frame");
        }
        for (Map.Entry<String, Value> root : roots) {
            inspection.variables.add(
                    depth == 0
                            ? variable(root.getKey(), root.getValue())
                            : expandedVariable(
                                    root.getKey(),
                                    root.getValue(),
                                    depth,
                                    maxChildren,
                                    new HashSet<>(),
                                    inspection.budget));
        }
        if (!inspection.budget.reasons.isEmpty()) {
            log(
                    "Variable expansion truncated: "
                            + inspection.budget.reasons
                            + "; roots preserved="
                            + roots.size());
        }
        return inspection;
    }

    /** Bound expansion and track ancestor identities; inspect fields directly without getters. */
    private Map<String, Object> expandedVariable(
            String name, Value value, int depth, int max, Set<Long> seen, ExpansionBudget budget) {
        Map<String, Object> result = variable(name, value);
        if (!(value instanceof ObjectReference) || value instanceof StringReference) return result;
        ObjectReference object = (ObjectReference) value;
        if (!seen.add(object.uniqueID())) {
            result.put("cycle", true);
            return result;
        }
        List<Object> children = new ArrayList<>();
        List<String> reasons = new ArrayList<>();
        List<Field> fields =
                object instanceof ArrayReference ? List.of() : object.referenceType().allFields();
        int total =
                object instanceof ArrayReference
                        ? ((ArrayReference) object).length()
                        : fields.size();
        result.put("childCount", total);
        if (depth == 0 && total > 0) reasons.add("max_depth");
        if (depth > 0 && total > max) reasons.add("max_children");
        if (object instanceof ArrayReference) {
            ArrayReference array = (ArrayReference) object;
            for (int i = 0; depth > 0 && i < Math.min(max, total) && budget.remaining > 0; i++) {
                budget.remaining--;
                children.add(
                        expandedVariable(
                                "[" + i + "]", array.getValue(i), depth - 1, max, seen, budget));
            }
        } else {
            for (Field field : fields) {
                if (depth == 0 || children.size() >= max || budget.remaining <= 0) break;
                budget.remaining--;
                children.add(
                        expandedVariable(
                                field.name(),
                                object.getValue(field),
                                depth - 1,
                                max,
                                seen,
                                budget));
            }
        }
        if (depth > 0 && children.size() < Math.min(max, total) && budget.remaining == 0)
            reasons.add("node_budget");
        seen.remove(object.uniqueID());
        result.put("children", children);
        result.put("childrenTruncated", children.size() < total);
        result.put("truncationReasons", reasons);
        budget.reasons.addAll(reasons);
        return result;
    }

    private Map<String, Object> variable(String name, Value v) {
        return obj(
                "name",
                name,
                "value",
                display(v),
                "type",
                v == null ? "null" : v.type().name(),
                "hasChildren",
                v instanceof ObjectReference && !(v instanceof StringReference));
    }

    private static String display(Value value) {
        if (value == null) {
            return "null";
        }
        if (value instanceof StringReference) {
            return ((StringReference) value).value();
        }
        if (value instanceof ObjectReference) {
            return value.type().name() + "@" + ((ObjectReference) value).uniqueID();
        }
        return value.toString();
    }

    private Value evaluate(String expression, StackFrame frame) throws Exception {
        return new JdiExpression(vm, frame).evaluate(expression);
    }

    private Object setVariable(Map<String, String> a) throws Exception {
        synchronized (monitor) {
            paused();
            StackFrame frame = thread.frame(frameIndex);
            String name = a.get("variable_name");
            Value[] values = new JdiExpression(vm, frame).assign(name, a.get("new_value"));
            Value old = values[0], actual = values[1];
            log("Variable write verified: " + name);
            return obj(
                    "variableName",
                    name,
                    "oldValue",
                    display(old),
                    "newValue",
                    display(actual),
                    "type",
                    actual == null ? "null" : actual.type().name(),
                    "verified",
                    true);
        }
    }

    private void dispose() {
        synchronized (monitor) {
            if (vm != null) {
                try {
                    vm.dispose();
                } catch (VMDisconnectedException ignored) {
                } finally {
                    clearVmState();
                }
            } else {
                clearVmState();
            }
        }
    }

    private void clearVmState() {
        vm = null;
        state = STATE_STOPPED;
        reason = null;
        hit = null;
        thread = null;
        suspendedEvents.clear();
        manualSuspends = 0;
        for (Breakpoint b : breakpoints.values()) {
            b.requests.clear();
            b.bindings = 0;
            b.prepare = null;
        }
        monitor.notifyAll();
    }

    private static String json(Object value) {
        if (value == null) {
            return "null";
        }
        if (value instanceof Boolean || value instanceof Number) {
            return value.toString();
        }
        if (value instanceof Map) {
            List<String> entries = new ArrayList<>();
            ((Map<?, ?>) value).forEach((k, v) -> entries.add(json(k.toString()) + ":" + json(v)));
            return "{" + String.join(",", entries) + "}";
        }
        if (value instanceof Iterable) {
            List<String> entries = new ArrayList<>();
            for (Object v : (Iterable<?>) value) {
                entries.add(json(v));
            }
            return "[" + String.join(",", entries) + "]";
        }
        StringBuilder out = new StringBuilder("\"");
        for (char c : value.toString().toCharArray()) {
            if (c == '"' || c == '\\') {
                out.append('\\').append(c);
            } else if (c < FIRST_PRINTABLE_CHARACTER) {
                out.append(String.format("\\u%04x", (int) c));
            } else {
                out.append(c);
            }
        }
        return out.append('"').toString();
    }
}
