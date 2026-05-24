package csc.bridge;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * JSON-serializable verification unit for the Python bridge.
 */
public class SpecUnit {
    private static final ObjectMapper MAPPER = new ObjectMapper();

    private String program;
    private String T;
    private String D;
    private List<String> pre_constrains;
    private Map<String, String> temp_var_types = new HashMap<>();

    public SpecUnit() {}

    public SpecUnit(String program, String T, String D, List<String> pre_constrains,
                    Map<String, String> temp_var_types) {
        this.program = program;
        this.T = T;
        this.D = D;
        this.pre_constrains = pre_constrains;
        this.temp_var_types = temp_var_types;
    }

    public String toJson() {
        try {
            return MAPPER.writeValueAsString(this);
        } catch (JsonProcessingException e) {
            throw new RuntimeException(e);
        }
    }

    public String getProgram() { return program; }
    public void setProgram(String program) { this.program = program; }
    public String getT() { return T; }
    public void setT(String T) { this.T = T; }
    public String getD() { return D; }
    public void setD(String D) { this.D = D; }
    public List<String> getPre_constrains() { return pre_constrains; }
    public void setPre_constrains(List<String> pre_constrains) { this.pre_constrains = pre_constrains; }
    public Map<String, String> getTemp_var_types() { return temp_var_types; }
    public void setTemp_var_types(Map<String, String> temp_var_types) { this.temp_var_types = temp_var_types; }
}
