package csc.bridge;

import com.github.javaparser.JavaParser;
import com.github.javaparser.ast.CompilationUnit;
import com.github.javaparser.ast.body.ClassOrInterfaceDeclaration;
import com.github.javaparser.ast.body.MethodDeclaration;
import com.github.javaparser.ast.body.Parameter;
import com.github.javaparser.ast.expr.MethodCallExpr;

import java.util.*;

/**
 * Builds synthetic main() methods for sliced/test programs.
 *
 * The main method initializes parameters with concrete values (from CSC/Z3
 * or defaults) and calls the target static method.
 */
public class MainMethodBuilder {

    /**
     * Build a main() method string that calls the target method with given parameter values.
     *
     * @param ssmp       The sliced/processed Java source (no main method).
     * @param testCaseMap Parameter name -> value mapping, or null for defaults.
     * @return A complete "public static void main(String[] args) { ... }" string.
     */
    public static String buildMainString(String ssmp, Map<String, String> testCaseMap) {
        String defaultMainMethod = "public static void main(String[] args) {\n    System.out.println(\"Default main method\");\n}";
        try {
            if (ssmp == null || ssmp.isEmpty()) return defaultMainMethod;

            JavaParser parser = new JavaParser();
            var parseResult = parser.parse(ssmp);
            if (!parseResult.isSuccessful()) return defaultMainMethod;

            CompilationUnit cu = parseResult.getResult().get();
            if (cu == null || cu.getTypes().isEmpty()) return defaultMainMethod;

            String className = cu.getTypes().get(0).getNameAsString();
            MethodDeclaration md = Instrumenter.hasMultipleMethods(ssmp)
                    ? findTopLevelMethod(ssmp) : getFirstStaticMethod(ssmp);

            if (md == null) return defaultMainMethod;

            List<Parameter> parameters = md.getParameters();
            StringBuilder builder = new StringBuilder();
            builder.append("public static void main(String[] args) {\n");

            if (parameters != null) {
                for (Parameter parameter : parameters) {
                    String value = null;
                    if (testCaseMap != null) {
                        value = testCaseMap.get(parameter.getName().asString());
                    }
                    if (value == null) {
                        value = getDefaultValueOfType(parameter.getTypeAsString());
                    }
                    if ("char".equals(parameter.getTypeAsString())) {
                        value = "'" + value + "'";
                    }
                    if ("float".equals(parameter.getTypeAsString())) {
                        value = value + "f";
                    }
                    builder.append(parameter.getTypeAsString())
                            .append(" ")
                            .append(parameter.getNameAsString())
                            .append(" = ")
                            .append(value)
                            .append(";\n");
                }
            }
            if (!md.getType().isVoidType()) {
                builder.append("    ").append(md.getType()).append(" result = ");
            }

            builder.append(className).append(".").append(md.getNameAsString()).append("(");
            for (int i = 0; i < parameters.size(); i++) {
                if (i > 0) builder.append(", ");
                builder.append(parameters.get(i).getNameAsString());
            }
            builder.append(");\n");
            if (!md.getType().isVoidType()) {
                builder.append("    System.out.println(\"Result: \" + result);\n");
            }
            builder.append("}");
            return builder.toString();
        } catch (Exception e) {
            System.out.println("Error generating main method, returning default: " + e.getMessage());
            return defaultMainMethod;
        }
    }

    /**
     * Insert a main method string into a Java class before the final closing brace.
     */
    public static String insertMainMdInSSMP(String ssmp, String mainMd) {
        JavaParser parser = new JavaParser();
        CompilationUnit cu = parser.parse(ssmp).getResult().get();
        String className = cu.getTypes().get(0).getNameAsString();
        Optional<ClassOrInterfaceDeclaration> classOpt = cu.getClassByName(className);
        MethodDeclaration mainMethodDec = parser.parseMethodDeclaration(mainMd).getResult().get();
        classOpt.get().addMember(mainMethodDec);
        return cu.toString();
    }

    /**
     * Get the first static method (excluding main) from a Java program.
     */
    public static MethodDeclaration getFirstStaticMethod(String program) {
        JavaParser parser = new JavaParser();
        CompilationUnit cu = parser.parse(program).getResult().get();
        return cu.findAll(MethodDeclaration.class).stream()
                .filter(m -> m.isStatic() && !m.getNameAsString().equals("main"))
                .findFirst().orElse(null);
    }

    /**
     * Find the top-level method (the one not called by any other method).
     */
    public static MethodDeclaration findTopLevelMethod(String program) {
        try {
            JavaParser parser = new JavaParser();
            CompilationUnit cu = parser.parse(program).getResult().get();
            List<MethodDeclaration> methods = cu.findAll(MethodDeclaration.class);

            // Collect all method calls within each method
            Set<String> calledMethods = new HashSet<>();
            for (MethodDeclaration md : methods) {
                if (md.getBody().isPresent()) {
                    List<MethodCallExpr> calls = md.getBody().get().findAll(MethodCallExpr.class);
                    for (MethodCallExpr call : calls) {
                        calledMethods.add(call.getNameAsString());
                    }
                }
            }

            // The top-level method is the one not called by others
            for (MethodDeclaration md : methods) {
                if (!md.getNameAsString().equals("main") && !calledMethods.contains(md.getNameAsString())) {
                    return md;
                }
            }

            // Fallback: first non-main static method
            return getFirstStaticMethod(program);
        } catch (Exception e) {
            return getFirstStaticMethod(program);
        }
    }

    /**
     * Get a default value for a Java primitive type.
     */
    public static String getDefaultValueOfType(String type) {
        switch (type) {
            case "int": case "short": case "byte": case "long":
                return "1";
            case "float": case "double":
                return "1.0";
            case "char":
                return "a";
            case "boolean":
                return "true";
            default:
                return "1";
        }
    }
}
