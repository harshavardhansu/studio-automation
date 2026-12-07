package com.studioautomation.platform.orchestration.internal;

import java.time.Duration;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

/**
 * Orchestration engine settings ({@code studio.engine.*}).
 *
 * @param enabled           run the background engine loop in this process
 * @param pollInterval      how often an idle engine looks for due tasks
 * @param batchSize         tasks claimed per poll
 * @param leaseDuration     how long a claimed task belongs to this node before others may take it
 * @param heartbeatInterval how often this node records that it is alive
 * @param nodeTimeout       after this long without a heartbeat, a node's leases are released
 * @param maxEngineAttempts failed advances of one execution before it needs review
 * @param misfireGrace      a schedule fire later than this counts as missed
 */
@ConfigurationProperties("studio.engine")
public record EngineProperties(
        @DefaultValue("true") boolean enabled,
        @DefaultValue("250ms") Duration pollInterval,
        @DefaultValue("20") int batchSize,
        @DefaultValue("60s") Duration leaseDuration,
        @DefaultValue("10s") Duration heartbeatInterval,
        @DefaultValue("45s") Duration nodeTimeout,
        @DefaultValue("8") int maxEngineAttempts,
        @DefaultValue("60s") Duration misfireGrace) {
}
