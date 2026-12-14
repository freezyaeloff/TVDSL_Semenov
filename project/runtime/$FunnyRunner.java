import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.Arrays;

public final class $FunnyRunner {
    public static void main(String[] args) throws Throwable {
        Class<?> module = Class.forName(args[0]);
        for (Method method : module.getDeclaredMethods()) {
            if (method.getName().equals(args[1])) {
                invoke(method, args);
                return;
            }
        }
        throw new NoSuchMethodException(args[0] + "." + args[1]);
    }

    private static void invoke(Method method, String[] args) throws Throwable {
        Class<?>[] types = method.getParameterTypes();
        Object[] values = new Object[types.length];
        for (int i = 0; i < types.length; i++) {
            String argument = args[i + 2];
            if (types[i] == int.class) {
                values[i] = Integer.parseInt(argument);
            } else {
                String[] items = argument.isEmpty() ? new String[0] : argument.split(",");
                int[] array = new int[items.length];
                for (int j = 0; j < items.length; j++) {
                    array[j] = Integer.parseInt(items[j]);
                }
                values[i] = ImmutableIntArray.of(array);
            }
        }

        Object result;
        try {
            result = method.invoke(null, values);
        } catch (InvocationTargetException error) {
            throw error.getCause();
        }
        if (result instanceof ImmutableIntArray) {
            ImmutableIntArray array = (ImmutableIntArray) result;
            int[] items = new int[array.length()];
            for (int i = 0; i < items.length; i++) {
                items[i] = array.get(i);
            }
            result = items;
        }
        System.out.println(result instanceof int[] ? Arrays.toString((int[]) result) : result);
    }
}
