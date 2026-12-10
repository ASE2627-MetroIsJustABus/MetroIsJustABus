export interface paths {
    "/api/occupancy/v1/trips/{trip_id}/expected-crowding": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Get public coarse historical expected crowding for a trip occurrence (FR-053, A-11)
         * @description Public coarse historical expected-crowding endpoint for upcoming trips (FR-053, A-11).
         */
        get: operations["api_occupancy_v1_trips_expected_crowding_retrieve"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
}
export type webhooks = Record<string, never>;
export interface components {
    schemas: {
        ErrorDetail: {
            code: string;
            correlationId: string;
            message: string;
        };
        ErrorResponse: {
            error: components["schemas"]["ErrorDetail"];
        };
        /**
         * @description * `LOW` - LOW
         *     * `MEDIUM` - MEDIUM
         *     * `HIGH` - HIGH
         *     * `UNKNOWN` - UNKNOWN
         *     * `STALE` - STALE
         * @enum {string}
         */
        ExpectedCrowdingEnum: "LOW" | "MEDIUM" | "HIGH" | "UNKNOWN" | "STALE";
        /** @description Allowlisted public coarse expected-crowding DTO excluding operational numbers (FR-053, A-11). */
        PublicExpectedCrowdingResponse: {
            alightingTracked: boolean;
            basis: string;
            /** Format: date-time */
            computedAt: string;
            expectedCrowding: components["schemas"]["ExpectedCrowdingEnum"];
            explanation: string;
            isHistoricalEstimate: boolean;
            /** Format: uuid */
            lineId: string | null;
            /** Format: date */
            serviceDate: string;
            /** Format: uuid */
            tripId: string;
        };
    };
    responses: never;
    parameters: never;
    requestBodies: never;
    headers: never;
    pathItems: never;
}
export type $defs = Record<string, never>;
export interface operations {
    api_occupancy_v1_trips_expected_crowding_retrieve: {
        parameters: {
            query: {
                serviceDate: string;
            };
            header?: never;
            path: {
                trip_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["PublicExpectedCrowdingResponse"];
                };
            };
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
}
