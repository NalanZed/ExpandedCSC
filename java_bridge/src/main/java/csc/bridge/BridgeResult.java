package csc.bridge;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;

/**
 * Unified result type from Python bridge operations.
 * Replaces PSTPV's TBFVResult with a simplified version for CSC.
 */
public class BridgeResult {
    private static final ObjectMapper MAPPER = new ObjectMapper();

    private int status;
    private String counter_example;
    private String path_constrain;
    private String dt;
    private int exec_time_ms;
    private int verify_time_ms;

    public BridgeResult() {}

    public BridgeResult(int status, String counter_example, String path_constrain, String dt) {
        this.status = status;
        this.counter_example = counter_example;
        this.path_constrain = path_constrain;
        this.dt = dt;
    }

    public BridgeResult(int status, String counter_example, String path_constrain) {
        this(status, counter_example, path_constrain, "");
    }

    public String toJson() {
        try {
            return MAPPER.writeValueAsString(this);
        } catch (JsonProcessingException e) {
            throw new RuntimeException(e);
        }
    }

    public int getStatus() { return status; }
    public void setStatus(int status) { this.status = status; }
    public String getCounter_example() { return counter_example; }
    public void setCounter_example(String counter_example) { this.counter_example = counter_example; }
    public String getPath_constrain() { return path_constrain; }
    public void setPath_constrain(String path_constrain) { this.path_constrain = path_constrain; }
    public String getDt() { return dt; }
    public void setDt(String dt) { this.dt = dt; }
    public int getExec_time_ms() { return exec_time_ms; }
    public void setExec_time_ms(int exec_time_ms) { this.exec_time_ms = exec_time_ms; }
    public int getVerify_time_ms() { return verify_time_ms; }
    public void setVerify_time_ms(int verify_time_ms) { this.verify_time_ms = verify_time_ms; }
}
