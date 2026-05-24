package csc.bridge;

import com.github.javaparser.JavaParser;
import com.github.javaparser.StaticJavaParser;
import com.github.javaparser.ParseResult;
import com.github.javaparser.ast.CompilationUnit;
import com.github.javaparser.ast.Node;
import com.github.javaparser.ast.NodeList;
import com.github.javaparser.ast.body.MethodDeclaration;
import com.github.javaparser.ast.body.Parameter;
import com.github.javaparser.ast.body.VariableDeclarator;
import com.github.javaparser.ast.comments.Comment;
import com.github.javaparser.ast.expr.*;
import com.github.javaparser.ast.stmt.*;
import com.github.javaparser.ast.type.Type;
import com.github.javaparser.ast.visitor.ModifierVisitor;
import com.github.javaparser.ast.visitor.Visitable;
import com.github.javaparser.ast.visitor.VoidVisitorAdapter;

import java.util.*;

/**
 * Code instrumentation for execution path tracing.
 *
 * Merges ExecutionPathPrinter + CrossMethodInstrumenter from PSTPV-v2
 * into a single utility class. Injects print statements that trace:
 *   - Function inputs
 *   - Variable assignments
 *   - If/else conditions and evaluation results
 *   - Loop entry/exit conditions
 *   - Return values
 *   - Null pointer state
 *   - Cross-method PARAM_MAP and RETURN_VALUE bindings
 */
public class Instrumenter {

    // ======================== Main entry ========================

    /**
     * Add all print instrumentation to a Java program.
     * Inject in order: method-begin, if-stmts, assignments, variable-decls,
     * return-stmts, for-loops, while-loops, do-while-loops, null-pointer.
     * Also applies cross-method instrumentation if multiple methods detected.
     */
    public static String addPrintStmt(String code) {
        String c0 = removeAllComments(code);
        String c1 = addPrintStmtAtMethodBegin(c0);
        String c2 = addPrintStmtForIfStmt(c1);
        String c3 = addPrintStmtForAssignStmt(c2);
        String c4 = addPrintStmtForVariableDeclarationExpr(c3);

        boolean isMultiMethod = hasMultipleMethods(code);
        String c5;
        if (isMultiMethod) {
            c5 = addPrintStmtForReturnStmtMultiMethod(c4);
        } else {
            c5 = addPrintStmtForReturnStmt(c4);
        }

        String c6 = addPrintStmtForForLoopStmt(c5);
        String c7 = addPrintForWhileLoopStmt(c6);
        String c8 = addPrintForDoWhileLoopStmt(c7);
        String c9 = addPrintStmtForNullPointer(c8);

        // Cross-method instrumentation
        if (isMultiMethod) {
            c9 = instrumentMethodCalls(c9);
        }

        return c9;
    }

    // ======================== Multi-method detection ========================

    public static boolean hasMultipleMethods(String code) {
        try {
            CompilationUnit cu = new JavaParser().parse(code).getResult().get();
            List<MethodDeclaration> methods = cu.findAll(MethodDeclaration.class);
            long nonMainMethodCount = methods.stream()
                .filter(m -> !m.getNameAsString().equals("main"))
                .count();
            return nonMainMethodCount > 1;
        } catch (Exception e) {
            return false;
        }
    }

    // ======================== Comment removal ========================

    public static String removeAllComments(String code) {
        CompilationUnit cu = StaticJavaParser.parse(code);
        cu.getAllContainedComments().forEach(Comment::remove);
        return cu.toString();
    }

    // ======================== If-statement instrumentation ========================

    public static String addPrintStmtForIfStmt(String code) {
        CompilationUnit cu = new JavaParser().parse(code).getResult().get();
        ModifierVisitor<Void> modifierVisitor = new ModifierVisitor<>() {
            @Override
            public IfStmt visit(IfStmt ifStmt, Void arg) {
                if (ifStmt.getThenStmt() instanceof IfStmt) {
                    ifStmt.setThenStmt(visit(ifStmt.getThenStmt().asIfStmt(), arg));
                } else if (ifStmt.getThenStmt() instanceof BlockStmt) {
                    BlockStmt thenBlock = ifStmt.getThenStmt().asBlockStmt();
                    NodeList<Statement> newStatements = new NodeList<>();
                    for (Statement stmt : thenBlock.getStatements()) {
                        if (stmt instanceof IfStmt) {
                            newStatements.add(visit(stmt.asIfStmt(), arg));
                        } else {
                            newStatements.add(stmt);
                        }
                    }
                    thenBlock.setStatements(newStatements);
                }
                return handleIfElseChain(ifStmt, this);
            }
        };
        cu.accept(modifierVisitor, null);
        return cu.toString();
    }

    // ======================== Assignment instrumentation ========================

    public static String addPrintStmtForAssignStmt(String code) {
        CompilationUnit cu = new JavaParser().parse(code).getResult().get();
        cu.accept(new ModifierVisitor<Void>() {
            @Override
            public Visitable visit(ExpressionStmt stmt, Void arg) {
                Expression expr = stmt.getExpression();
                if (expr.isAssignExpr()) {
                    AssignExpr assignExpr = expr.asAssignExpr();
                    String op = assignExpr.getOperator().asString();
                    String varName = assignExpr.getTarget().toString();
                    Expression value = assignExpr.getValue();
                    Expression innerValue = value;

                    boolean isReferenceVar = cu.findAll(VariableDeclarationExpr.class).stream()
                            .filter(vde -> vde.getVariables().stream()
                                    .anyMatch(v -> v.getNameAsString().equals(varName)))
                            .anyMatch(vde -> !vde.getElementType().isPrimitiveType());
                    if (isReferenceVar) {
                        return super.visit(stmt, arg);
                    }

                    while (innerValue.isEnclosedExpr()) {
                        innerValue = innerValue.asEnclosedExpr().getInner();
                    }

                    if (innerValue.isConditionalExpr()) {
                        Statement[] conditionPrintStmts = generateConditionExprPrintStmt(varName, innerValue.asConditionalExpr());
                        Statement printStmtTrue = conditionPrintStmts[0];
                        Statement printStmtFalse = conditionPrintStmts[1];
                        Optional<Node> parentNode = stmt.getParentNode();
                        if (parentNode.isEmpty()) return super.visit(stmt, arg);
                        if (parentNode.get() instanceof BlockStmt) {
                            int index = ((BlockStmt) parentNode.get()).asBlockStmt().getStatements().indexOf(stmt);
                            ((BlockStmt) parentNode.get()).asBlockStmt().addStatement(index + 1, printStmtTrue);
                            ((BlockStmt) parentNode.get()).asBlockStmt().addStatement(index + 1, printStmtFalse);
                        } else if (parentNode.get() instanceof SwitchEntry) {
                            int index = ((SwitchEntry) parentNode.get()).getStatements().indexOf(stmt);
                            ((SwitchEntry) parentNode.get()).addStatement(index + 1, printStmtTrue);
                            ((SwitchEntry) parentNode.get()).addStatement(index + 1, printStmtFalse);
                        }
                    } else {
                        if (op.equals("+=")) {
                            value = new BinaryExpr(new NameExpr(varName), value, BinaryExpr.Operator.PLUS);
                        } else if (op.equals("-=")) {
                            value = new BinaryExpr(new NameExpr(varName), value, BinaryExpr.Operator.MINUS);
                        } else if (op.equals("/=")) {
                            value = new BinaryExpr(new NameExpr(varName), value, BinaryExpr.Operator.DIVIDE);
                        } else if (op.equals("*=")) {
                            value = new BinaryExpr(new NameExpr(varName), value, BinaryExpr.Operator.MULTIPLY);
                        }
                        String valueStr = value.toString().replace("(char)", "").replace("(long)", "")
                                .replace("(int)", "").replace("(double)", "").replace("(float)", "");
                        if (valueStr.startsWith("-")) {
                            valueStr = valueStr.substring(1);
                            valueStr = "-" + "(" + valueStr + ")";
                        } else {
                            valueStr = "(" + valueStr + ")";
                        }
                        EnclosedExpr varNameExpr = new EnclosedExpr(new NameExpr(varName));
                        Statement printStmt = new ExpressionStmt(new MethodCallExpr(
                                new NameExpr("System.out"),
                                "println",
                                NodeList.nodeList(new BinaryExpr(
                                        new StringLiteralExpr(varName + " = " + valueStr + ", current value of " + varName + ": "),
                                        varNameExpr,
                                        BinaryExpr.Operator.PLUS
                                ))
                        ));

                        Optional<Node> parentNode = stmt.getParentNode();
                        if (parentNode.isEmpty()) return super.visit(stmt, arg);
                        if (parentNode.get() instanceof BlockStmt) {
                            int index = ((BlockStmt) parentNode.get()).asBlockStmt().getStatements().indexOf(stmt);
                            ((BlockStmt) parentNode.get()).asBlockStmt().addStatement(index + 1, printStmt);
                        } else if (parentNode.get() instanceof SwitchEntry) {
                            int index = ((SwitchEntry) parentNode.get()).getStatements().indexOf(stmt);
                            ((SwitchEntry) parentNode.get()).addStatement(index + 1, printStmt);
                        }
                    }
                }
                return super.visit(stmt, arg);
            }
        }, null);
        return cu.toString();
    }

    // ======================== Variable declaration instrumentation ========================

    public static String addPrintStmtForVariableDeclarationExpr(String code) {
        CompilationUnit cu = new JavaParser().parse(code).getResult().get();
        cu.accept(new ModifierVisitor<Void>() {
            @Override
            public Visitable visit(ExpressionStmt stmt, Void arg) {
                Expression expr = stmt.getExpression();
                if (expr.isVariableDeclarationExpr() && expr.asVariableDeclarationExpr().getCommonType().isPrimitiveType()) {
                    VariableDeclarationExpr varDecl = expr.asVariableDeclarationExpr();
                    varDecl.getVariables().forEach(var -> {
                        if (var.getInitializer().isPresent()) {
                            String varName = var.getNameAsString();
                            String value = var.getInitializer().get().isAssignExpr()
                                    ? var.getInitializer().get().asAssignExpr().getValue().toString()
                                    : var.getInitializer().get().toString();
                            value = "(" + value + ")";
                            Statement printStmt = new ExpressionStmt(new MethodCallExpr(
                                    new NameExpr("System.out"),
                                    "println",
                                    NodeList.nodeList(new BinaryExpr(
                                            new StringLiteralExpr(varName + " = " + value + ", current value of " + varName + ": "),
                                            new EnclosedExpr(new NameExpr(varName)),
                                            BinaryExpr.Operator.PLUS
                                    ))
                            ));
                            Optional<Node> parentNode = stmt.getParentNode();
                            if (parentNode.isPresent() && parentNode.get() instanceof BlockStmt) {
                                int index = ((BlockStmt) parentNode.get()).asBlockStmt().getStatements().indexOf(stmt);
                                ((BlockStmt) parentNode.get()).asBlockStmt().addStatement(index + 1, printStmt);
                            }
                        }
                    });
                }
                return super.visit(stmt, arg);
            }
        }, null);
        return cu.toString();
    }

    // ======================== Method-begin instrumentation ========================

    public static String addPrintStmtAtMethodBegin(String code) {
        CompilationUnit cu = new JavaParser().parse(code).getResult().get();
        cu.accept(new ModifierVisitor<Void>() {
            @Override
            public Visitable visit(MethodDeclaration md, Void arg) {
                if (md.isStatic() && !md.getNameAsString().equals("main")) {
                    for (Parameter param : md.getParameters()) {
                        String type = param.getType().toString();
                        Statement printStmt = new ExpressionStmt(new MethodCallExpr(
                                new NameExpr("System.out"),
                                "println",
                                NodeList.nodeList(new BinaryExpr(
                                        new StringLiteralExpr("Function input " + type + " parameter " + param.getName() + " = "),
                                        new EnclosedExpr(new NameExpr(param.getNameAsString())),
                                        BinaryExpr.Operator.PLUS
                                ))
                        ));
                        if (md.getBody().isPresent()) {
                            BlockStmt body = md.getBody().get();
                            body.addStatement(0, printStmt);
                        }
                    }
                }
                return super.visit(md, arg);
            }
        }, null);
        return cu.toString();
    }

    // ======================== Return-statement instrumentation ========================

    public static String addPrintStmtForReturnStmt(String code) {
        CompilationUnit cu = new JavaParser().parse(code).getResult().get();
        cu.accept(new ModifierVisitor<Void>() {
            @Override
            public Visitable visit(ReturnStmt stmt, Void arg) {
                Optional<Node> parentNode = stmt.getParentNode();
                if (parentNode.isEmpty()) return super.visit(stmt, arg);
                Optional<Expression> returnExpr = stmt.getExpression();
                if (!returnExpr.isPresent()) return super.visit(stmt, arg);
                Expression innerValue = returnExpr.get();
                while (innerValue.isEnclosedExpr()) {
                    innerValue = innerValue.asEnclosedExpr().getInner();
                }
                if (innerValue.isConditionalExpr()) {
                    Statement[] conditionPrintStmts = generateConditionExprPrintStmt("return_value", innerValue.asConditionalExpr());
                    if (parentNode.get() instanceof BlockStmt) {
                        int index = ((BlockStmt) parentNode.get()).asBlockStmt().getStatements().indexOf(stmt);
                        ((BlockStmt) parentNode.get()).addStatement(index, conditionPrintStmts[1]);
                        ((BlockStmt) parentNode.get()).addStatement(index, conditionPrintStmts[0]);
                    }
                } else {
                    Statement printStmt = generateReturnValuePrintStmt(stmt);
                    if (parentNode.get() instanceof BlockStmt) {
                        int index = ((BlockStmt) parentNode.get()).asBlockStmt().getStatements().indexOf(stmt);
                        ((BlockStmt) parentNode.get()).addStatement(index, printStmt);
                    } else if (parentNode.get() instanceof SwitchEntry) {
                        int index = ((SwitchEntry) parentNode.get()).getStatements().indexOf(stmt);
                        ((SwitchEntry) parentNode.get()).addStatement(index, printStmt);
                    }
                }
                return super.visit(stmt, arg);
            }
        }, null);
        return cu.toString();
    }

    public static String addPrintStmtForReturnStmtMultiMethod(String code) {
        CompilationUnit cu = new JavaParser().parse(code).getResult().get();
        cu.accept(new ModifierVisitor<Void>() {
            @Override
            public Visitable visit(ReturnStmt stmt, Void arg) {
                Optional<Node> parentNode = stmt.getParentNode();
                if (parentNode.isEmpty()) return super.visit(stmt, arg);
                Optional<MethodDeclaration> methodDecl = stmt.findAncestor(MethodDeclaration.class);
                if (!methodDecl.isPresent()) return super.visit(stmt, arg);
                String methodName = methodDecl.get().getNameAsString();
                Optional<Expression> returnExpr = stmt.getExpression();
                if (!returnExpr.isPresent()) return super.visit(stmt, arg);
                Expression innerValue = returnExpr.get();
                while (innerValue.isEnclosedExpr()) {
                    innerValue = innerValue.asEnclosedExpr().getInner();
                }
                if (innerValue.isConditionalExpr()) {
                    Statement[] conditionPrintStmts = generateConditionExprPrintStmt("return_value", innerValue.asConditionalExpr());
                    if (parentNode.get() instanceof BlockStmt) {
                        int index = ((BlockStmt) parentNode.get()).asBlockStmt().getStatements().indexOf(stmt);
                        ((BlockStmt) parentNode.get()).addStatement(index, conditionPrintStmts[1]);
                        ((BlockStmt) parentNode.get()).addStatement(index, conditionPrintStmts[0]);
                    }
                } else {
                    Statement printStmt = generateReturnValuePrintStmtMultiMethod(stmt, methodName);
                    if (parentNode.get() instanceof BlockStmt) {
                        int index = ((BlockStmt) parentNode.get()).asBlockStmt().getStatements().indexOf(stmt);
                        ((BlockStmt) parentNode.get()).addStatement(index, printStmt);
                    } else if (parentNode.get() instanceof SwitchEntry) {
                        int index = ((SwitchEntry) parentNode.get()).getStatements().indexOf(stmt);
                        ((SwitchEntry) parentNode.get()).addStatement(index, printStmt);
                    }
                }
                return super.visit(stmt, arg);
            }
        }, null);
        return cu.toString();
    }

    // ======================== Return value print helpers ========================

    public static Statement generateReturnValuePrintStmt(ReturnStmt returnStmt) {
        Optional<Expression> returnExpr = returnStmt.getExpression();
        String returnValueName = returnExpr.get().toString();
        EnclosedExpr enclosedExpr = new EnclosedExpr(new NameExpr(returnValueName));
        return new ExpressionStmt(new MethodCallExpr(
                new NameExpr("System.out"),
                "println",
                NodeList.nodeList(new BinaryExpr(
                        new StringLiteralExpr("return_value = " + returnValueName + " , current value of return_value : "),
                        enclosedExpr,
                        BinaryExpr.Operator.PLUS
                ))
        ));
    }

    public static Statement generateReturnValuePrintStmtMultiMethod(ReturnStmt returnStmt, String methodName) {
        Optional<Expression> returnExpr = returnStmt.getExpression();
        String returnValueName = returnExpr.get().toString();
        EnclosedExpr enclosedExpr = new EnclosedExpr(new NameExpr(returnValueName));
        return new ExpressionStmt(new MethodCallExpr(
                new NameExpr("System.out"),
                "println",
                NodeList.nodeList(new BinaryExpr(
                        new StringLiteralExpr("RETURN_VALUE: " + methodName + "() = " + returnValueName + " , current value of return_value : "),
                        enclosedExpr,
                        BinaryExpr.Operator.PLUS
                ))
        ));
    }

    // ======================== Conditional expression print helpers ========================

    public static Statement[] generateConditionExprPrintStmt(String varName, ConditionalExpr expr) {
        Expression condition = new EnclosedExpr(expr.getCondition());
        Expression negCondition = new UnaryExpr(condition, UnaryExpr.Operator.LOGICAL_COMPLEMENT);
        Expression thenExpr = new EnclosedExpr(expr.getThenExpr());
        Expression elseExpr = new EnclosedExpr(expr.getElseExpr());
        Statement printStmtTrue = new ExpressionStmt(new MethodCallExpr(
                new NameExpr("System.out"), "println",
                NodeList.nodeList(new BinaryExpr(
                        new StringLiteralExpr("Under condition " + varName + " = " + thenExpr + ", condition is : "),
                        condition, BinaryExpr.Operator.PLUS))));
        Statement printStmtFalse = new ExpressionStmt(new MethodCallExpr(
                new NameExpr("System.out"), "println",
                NodeList.nodeList(new BinaryExpr(
                        new StringLiteralExpr("Under condition " + varName + " = " + elseExpr + ", condition is : "),
                        negCondition, BinaryExpr.Operator.PLUS))));
        return new Statement[]{printStmtTrue, printStmtFalse};
    }

    // ======================== If/else chain handler ========================

    private static IfStmt handleIfElseChain(IfStmt ifStmt, ModifierVisitor<Void> m) {
        List<Expression> preIfConditions = new ArrayList<>();
        BlockStmt pb = generatePathPrintBlock(ifStmt);
        ifStmt.setThenStmt(pb);

        Expression condition = new EnclosedExpr(ifStmt.getCondition());
        preIfConditions.add(condition);

        Optional<Statement> childElseStmt = ifStmt.getElseStmt();
        IfStmt parentIfStmt = ifStmt;
        while (childElseStmt.isPresent() && childElseStmt.get().isIfStmt()) {
            IfStmt elseStmt = childElseStmt.get().asIfStmt();
            Expression c = new EnclosedExpr(childElseStmt.get().asIfStmt().getCondition());
            preIfConditions.add(c);
            BlockStmt pathPrintBlock = generatePathPrintBlock(childElseStmt.get().asIfStmt());
            IfStmt elseIfStmt = childElseStmt.get().asIfStmt();
            elseIfStmt.setThenStmt(pathPrintBlock);
            parentIfStmt.setElseStmt(elseIfStmt);
            parentIfStmt = parentIfStmt.getElseStmt().get().asIfStmt();
            childElseStmt = parentIfStmt.getElseStmt();
        }

        if (childElseStmt.isEmpty()) {
            childElseStmt = Optional.of(new BlockStmt());
        }
        if (!childElseStmt.get().isBlockStmt()) {
            BlockStmt b = new BlockStmt();
            b.addStatement(childElseStmt.get());
            childElseStmt = Optional.of(b);
        }
        BlockStmt elseBlock = childElseStmt.orElseThrow().asBlockStmt();

        Expression combined = preIfConditions.get(0);
        for (int i = 1; i < preIfConditions.size(); i++) {
            combined = new BinaryExpr(combined, preIfConditions.get(i), BinaryExpr.Operator.OR);
        }
        if (preIfConditions.size() > 1) {
            combined = new EnclosedExpr(combined);
        }
        Expression elseCondition = new UnaryExpr(combined, UnaryExpr.Operator.LOGICAL_COMPLEMENT);
        Statement printElseStmt = new ExpressionStmt(new MethodCallExpr(
                new NameExpr("System.out"), "println",
                NodeList.nodeList(new BinaryExpr(
                        new StringLiteralExpr("Evaluating if condition: " + elseCondition + " is evaluated as: "),
                        elseCondition, BinaryExpr.Operator.PLUS))));
        elseBlock.addStatement(0, printElseStmt);
        parentIfStmt.setElseStmt(elseBlock);
        return ifStmt;
    }

    public static BlockStmt generatePathPrintBlock(IfStmt ifStmt) {
        Statement thenStmt = ifStmt.getThenStmt();
        if (!thenStmt.isBlockStmt()) {
            BlockStmt newBlock = new BlockStmt();
            newBlock.addStatement(thenStmt);
            ifStmt.setThenStmt(newBlock);
        }
        Expression condition = new EnclosedExpr(ifStmt.getCondition());
        Statement printStmt = new ExpressionStmt(new MethodCallExpr(
                new NameExpr("System.out"), "println",
                NodeList.nodeList(new BinaryExpr(
                        new StringLiteralExpr("Evaluating if condition: " + condition + " is evaluated as: "),
                        condition, BinaryExpr.Operator.PLUS))));
        thenStmt = ifStmt.getThenStmt();
        BlockStmt newBlock = thenStmt.asBlockStmt();
        newBlock.addStatement(0, printStmt);
        return newBlock;
    }

    // ======================== Loop instrumentation ========================

    public static String addPrintStmtForForLoopStmt(String code) {
        CompilationUnit cu = new JavaParser().parse(code).getResult().get();
        cu.accept(new ModifierVisitor<Void>() {
            @Override
            public Visitable visit(ForStmt forStmt, Void arg) {
                if (!forStmt.getBody().isBlockStmt()) {
                    Statement body = forStmt.getBody();
                    BlockStmt blockStmt = new BlockStmt();
                    blockStmt.addStatement(body);
                    forStmt.setBody(blockStmt);
                }
                List<Statement> initialStmts = generateInitialStmtsOfForLoop(forStmt);
                if (!initialStmts.isEmpty()) {
                    Optional<Node> parentNode = forStmt.getParentNode();
                    if (parentNode.isPresent() && parentNode.get() instanceof BlockStmt) {
                        for (Statement s : initialStmts) {
                            int index = ((BlockStmt) parentNode.get()).asBlockStmt().getStatements().indexOf(forStmt);
                            ((BlockStmt) parentNode.get()).asBlockStmt().addStatement(index, s);
                        }
                    }
                }
                List<Statement> updateStmts = generateUpdateStmtOfForLoop(forStmt);
                if (!updateStmts.isEmpty()) {
                    for (Statement s : updateStmts) {
                        int length = forStmt.getBody().asBlockStmt().getStatements().size();
                        forStmt.getBody().asBlockStmt().addStatement(length, s);
                    }
                }
                Optional<Node> parentNode = forStmt.getParentNode();
                if (!parentNode.isPresent()) return super.visit(forStmt, arg);
                Statement enterLoopStmt = generateEnteringLoopPrintStmt(forStmt);
                forStmt.getBody().asBlockStmt().addStatement(0, enterLoopStmt);
                Statement exitLoopStmt = generateExitingLoopPrintStmt(forStmt);
                if (parentNode.get() instanceof BlockStmt) {
                    int index = ((BlockStmt) parentNode.get()).asBlockStmt().getStatements().indexOf(forStmt);
                    ((BlockStmt) parentNode.get()).asBlockStmt().addStatement(index + 1, exitLoopStmt);
                }
                return super.visit(forStmt, arg);
            }
        }, null);
        return cu.toString();
    }

    public static String addPrintForWhileLoopStmt(String code) {
        CompilationUnit cu = new JavaParser().parse(code).getResult().get();
        cu.accept(new ModifierVisitor<Void>() {
            @Override
            public Visitable visit(WhileStmt whileStmt, Void arg) {
                if (!whileStmt.getBody().isBlockStmt()) {
                    Statement body = whileStmt.getBody();
                    BlockStmt blockStmt = new BlockStmt();
                    blockStmt.addStatement(body);
                    whileStmt.setBody(blockStmt);
                }
                Statement enterLoopStmt = generateEnteringLoopPrintStmt(whileStmt);
                whileStmt.getBody().asBlockStmt().addStatement(0, enterLoopStmt);
                Statement exitLoopStmt = generateExitingLoopPrintStmt(whileStmt);
                Optional<Node> parentNode = whileStmt.getParentNode();
                if (parentNode.get() instanceof BlockStmt) {
                    int index = ((BlockStmt) parentNode.get()).asBlockStmt().getStatements().indexOf(whileStmt);
                    ((BlockStmt) parentNode.get()).asBlockStmt().addStatement(index + 1, exitLoopStmt);
                }
                return super.visit(whileStmt, arg);
            }
        }, null);
        return cu.toString();
    }

    public static String addPrintForDoWhileLoopStmt(String code) {
        CompilationUnit cu = new JavaParser().parse(code).getResult().get();
        cu.accept(new ModifierVisitor<Void>() {
            @Override
            public Visitable visit(DoStmt doStmt, Void arg) {
                if (!doStmt.getBody().isBlockStmt()) {
                    Statement body = doStmt.getBody();
                    BlockStmt blockStmt = new BlockStmt();
                    blockStmt.addStatement(body);
                    doStmt.setBody(blockStmt);
                }
                Statement enterStmt = generateEnteringLoopPrintStmt(doStmt);
                doStmt.getBody().asBlockStmt().addStatement(0, enterStmt);
                Statement exitStmt = generateExitingLoopPrintStmt(doStmt);
                Optional<Node> parentNode = doStmt.getParentNode();
                if (parentNode.isPresent() && parentNode.get() instanceof BlockStmt) {
                    BlockStmt parentBlock = (BlockStmt) parentNode.get();
                    int index = parentBlock.getStatements().indexOf(doStmt);
                    parentBlock.addStatement(index + 1, exitStmt);
                }
                return super.visit(doStmt, arg);
            }
        }, null);
        return cu.toString();
    }

    // ======================== Loop print stmt generators ========================

    public static Statement generateEnteringLoopPrintStmt(WhileStmt whileStmt) {
        Expression condition = new EnclosedExpr(whileStmt.getCondition());
        return new ExpressionStmt(new MethodCallExpr(
                new NameExpr("System.out"), "println",
                NodeList.nodeList(new BinaryExpr(
                        new StringLiteralExpr("Entering loop with condition: " + condition + " is evaluated as: "),
                        condition, BinaryExpr.Operator.PLUS))));
    }

    public static Statement generateEnteringLoopPrintStmt(ForStmt forStmt) {
        Expression condition = new EnclosedExpr(forStmt.getCompare().get());
        return new ExpressionStmt(new MethodCallExpr(
                new NameExpr("System.out"), "println",
                NodeList.nodeList(new BinaryExpr(
                        new StringLiteralExpr("Entering forloop with condition: " + condition + " is evaluated as: "),
                        condition, BinaryExpr.Operator.PLUS))));
    }

    public static Statement generateEnteringLoopPrintStmt(DoStmt doStmt) {
        Expression condition = new EnclosedExpr(doStmt.getCondition());
        return new ExpressionStmt(new MethodCallExpr(
                new NameExpr("System.out"), "println",
                NodeList.nodeList(new BinaryExpr(
                        new StringLiteralExpr("Entering loop with condition: " + condition + " is evaluated as: "),
                        condition, BinaryExpr.Operator.PLUS))));
    }

    public static Statement generateExitingLoopPrintStmt(WhileStmt whileStmt) {
        Expression condition = new EnclosedExpr(whileStmt.getCondition());
        return new ExpressionStmt(new MethodCallExpr(
                new NameExpr("System.out"), "println",
                NodeList.nodeList(new BinaryExpr(
                        new StringLiteralExpr("Exiting loop, condition no longer holds: " + condition + " is evaluated as: "),
                        condition, BinaryExpr.Operator.PLUS))));
    }

    public static Statement generateExitingLoopPrintStmt(ForStmt forStmt) {
        Expression condition = new EnclosedExpr(forStmt.getCompare().get());
        return new ExpressionStmt(new MethodCallExpr(
                new NameExpr("System.out"), "println",
                NodeList.nodeList(new BinaryExpr(
                        new StringLiteralExpr("Exiting forloop, condition no longer holds: " + condition + " is evaluated as: "),
                        new NameExpr("false"), BinaryExpr.Operator.PLUS))));
    }

    public static Statement generateExitingLoopPrintStmt(DoStmt doStmt) {
        Expression condition = new EnclosedExpr(doStmt.getCondition());
        return new ExpressionStmt(new MethodCallExpr(
                new NameExpr("System.out"), "println",
                NodeList.nodeList(new BinaryExpr(
                        new StringLiteralExpr("Exiting loop, condition no longer holds: " + condition + " is evaluated as: "),
                        condition, BinaryExpr.Operator.PLUS))));
    }

    // ======================== For-loop init/update stmt generators ========================

    public static List<Statement> generateInitialStmtsOfForLoop(ForStmt forStmt) {
        List<Statement> pstmts = new ArrayList<>();
        for (Expression expr : forStmt.getInitialization()) {
            Statement printStmt = null;
            if (expr.isAssignExpr()) {
                AssignExpr assignExpr = expr.asAssignExpr();
                String varName = assignExpr.getTarget().toString();
                String value = "(" + assignExpr.getValue().toString() + ")";
                printStmt = new ExpressionStmt(new MethodCallExpr(
                        new NameExpr("System.out"), "println",
                        NodeList.nodeList(new BinaryExpr(
                                new StringLiteralExpr(varName + " = " + value + ", current value of " + varName + ": "),
                                new EnclosedExpr(expr), BinaryExpr.Operator.PLUS))));
                pstmts.add(printStmt);
            } else if (expr.isVariableDeclarationExpr()) {
                for (VariableDeclarator var : expr.asVariableDeclarationExpr().getVariables()) {
                    String varName = var.getNameAsString();
                    String value = var.getInitializer().isPresent()
                            ? "(" + var.getInitializer().get().toString() + ")" : "undefined";
                    printStmt = new ExpressionStmt(new MethodCallExpr(
                            new NameExpr("System.out"), "println",
                            NodeList.nodeList(new BinaryExpr(
                                    new StringLiteralExpr(varName + " = " + value + ", current value of " + varName + ": "),
                                    new NameExpr("\"out of forloop area, can't see it!\""),
                                    BinaryExpr.Operator.PLUS))));
                    pstmts.add(printStmt);
                }
            }
        }
        return pstmts;
    }

    public static List<Statement> generateUpdateStmtOfForLoop(ForStmt forStmt) {
        List<Statement> updateStmts = new ArrayList<>();
        for (Expression expr : forStmt.getUpdate()) {
            Statement printStmt = null;
            if (expr.isUnaryExpr()) {
                UnaryExpr unaryExpr = expr.asUnaryExpr();
                String varName = unaryExpr.getExpression().toString();
                String operator = unaryExpr.getOperator().asString();
                String expandAssignExpr = "";
                if (operator.equals("++")) {
                    expandAssignExpr = varName + " = " + "(" + varName + " + 1" + ")";
                } else if (operator.equals("--")) {
                    expandAssignExpr = varName + " = " + "(" + varName + " - 1" + ")";
                }
                printStmt = new ExpressionStmt(new MethodCallExpr(
                        new NameExpr("System.out"), "println",
                        NodeList.nodeList(new BinaryExpr(
                                new StringLiteralExpr(expandAssignExpr + ", current value of " + varName + ": "),
                                unaryExpr.getExpression(), BinaryExpr.Operator.PLUS))));
            } else if (expr.isAssignExpr()) {
                AssignExpr assignExpr = expr.asAssignExpr();
                String varName = assignExpr.getTarget().toString();
                String value = assignExpr.getValue().toString();
                printStmt = new ExpressionStmt(new MethodCallExpr(
                        new NameExpr("System.out"), "println",
                        NodeList.nodeList(new BinaryExpr(
                                new StringLiteralExpr(varName + " = " + value + ", current value of " + varName + ": "),
                                assignExpr.getValue(), BinaryExpr.Operator.PLUS))));
            }
            if (printStmt != null) updateStmts.add(printStmt);
        }
        return updateStmts;
    }

    // ======================== Null pointer detection ========================

    public static String addPrintStmtForNullPointer(String code) {
        CompilationUnit cu = StaticJavaParser.parse(code);
        cu.findAll(VariableDeclarationExpr.class).forEach(vde -> {
            if (!vde.getElementType().isPrimitiveType()) {
                for (VariableDeclarator var : vde.getVariables()) {
                    Optional<Expression> initOpt = var.getInitializer();
                    if (initOpt.isPresent()) {
                        Expression init = initOpt.get();
                        String varName = var.getNameAsString();
                        String rhsPrint;
                        if (init.isNullLiteralExpr()) {
                            rhsPrint = "false";
                        } else if (init.isNameExpr()) {
                            rhsPrint = init.asNameExpr().getNameAsString();
                        } else if (init.isObjectCreationExpr()) {
                            rhsPrint = "true";
                        } else {
                            rhsPrint = "true";
                        }
                        String printCode = String.format(
                                "System.out.println(\"NP detecting: %s = %s\");", varName, rhsPrint);
                        vde.getParentNode().ifPresent(parent -> {
                            if (parent instanceof ExpressionStmt) {
                                ExpressionStmt stmt = (ExpressionStmt) parent;
                                stmt.findAncestor(BlockStmt.class).ifPresent(block -> {
                                    int idx = block.getStatements().indexOf(stmt);
                                    block.addStatement(idx + 1, StaticJavaParser.parseStatement(printCode));
                                });
                            }
                        });
                    }
                }
            }
        });

        cu.findAll(AssignExpr.class).forEach(assign -> {
            Expression target = assign.getTarget();
            Expression value = assign.getValue();
            if (target.isNameExpr()) {
                String varName = target.asNameExpr().getNameAsString();
                boolean isReferenceVar = cu.findAll(VariableDeclarationExpr.class).stream()
                        .filter(vde -> vde.getVariables().stream()
                                .anyMatch(v -> v.getNameAsString().equals(varName)))
                        .anyMatch(vde -> !vde.getElementType().isPrimitiveType());
                if (!isReferenceVar) return;
                String rhsPrint;
                if (value.isNullLiteralExpr()) {
                    rhsPrint = "false";
                } else if (value.isNameExpr()) {
                    rhsPrint = value.asNameExpr().getNameAsString();
                } else if (value.isObjectCreationExpr()) {
                    rhsPrint = "true";
                } else {
                    rhsPrint = value.toString();
                }
                String printCode = String.format(
                        "System.out.println(\"NP detecting: %s = %s\");", varName, rhsPrint);
                assign.getParentNode().ifPresent(parent -> {
                    if (parent instanceof ExpressionStmt) {
                        ExpressionStmt stmt = (ExpressionStmt) parent;
                        stmt.findAncestor(BlockStmt.class).ifPresent(block -> {
                            int idx = block.getStatements().indexOf(stmt);
                            block.addStatement(idx + 1, StaticJavaParser.parseStatement(printCode));
                        });
                    }
                });
            }
        });
        return cu.toString();
    }

    // ======================== Cross-method call instrumentation ========================

    public static String instrumentMethodCalls(String code) {
        try {
            ParseResult<CompilationUnit> parseResult = new JavaParser().parse(code);
            if (!parseResult.isSuccessful()) return code;
            CompilationUnit cu = parseResult.getResult().get();
            List<MethodDeclaration> methods = cu.findAll(MethodDeclaration.class);
            Map<String, MethodDeclaration> methodMap = new HashMap<>();
            for (MethodDeclaration method : methods) {
                String key = method.getNameAsString() + "_" + method.getParameters().size();
                methodMap.put(key, method);
            }
            for (MethodDeclaration method : methods) {
                if (method.getNameAsString().equals("main")) continue;
                BlockStmt body = method.getBody().orElse(null);
                if (body == null) continue;
                List<Statement> originalStatements = new ArrayList<>(body.getStatements());
                body.getStatements().clear();
                for (Statement stmt : originalStatements) {
                    body.addStatement(instrumentStatement(stmt, methodMap));
                }
            }
            return cu.toString();
        } catch (Exception e) {
            System.err.println("Error in instrumentMethodCalls: " + e.getMessage());
            return code;
        }
    }

    private static Statement instrumentStatement(Statement stmt, Map<String, MethodDeclaration> methodMap) {
        if (stmt instanceof ExpressionStmt) {
            Expression expr = ((ExpressionStmt) stmt).getExpression();
            if (expr instanceof MethodCallExpr) {
                return instrumentMethodCall((ExpressionStmt) stmt, (MethodCallExpr) expr, methodMap);
            }
        }
        return stmt;
    }

    private static Statement instrumentMethodCall(ExpressionStmt originalStmt, MethodCallExpr call,
                                                   Map<String, MethodDeclaration> methodMap) {
        String methodName = call.getNameAsString();
        int argCount = call.getArguments().size();
        String key = methodName + "_" + argCount;
        if (!methodMap.containsKey(key)) return originalStmt;

        MethodDeclaration callee = methodMap.get(key);
        BlockStmt instrumentedBlock = new BlockStmt();

        // PARAM_MAP prints: trace parameter bindings
        for (int i = 0; i < argCount && i < callee.getParameters().size(); i++) {
            Parameter param = callee.getParameter(i);
            Expression arg = call.getArgument(i);
            String paramName = param.getNameAsString();
            String argStr = arg.toString();
            Statement paramPrint = new ExpressionStmt(new MethodCallExpr(
                    new NameExpr("System.out"), "println",
                    NodeList.nodeList(new BinaryExpr(
                            new StringLiteralExpr("PARAM_MAP: " + argStr + " -> " + paramName + ", current value of " + argStr + ": "),
                            new EnclosedExpr(new NameExpr(argStr)),
                            BinaryExpr.Operator.PLUS))));
            instrumentedBlock.addStatement(paramPrint);
        }

        instrumentedBlock.addStatement(originalStmt.clone());

        // RETURN_VALUE print if non-void
        if (!callee.getType().isVoidType()) {
            Statement retPrint = new ExpressionStmt(new MethodCallExpr(
                    new NameExpr("System.out"), "println",
                    NodeList.nodeList(new BinaryExpr(
                            new StringLiteralExpr("RETURN_VALUE: " + methodName + "() = return_value , current value of return_value : "),
                            new NameExpr("return_value"), BinaryExpr.Operator.PLUS))));
            instrumentedBlock.addStatement(retPrint);
        }

        return instrumentedBlock;
    }

    // ======================== Loop detection ========================

    public static boolean ssmpHasLoopStmt(String ssmp) {
        try {
            CompilationUnit cu = new JavaParser().parse(ssmp).getResult().get();
            MethodDeclaration md = cu.findFirst(MethodDeclaration.class).get();
            return containsLoop(md);
        } catch (Exception e) {
            return false;
        }
    }

    public static boolean containsLoop(MethodDeclaration method) {
        return method.getBody()
                .map(body -> body.getStatements().stream()
                        .anyMatch(Instrumenter::stmtHasLoopStmt))
                .orElse(false);
    }

    public static boolean stmtHasLoopStmt(Statement stmt) {
        if (isLoopStatement(stmt)) return true;
        boolean b = false;
        if (stmt instanceof IfStmt) {
            Statement thenStmt = ((IfStmt) stmt).getThenStmt();
            if (thenStmt instanceof BlockStmt) {
                for (Statement childStmt : ((BlockStmt) thenStmt).getStatements()) {
                    b = b || stmtHasLoopStmt(childStmt);
                }
            }
            if (b) return b;
            if (((IfStmt) stmt).getElseStmt().isPresent()) {
                b = b || stmtHasLoopStmt(((IfStmt) stmt).getElseStmt().get());
            }
        }
        if (stmt instanceof BlockStmt) {
            for (Statement childStmt : ((BlockStmt) stmt).getStatements()) {
                b = b || stmtHasLoopStmt(childStmt);
            }
        }
        return b;
    }

    public static boolean isLoopStatement(Statement stmt) {
        return stmt instanceof ForStmt || stmt instanceof WhileStmt ||
               stmt instanceof DoStmt || stmt instanceof ForEachStmt;
    }

    // ======================== CLI entry point ========================

    public static void main(String[] args) throws Exception {
        if (args.length < 1) {
            System.err.println("Usage: java -jar csc-bridge.jar <input.java> [output.java]");
            System.err.println("  If output.java is omitted, writes to stdout.");
            System.exit(1);
        }
        String code = java.nio.file.Files.readString(java.nio.file.Path.of(args[0]));
        String instrumented = addPrintStmt(code);
        if (args.length >= 2) {
            java.nio.file.Files.writeString(java.nio.file.Path.of(args[1]), instrumented);
            System.err.println("Instrumented code written to: " + args[1]);
        } else {
            System.out.println(instrumented);
        }
    }

    // ======================== Variable extraction from expressions ========================

    public static Set<String> extractVariablesInLogicalExpr(String javaExpression) throws Exception {
        String wrappedCode = "class Temp { void method() { boolean result = " + javaExpression + "; } }";
        CompilationUnit cu = new JavaParser().parse(wrappedCode).getResult().get();
        Set<String> variables = new HashSet<>();
        cu.accept(new VoidVisitorAdapter<Void>() {
            @Override
            public void visit(NameExpr n, Void arg) {
                variables.add(n.getNameAsString());
                super.visit(n, arg);
            }
        }, null);
        return variables;
    }
}
