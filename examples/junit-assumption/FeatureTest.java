package demo;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;
class FeatureTest {
    @Test void alwaysPass() {}
    @Test void requiresFeature() {
        Assumptions.assumeTrue(Boolean.getBoolean("agentproof.demo.enabled"));
    }
}
