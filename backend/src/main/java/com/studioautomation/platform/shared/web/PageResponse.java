package com.studioautomation.platform.shared.web;

import java.util.List;

/** One page of a collection. {@code page} is zero-based. */
public record PageResponse<T>(List<T> items, int page, int size, long totalItems) {

    public static final int MAX_SIZE = 200;

    /** Clamps client-supplied paging values to safe bounds. */
    public static int safeSize(int size) {
        return Math.clamp(size, 1, MAX_SIZE);
    }

    public static int safePage(int page) {
        return Math.max(page, 0);
    }
}
