package com.studioautomation.platform.workflow;

/**
 * A problem found in a workflow definition. ERROR blocks publishing and debug runs; WARNING does not.
 *
 * @param nodeId the node the issue belongs to, or null for workflow-level issues
 * @param field  the configuration field or workflow section, or null
 */
public record ValidationIssue(Severity severity, String code, String message, String nodeId, String field) {

    public enum Severity { ERROR, WARNING }

    public static ValidationIssue error(String code, String message, String nodeId, String field) {
        return new ValidationIssue(Severity.ERROR, code, message, nodeId, field);
    }

    public static ValidationIssue warning(String code, String message, String nodeId, String field) {
        return new ValidationIssue(Severity.WARNING, code, message, nodeId, field);
    }

    public boolean isError() {
        return severity == Severity.ERROR;
    }
}
