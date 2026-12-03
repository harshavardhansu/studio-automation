package com.studioautomation.platform.workflow;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/** The workflow definition services as shared, stateless singletons. */
@Configuration(proxyBeanMethods = false)
class WorkflowConfiguration {

    @Bean
    ActivityCatalog activityCatalog() {
        return new ActivityCatalog();
    }

    @Bean
    ExpressionEngine expressionEngine() {
        return new ExpressionEngine();
    }

    @Bean
    WorkflowCodec workflowCodec() {
        return new WorkflowCodec();
    }

    @Bean
    WorkflowValidator workflowValidator(ActivityCatalog catalog, ExpressionEngine expressions) {
        return new WorkflowValidator(catalog, expressions);
    }

    @Bean
    WorkflowInterpreter workflowInterpreter(ActivityCatalog catalog, ExpressionEngine expressions,
                                            WorkflowValidator validator) {
        return new WorkflowInterpreter(catalog, expressions, validator);
    }

    @Bean
    DefinitionDiff definitionDiff(WorkflowCodec codec) {
        return new DefinitionDiff(codec);
    }
}
