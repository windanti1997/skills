import com.sun.jdi.*;

/** Expression facade with strict typed writes; never invokes target methods. */
public final class JdiExpression {
    private final JdiParser parser;

    /** Bind this facade to one confirmed suspended frame. */
    public JdiExpression(VirtualMachine vm, StackFrame frame) {
        parser = new JdiParser(vm, frame);
    }

    /** Evaluate one expression; writes are enabled by default. */
    public Value evaluate(String source) throws Exception {
        return parser.evaluate(source, false);
    }

    /** Evaluate conditions and log templates without any writes. */
    public Value evaluateReadOnly(String source) throws Exception {
        return parser.evaluate(source, true);
    }

    /** Write and verify a local, field or array element. */
    public Value[] assign(String target, String source) throws Exception {
        return parser.assign(target, source);
    }

    /** Convert only compatible values, rejecting primitive nulls and lossy integer writes. */
    public static Value convert(VirtualMachine vm, Value value, String type) {
        boolean primitive =
                java.util.Set.of(
                                "boolean", "byte", "short", "char", "int", "long", "float",
                                "double")
                        .contains(type);
        if (!primitive) {
            if (value == null || value instanceof ObjectReference) return value;
            throw new IllegalArgumentException("Object reference expected for " + type);
        }
        if (value == null)
            throw new IllegalArgumentException("Cannot assign null to primitive " + type);
        if (type.equals("boolean")) {
            if (!(value instanceof BooleanValue))
                throw new IllegalArgumentException("Boolean expected");
            return value;
        }
        if (!(value instanceof PrimitiveValue) || value instanceof BooleanValue)
            throw new IllegalArgumentException("Numeric expected for " + type);
        PrimitiveValue v = (PrimitiveValue) value;
        double d = v.doubleValue();
        if (type.equals("double")) return vm.mirrorOf(d);
        if (type.equals("float")) {
            if (Double.isFinite(d) && Math.abs(d) > Float.MAX_VALUE)
                throw new IllegalArgumentException("Float out of range");
            return vm.mirrorOf((float) d);
        }
        boolean floating = value instanceof FloatValue || value instanceof DoubleValue;
        if (floating
                && (!Double.isFinite(d) || d != Math.rint(d) || d < -0x1.0p63 || d >= 0x1.0p63))
            throw new IllegalArgumentException("Fractional integer or value out of range");
        long n = v.longValue();
        switch (type) {
            case "long":
                return vm.mirrorOf(n);
            case "int":
                if (n >= Integer.MIN_VALUE && n <= Integer.MAX_VALUE) return vm.mirrorOf((int) n);
                break;
            case "short":
                if (n >= Short.MIN_VALUE && n <= Short.MAX_VALUE) return vm.mirrorOf((short) n);
                break;
            case "byte":
                if (n >= Byte.MIN_VALUE && n <= Byte.MAX_VALUE) return vm.mirrorOf((byte) n);
                break;
            case "char":
                if (n >= Character.MIN_VALUE && n <= Character.MAX_VALUE)
                    return vm.mirrorOf((char) n);
                break;
        }
        throw new IllegalArgumentException("Integer out of range for " + type);
    }
}
