import com.sun.jdi.*;

import java.util.*;
import java.util.regex.*;

/** Bounded shared expression grammar; parses completely before touching the target VM. */
public final class JdiParser {
    private final VirtualMachine vm;
    private final StackFrame frame;
    private final List<String> tokens = new ArrayList<>();
    private int position, depth;
    private static final Pattern TOKEN =
            Pattern.compile(
                    "\\s*(0[xX][0-9a-fA-F_]+[lL]?|0[bB][01_]+[lL]?|(?:[0-9][0-9_]*(?:\\.[0-9_]*)?|\\.[0-9_]+)(?:[eE][+-]?[0-9_]+)?[fFdDlL]?|[A-Za-z_$][A-Za-z0-9_$]*|\"(?:[^\"\\\\]|\\\\.)*\"|'(?:[^'\\\\]|\\\\.)*'|>>>|<<|>>|\\?\\.|\\?:|\\+\\+|--|[+*/%&|^-]=|==|!=|<=|>=|&&|\\|\\||[()\\[\\].?:=+*/%~!<>&|^-])");

    private static final class Node {
        final String op;
        final List<Node> children;

        Node(String op, Node... children) {
            this.op = op;
            this.children = Arrays.asList(children);
        }

        boolean writes() {
            return Set.of(
                                    "=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "pre++",
                                    "pre--", "post++", "post--")
                            .contains(op)
                    || children.stream().anyMatch(Node::writes);
        }
    }

    private interface Slot {
        Value get() throws Exception;

        void put(Value value) throws Exception;

        String type();
    }

    /** Bind expression reads and writes to a suspended frame. */
    public JdiParser(VirtualMachine vm, StackFrame frame) {
        this.vm = vm;
        this.frame = frame;
    }

    private Node parse(String source) {
        if (source == null || source.isBlank() || source.length() > 2048)
            throw new IllegalArgumentException("Expression missing or too long");
        tokens.clear();
        position = 0;
        depth = 0;
        Matcher m = TOKEN.matcher(source);
        int end = 0;
        while (m.find()) {
            if (m.start() != end || tokens.size() >= 512)
                throw new IllegalArgumentException("Unsupported syntax or too many tokens");
            tokens.add(m.group(1));
            end = m.end();
        }
        if (!source.substring(end).isBlank())
            throw new IllegalArgumentException("Unsupported expression syntax");
        Node node = expression();
        if (position != tokens.size())
            throw new IllegalArgumentException(
                    "Unexpected token; method calls and statements are unsupported");
        return node;
    }

    /** Read-only validation covers the whole AST, including branches that would be skipped. */
    public Value evaluate(String source, boolean readOnly) throws Exception {
        Node node = parse(source);
        if (readOnly && node.writes())
            throw new IllegalArgumentException("Writes are forbidden in read_only expressions");
        return eval(node);
    }

    /** Assign a typed local, field or array slot and read the written value back. */
    public Value[] assign(String target, String source) throws Exception {
        Node node = parse(target);
        if (node.writes())
            throw new IllegalArgumentException("Assignment target cannot have side effects");
        Slot slot = slot(node);
        Value old = slot.get();
        Value actual = write(slot, evaluate(source, true));
        return new Value[] {old, actual};
    }

    private String peek() {
        return position < tokens.size() ? tokens.get(position) : "";
    }

    private String next() {
        if (position >= tokens.size()) throw new IllegalArgumentException("Incomplete expression");
        return tokens.get(position++);
    }

    private boolean take(String token) {
        if (peek().equals(token)) {
            position++;
            return true;
        }
        return false;
    }

    private void need(String token) {
        if (!take(token)) throw new IllegalArgumentException("Expected " + token);
    }

    private Node expression() {
        if (++depth > 64) throw new IllegalArgumentException("Expression nesting too deep");
        try {
            Node n = conditional();
            if (Set.of("=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=").contains(peek()))
                n = new Node(next(), n, expression());
            return n;
        } finally {
            depth--;
        }
    }

    private Node conditional() {
        Node n = binary(0);
        if (take("?:")) return new Node("elvis", n, expression());
        if (take("?")) {
            Node yes = expression();
            need(":");
            return new Node("ternary", n, yes, expression());
        }
        return n;
    }

    private static final String[][] LEVELS = {
        {"||"},
        {"&&"},
        {"|"},
        {"^"},
        {"&"},
        {"==", "!="},
        {"<", ">", "<=", ">="},
        {"<<", ">>", ">>>"},
        {"+", "-"},
        {"*", "/", "%"}
    };

    private Node binary(int level) {
        if (level == LEVELS.length) return unary();
        Node n = binary(level + 1);
        while (Arrays.asList(LEVELS[level]).contains(peek()))
            n = new Node(next(), n, binary(level + 1));
        return n;
    }

    private Node unary() {
        if (Set.of("!", "~", "+", "-", "++", "--").contains(peek())) {
            if (++depth > 64) throw new IllegalArgumentException("Expression nesting too deep");
            try {
                String op = next();
                return new Node(
                        op.equals("++") || op.equals("--") ? "pre" + op : "unary" + op, unary());
            } finally {
                depth--;
            }
        }
        Node n;
        if (take("(")) {
            n = expression();
            need(")");
        } else n = new Node("atom:" + next());
        while (true) {
            if (take(".")) n = new Node("field:" + identifier(), n);
            else if (take("?.")) n = new Node("safe:" + identifier(), n);
            else if (take("[")) {
                Node index = expression();
                need("]");
                n = new Node("index", n, index);
            } else break;
        }
        if (take("++")) n = new Node("post++", n);
        else if (take("--")) n = new Node("post--", n);
        return n;
    }

    private String identifier() {
        String s = next();
        if (!s.matches("[A-Za-z_$][A-Za-z0-9_$]*"))
            throw new IllegalArgumentException("Member name expected");
        return s;
    }

    private Slot fieldSlot(ObjectReference object, String name) {
        Field field = object.referenceType().fieldByName(name);
        if (field == null) throw new IllegalArgumentException("Unknown field: " + name);
        return new Slot() {
            public Value get() {
                return object.getValue(field);
            }

            public String type() {
                return field.typeName();
            }

            public void put(Value value) throws Exception {
                if (field.isFinal()) throw new IllegalArgumentException("Final field is read-only");
                if (field.isStatic()) {
                    if (!(field.declaringType() instanceof ClassType))
                        throw new IllegalArgumentException("Static field is read-only");
                    ((ClassType) field.declaringType()).setValue(field, value);
                } else object.setValue(field, value);
            }
        };
    }

    private Slot slot(Node node) throws Exception {
        if (node.op.startsWith("atom:")) {
            String name = node.op.substring(5);
            LocalVariable local = frame.visibleVariableByName(name);
            if (local != null)
                return new Slot() {
                    public Value get() {
                        return frame.getValue(local);
                    }

                    public String type() {
                        return local.typeName();
                    }

                    public void put(Value value) throws Exception {
                        frame.setValue(local, value);
                    }
                };
            if (frame.thisObject() != null) return fieldSlot(frame.thisObject(), name);
            throw new IllegalArgumentException("Unknown visible variable: " + name);
        }
        if (node.op.startsWith("field:")) {
            Value object = eval(node.children.get(0));
            if (object instanceof ArrayReference && node.op.equals("field:length"))
                throw new IllegalArgumentException("Array length is read-only");
            if (!(object instanceof ObjectReference))
                throw new IllegalArgumentException("Object reference expected");
            return fieldSlot((ObjectReference) object, node.op.substring(6));
        }
        if (node.op.equals("index")) {
            Value value = eval(node.children.get(0));
            if (!(value instanceof ArrayReference))
                throw new IllegalArgumentException("Array reference expected");
            ArrayReference array = (ArrayReference) value;
            long idx = integer(eval(node.children.get(1)));
            if (idx < 0 || idx >= array.length())
                throw new IllegalArgumentException("Array index out of range");
            int index = (int) idx;
            return new Slot() {
                public Value get() {
                    return array.getValue(index);
                }

                public String type() {
                    return ((ArrayType) array.referenceType()).componentTypeName();
                }

                public void put(Value value) throws Exception {
                    array.setValue(index, value);
                }
            };
        }
        throw new IllegalArgumentException("Writable local, field or array element expected");
    }

    private Value write(Slot slot, Value value) throws Exception {
        Value converted = JdiExpression.convert(vm, value, slot.type());
        slot.put(converted);
        Value actual = slot.get();
        if (!Objects.equals(converted, actual))
            throw new IllegalStateException("Write readback mismatch");
        return actual;
    }

    private Value eval(Node n) throws Exception {
        String op = n.op;
        if (op.startsWith("atom:")) return atom(op.substring(5), n);
        if (op.startsWith("field:") || op.startsWith("safe:")) {
            Value v = eval(n.children.get(0));
            String name = op.substring(op.indexOf(':') + 1);
            if (v == null && op.startsWith("safe:")) return null;
            if (v instanceof ArrayReference && name.equals("length"))
                return vm.mirrorOf(((ArrayReference) v).length());
            if (!(v instanceof ObjectReference))
                throw new IllegalArgumentException("Object reference expected");
            return fieldSlot((ObjectReference) v, name).get();
        }
        if (op.equals("index")) return slot(n).get();
        if (n.writes()
                && Set.of("=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=").contains(op)) {
            Slot target = slot(n.children.get(0));
            Value old = target.get(), right = eval(n.children.get(1));
            return write(
                    target, op.equals("=") ? right : operation(op.substring(0, 1), old, right));
        }
        if (op.startsWith("pre") || op.startsWith("post")) {
            Slot target = slot(n.children.get(0));
            Value old = target.get();
            Value actual =
                    write(target, operation(op.endsWith("++") ? "+" : "-", old, vm.mirrorOf(1L)));
            return op.startsWith("post") ? old : actual;
        }
        Value left = eval(n.children.get(0));
        if (op.equals("&&")) return vm.mirrorOf(bool(left) && bool(eval(n.children.get(1))));
        if (op.equals("||")) return vm.mirrorOf(bool(left) || bool(eval(n.children.get(1))));
        if (op.equals("elvis")) return left != null ? left : eval(n.children.get(1));
        if (op.equals("ternary")) return eval(n.children.get(bool(left) ? 1 : 2));
        if (op.equals("unary!")) return vm.mirrorOf(!bool(left));
        if (op.equals("unary~")) return vm.mirrorOf(~integer(left));
        if (op.equals("unary+")) {
            numeric(left);
            return left;
        }
        if (op.equals("unary-"))
            return floating(left) ? vm.mirrorOf(-numeric(left)) : vm.mirrorOf(-integer(left));
        return operation(op, left, eval(n.children.get(1)));
    }

    private Value atom(String token, Node n) throws Exception {
        if (token.equals("null")) return null;
        if (token.equals("true") || token.equals("false"))
            return vm.mirrorOf(Boolean.parseBoolean(token));
        if (token.equals("this")) return frame.thisObject();
        if (token.startsWith("\"") || token.startsWith("'")) {
            String text = unquote(token);
            if (token.startsWith("'")) {
                if (text.length() != 1)
                    throw new IllegalArgumentException("One character expected");
                return vm.mirrorOf(text.charAt(0));
            }
            return vm.mirrorOf(text);
        }
        if (Character.isDigit(token.charAt(0)) || token.startsWith(".")) {
            String s = token.replace("_", "");
            if (s.matches("0[xX].*"))
                return vm.mirrorOf(Long.parseLong(s.replaceFirst("[lL]$", "").substring(2), 16));
            if (s.matches("0[bB].*"))
                return vm.mirrorOf(Long.parseLong(s.replaceFirst("[lL]$", "").substring(2), 2));
            boolean decimal = s.matches(".*[.eEfFdD].*");
            s = s.replaceFirst("[fFdDlL]$", "");
            return decimal ? vm.mirrorOf(Double.parseDouble(s)) : vm.mirrorOf(Long.parseLong(s));
        }
        return slot(n).get();
    }

    private static String unquote(String token) {
        StringBuilder out = new StringBuilder();
        for (int i = 1; i < token.length() - 1; i++) {
            char c = token.charAt(i);
            if (c == '\\') {
                c = token.charAt(++i);
                if (c == 'u') {
                    out.append((char) Integer.parseInt(token.substring(i + 1, i + 5), 16));
                    i += 4;
                    continue;
                }
                switch (c) {
                    case 'n':
                        c = '\n';
                        break;
                    case 'r':
                        c = '\r';
                        break;
                    case 't':
                        c = '\t';
                        break;
                    case 'b':
                        c = '\b';
                        break;
                    case 'f':
                        c = '\f';
                        break;
                    case '\\':
                    case '\"':
                    case '\'':
                        break;
                    default:
                        throw new IllegalArgumentException("Unsupported escape");
                }
            }
            out.append(c);
        }
        return out.toString();
    }

    private static boolean bool(Value value) {
        if (!(value instanceof BooleanValue))
            throw new IllegalArgumentException("Boolean expected");
        return ((BooleanValue) value).value();
    }

    private static boolean floating(Value v) {
        return v instanceof FloatValue || v instanceof DoubleValue;
    }

    private static double numeric(Value v) {
        if (!(v instanceof PrimitiveValue) || v instanceof BooleanValue)
            throw new IllegalArgumentException("Numeric expected");
        return ((PrimitiveValue) v).doubleValue();
    }

    private static long integer(Value v) {
        numeric(v);
        if (floating(v)) throw new IllegalArgumentException("Integral operand expected");
        return ((PrimitiveValue) v).longValue();
    }

    private static String text(Value v) {
        return v == null
                ? "null"
                : v instanceof StringReference
                        ? ((StringReference) v).value()
                        : v instanceof ObjectReference
                                ? v.type().name() + "@" + ((ObjectReference) v).uniqueID()
                                : v.toString();
    }

    private Value operation(String op, Value a, Value b) {
        if (op.equals("+") && (a instanceof StringReference || b instanceof StringReference))
            return vm.mirrorOf(text(a) + text(b));
        if (op.equals("==") || op.equals("!=")) {
            boolean equal = Objects.equals(a, b);
            if (a instanceof PrimitiveValue
                    && b instanceof PrimitiveValue
                    && !(a instanceof BooleanValue)
                    && !(b instanceof BooleanValue))
                equal =
                        floating(a) || floating(b)
                                ? numeric(a) == numeric(b)
                                : integer(a) == integer(b);
            return vm.mirrorOf(op.equals("==") ? equal : !equal);
        }
        if (Set.of("&", "|", "^").contains(op)
                && a instanceof BooleanValue
                && b instanceof BooleanValue)
            return vm.mirrorOf(
                    op.equals("&")
                            ? bool(a) & bool(b)
                            : op.equals("|") ? bool(a) | bool(b) : bool(a) ^ bool(b));
        if (Set.of("&", "|", "^", "<<", ">>", ">>>").contains(op)) {
            long x = integer(a), y = integer(b);
            switch (op) {
                case "&":
                    return vm.mirrorOf(x & y);
                case "|":
                    return vm.mirrorOf(x | y);
                case "^":
                    return vm.mirrorOf(x ^ y);
                case "<<":
                    return vm.mirrorOf(x << y);
                case ">>":
                    return vm.mirrorOf(x >> y);
                default:
                    return vm.mirrorOf(x >>> y);
            }
        }
        boolean fp = floating(a) || floating(b);
        if (Set.of("<", ">", "<=", ">=").contains(op)) {
            if (!fp) {
                long x = integer(a), y = integer(b);
                return vm.mirrorOf(
                        op.equals("<")
                                ? x < y
                                : op.equals(">") ? x > y : op.equals("<=") ? x <= y : x >= y);
            }
            double x = numeric(a), y = numeric(b);
            return vm.mirrorOf(
                    op.equals("<")
                            ? x < y
                            : op.equals(">") ? x > y : op.equals("<=") ? x <= y : x >= y);
        }
        if (fp) {
            double x = numeric(a), y = numeric(b);
            switch (op) {
                case "+":
                    return vm.mirrorOf(x + y);
                case "-":
                    return vm.mirrorOf(x - y);
                case "*":
                    return vm.mirrorOf(x * y);
                case "/":
                    return vm.mirrorOf(x / y);
                case "%":
                    return vm.mirrorOf(x % y);
            }
        } else {
            long x = integer(a), y = integer(b);
            switch (op) {
                case "+":
                    return vm.mirrorOf(x + y);
                case "-":
                    return vm.mirrorOf(x - y);
                case "*":
                    return vm.mirrorOf(x * y);
                case "/":
                    return vm.mirrorOf(x / y);
                case "%":
                    return vm.mirrorOf(x % y);
            }
        }
        throw new IllegalArgumentException("Unsupported operator: " + op);
    }
}
