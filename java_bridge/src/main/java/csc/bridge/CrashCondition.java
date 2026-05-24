package csc.bridge;

import java.util.HashMap;
import java.util.Map;

/**
 * Crash/danger condition data class.
 * When the params do not satisfy D, the program will not crash.
 */
public class CrashCondition {
    private String D;
    Map<String, String> varsMap = new HashMap<>();

    public CrashCondition() {}

    public CrashCondition(String crashCondition) {
        this.D = crashCondition;
    }

    public void addVar(String varName, String varType) {
        varsMap.put(varName, varType);
    }

    public String getD() { return D; }
    public void setD(String D) { this.D = D; }
    public Map<String, String> getVarsMap() { return varsMap; }
    public void setVarsMap(Map<String, String> varsMap) { this.varsMap = varsMap; }
}
