import dev.openfeature.sdk.*;
import io.opentelemetry.api.trace.Span;
import java.util.Map;

// Diagnostic entry point. Only observes completed evaluations and lifecycle events.
public class Observe implements Hook<Boolean> {
    public static void main(String[] args) throws Exception {
        OpenFeatureAPI api = OpenFeatureAPI.getInstance();
        api.addHooks(new Observe());
        for (ProviderEvent event : ProviderEvent.values()) {
            api.on(event, details -> System.out.println("LIFECYCLE " + event + " " + details.getFlagsChanged()));
        }
        Class.forName("oteldemo.AdService").getMethod("main", String[].class).invoke(null, (Object) args);
    }

    public void after(HookContext<Boolean> context, FlagEvaluationDetails<Boolean> result,
                      Map<String, Object> hints) {
        if ("adFailure".equals(result.getFlagKey())) {
            System.out.println("EVAL " + Span.current().getSpanContext().getTraceId()
                    + " " + result.getValue() + " " + result.getReason());
        }
    }

    public void error(HookContext<Boolean> context, Exception error, Map<String, Object> hints) {
        if ("adFailure".equals(context.getFlagKey())) {
            System.out.println("EVAL_ERROR " + Span.current().getSpanContext().getTraceId()
                    + " " + error.getClass().getSimpleName());
        }
    }
}
