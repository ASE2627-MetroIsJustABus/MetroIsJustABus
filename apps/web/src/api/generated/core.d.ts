export interface paths {
    "/api/core/v1/auth/register": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Create a passenger account (FR-020)
         * @description Public passenger registration endpoint (FR-020).
         */
        post: operations["auth_register_create"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/core/v1/auth/login": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Sign in and start a session (FR-021)
         * @description Public sign-in endpoint issuing a revocable RS256 access token (FR-021).
         */
        post: operations["auth_login_create"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/core/v1/auth/logout": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * End the current session (FR-021)
         * @description Revoke the caller's active authentication session (FR-021).
         */
        post: operations["auth_logout_create"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/core/v1/me/profile": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * View my profile (FR-022)
         * @description The caller's own profile (FR-022). Only contact data is editable; identity is read-only (A-14).
         */
        get: operations["me_profile_retrieve"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        /**
         * Update my contact data: contactEmail, phone (FR-022, A-14)
         * @description The caller's own profile (FR-022). Only contact data is editable; identity is read-only (A-14).
         */
        patch: operations["me_profile_partial_update"];
        trace?: never;
    };
    "/api/core/v1/me/account": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        post?: never;
        /**
         * Delete my account, confirmed with my password (FR-023)
         * @description Delete the caller's own passenger account (FR-023, NFR-056, A-09). There is no id: it is always the caller's.
         */
        delete: operations["me_account_destroy"];
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/core/v1/lines": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List all active lines, optionally searched (FR-001, FR-008, FR-010) */
        get: operations["lines_list"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/core/v1/lines/{line_id}/stops": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Show ordered stops and affecting disruptions of a line (FR-002, FR-010)
         * @description Public ordered stop sequence per direction for an active line (FR-002, FR-010).
         */
        get: operations["lines_stops_retrieve"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/core/v1/stops": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List all active stops, optionally searched (FR-001, FR-008, FR-010) */
        get: operations["stops_list"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/core/v1/stops/{stop_id}/lines": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Show active lines and affecting disruptions for a stop (FR-003, FR-010)
         * @description Return deduplicated active lines and disruptions affecting the selected stop.
         */
        get: operations["stops_lines_retrieve"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/core/v1/stops/{stop_id}/departures": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Show stop departure board filtered by optional time window and ordered by expected departure (FR-005, FR-007, FR-011..013, A-01)
         * @description Validate serviceDate and time window and return chronological stop departures.
         */
        get: operations["stops_departures_retrieve"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/core/v1/disruptions": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get: operations["disruptions_list"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/core/v1/trips/{trip_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * One scheduled trip on a service date: line, direction, stop times, status (FR-009)
         * @description Public details of one scheduled trip on a service date (FR-009, FR-011, FR-013, FR-024).
         */
        get: operations["trips_retrieve"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/core/v1/lines/{line_id}/schedule": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Show published schedule, active variant, disruptions, and optional time-window filtered trips (FR-004, FR-007, FR-011..013, A-01)
         * @description Validate serviceDate and time window and return the published schedule, variant, disruptions, and matching trips.
         */
        get: operations["lines_schedule_retrieve"];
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
        /** @description Confirms an account deletion with the current password (FR-023). */
        AccountDeleteRequest: {
            password: string;
        };
        DisruptionAffectedLine: {
            code: string;
            /** Format: uuid */
            id: string;
            name: string;
        };
        DisruptionAffectedStop: {
            code: string;
            /** Format: uuid */
            id: string;
            name: string;
        };
        DisruptionResponse: {
            /** Format: uuid */
            authorId: string;
            readonly closedAt: string | null;
            readonly createdAt: string;
            delayMinutes: number | null;
            description: string;
            readonly effectiveFrom: string;
            readonly effectiveTo: string | null;
            /** Format: uuid */
            id: string;
            readonly scope: components["schemas"]["DisruptionScopeResponse"];
            source: components["schemas"]["DisruptionSourceEnum"];
            status: components["schemas"]["DisruptionStatusEnum"];
            title: string;
            type: components["schemas"]["DisruptionTypeEnum"];
            readonly updatedAt: string;
            version: number;
        };
        DisruptionScopeResponse: {
            lineIds: string[];
            lines: components["schemas"]["DisruptionAffectedLine"][];
            stopIds: string[];
            stops: components["schemas"]["DisruptionAffectedStop"][];
            tripIds: string[];
        };
        /**
         * @description * `STAFF` - Staff
         *     * `SIMULATOR` - Simulator
         * @enum {string}
         */
        DisruptionSourceEnum: "STAFF" | "SIMULATOR";
        /**
         * @description * `PLANNED` - Planned
         *     * `ACTIVE` - Active
         *     * `CLOSED` - Closed
         * @enum {string}
         */
        DisruptionStatusEnum: "PLANNED" | "ACTIVE" | "CLOSED";
        /**
         * @description * `DELAY` - Delay
         *     * `CANCELLATION` - Cancellation
         *     * `DIVERSION` - Diversion
         *     * `OTHER` - Other
         * @enum {string}
         */
        DisruptionTypeEnum: "DELAY" | "CANCELLATION" | "DIVERSION" | "OTHER";
        ErrorDetail: {
            code: string;
            correlationId: string;
            message: string;
        };
        ErrorResponse: {
            error: components["schemas"]["ErrorDetail"];
        };
        LineOrderedStopsResponse: {
            disruptions: components["schemas"]["NetworkDisruptionSummary"][];
            lineCode: string;
            /** Format: uuid */
            lineId: string;
            lineName: string;
            patterns: components["schemas"]["RoutePatternResponse"][];
        };
        LineResponse: {
            code: string;
            readonly disruptions: components["schemas"]["NetworkDisruptionSummary"][];
            /** Format: uuid */
            id: string;
            name: string;
        };
        LineScheduleResponse: {
            disruptions: components["schemas"]["NetworkDisruptionSummary"][];
            lineCode: string;
            /** Format: uuid */
            lineId: string;
            lineName: string;
            schedule: components["schemas"]["StaffScheduleSummaryResponse"] | null;
            /** Format: date */
            serviceDate: string;
            trips: components["schemas"]["LineScheduleTripResponse"][];
            variant: components["schemas"]["StaffScheduleVariantSummaryResponse"] | null;
        };
        LineScheduleStopTimeResponse: {
            arrivalDayOffset: number;
            arrivalOffsetMinutes: number;
            arrivalTime: string;
            departureDayOffset: number;
            departureOffsetMinutes: number;
            departureTime: string;
            /** Format: date-time */
            expectedArrivalAt: string | null;
            expectedArrivalDayOffset: number | null;
            expectedArrivalTime: string | null;
            /** Format: date-time */
            expectedDepartureAt: string | null;
            expectedDepartureDayOffset: number | null;
            expectedDepartureTime: string | null;
            /** Format: uuid */
            id: string;
            /** Format: uuid */
            patternStopId: string;
            position: number;
            /** Format: date-time */
            scheduledArrivalAt: string;
            /** Format: date-time */
            scheduledDepartureAt: string;
            stopCode: string;
            /** Format: uuid */
            stopId: string;
            stopName: string;
        };
        LineScheduleTripResponse: {
            delayMinutes: number | null;
            directionLabel: string;
            disruptions: components["schemas"]["NetworkDisruptionSummary"][];
            /** Format: uuid */
            id: string;
            operationalStatus: components["schemas"]["TripOperationalStatusEnum"];
            /** Format: uuid */
            patternId: string;
            publicIdentifier: string;
            startTime: string;
            stopTimes: components["schemas"]["LineScheduleStopTimeResponse"][];
        };
        LoginRequest: {
            /** Format: email */
            email: string;
            password: string;
        };
        LoginResponse: {
            accessToken: string;
            /** Format: date-time */
            expiresAt: string;
            expiresIn: number;
            /** Format: date-time */
            issuedAt: string;
            /** Format: uuid */
            sessionId: string;
            tokenType: components["schemas"]["TokenTypeEnum"];
            user: components["schemas"]["PassengerAccountResponse"];
        };
        NetworkDisruptionSummary: {
            delayMinutes: number | null;
            description: string;
            effectiveFrom: string;
            effectiveTo: string | null;
            /** Format: uuid */
            id: string;
            status: components["schemas"]["DisruptionStatusEnum"];
            title: string;
            type: components["schemas"]["DisruptionTypeEnum"];
        };
        /**
         * @description * `ACTIVE` - Active
         *     * `INACTIVE` - Inactive
         * @enum {string}
         */
        NetworkStatusEnum: "ACTIVE" | "INACTIVE";
        OrderedStopResponse: {
            code: string;
            disruptions: components["schemas"]["NetworkDisruptionSummary"][];
            name: string;
            /**
             * Format: uuid
             * @description Id of this stop in the stop order; used by trip stopTimes.
             */
            patternStopId: string;
            position: number;
            /** Format: uuid */
            stopId: string;
        };
        PaginatedDisruptionResponseList: {
            /**
             * Format: uri
             * @example http://api.example.org/accounts/?cursor=cD00ODY%3D"
             */
            next?: string | null;
            /**
             * Format: uri
             * @example http://api.example.org/accounts/?cursor=cj0xJnA9NDg3
             */
            previous?: string | null;
            results: components["schemas"]["DisruptionResponse"][];
        };
        PaginatedLineResponseList: {
            /**
             * Format: uri
             * @example http://api.example.org/accounts/?cursor=cD00ODY%3D"
             */
            next?: string | null;
            /**
             * Format: uri
             * @example http://api.example.org/accounts/?cursor=cj0xJnA9NDg3
             */
            previous?: string | null;
            results: components["schemas"]["LineResponse"][];
        };
        PaginatedStopResponseList: {
            /**
             * Format: uri
             * @example http://api.example.org/accounts/?cursor=cD00ODY%3D"
             */
            next?: string | null;
            /**
             * Format: uri
             * @example http://api.example.org/accounts/?cursor=cj0xJnA9NDg3
             */
            previous?: string | null;
            results: components["schemas"]["StopResponse"][];
        };
        PassengerAccountResponse: {
            /** Format: email */
            contactEmail: string;
            /** Format: date-time */
            createdAt: string;
            /** Format: email */
            email: string;
            fullName: string;
            /** Format: uuid */
            id: string;
            phone: string;
            role: components["schemas"]["RoleEnum"];
            status: components["schemas"]["UserStatusEnum"];
        };
        PatchedProfileUpdateRequest: {
            /** Format: email */
            contactEmail?: string;
            /** @description Up to 32 characters: digits, spaces and + - ( ) . (may be blank). */
            phone?: string;
        };
        ProfileResponse: {
            /**
             * Format: email
             * @description Where email notifications go; editable.
             */
            contactEmail: string;
            /**
             * Format: email
             * @description Login email; read-only (A-14).
             */
            readonly email: string;
            /** @description Read-only after registration (A-14). */
            readonly fullName: string;
            /** Format: uuid */
            readonly id: string;
            /** @description Optional contact phone; editable. */
            phone: string;
        };
        RegisterRequest: {
            /** Format: email */
            email: string;
            fullName: string;
            password: string;
            /** @default  */
            phone: string;
        };
        /**
         * @description * `passenger` - Passenger
         *     * `staff` - Staff
         * @enum {string}
         */
        RoleEnum: "passenger" | "staff";
        RoutePatternResponse: {
            directionLabel: string;
            /** Format: uuid */
            id: string;
            revision: number;
            stops: components["schemas"]["OrderedStopResponse"][];
        };
        /**
         * @description * `DRAFT` - Draft
         *     * `PUBLISHED` - Published
         *     * `RETIRED` - Retired
         * @enum {string}
         */
        ScheduleStatusEnum: "DRAFT" | "PUBLISHED" | "RETIRED";
        /**
         * @description * `WEEKLY` - Weekly
         *     * `HOLIDAY` - Holiday
         *     * `SPECIAL_DATE` - Special Date
         * @enum {string}
         */
        ScheduleVariantConditionEnum: "WEEKLY" | "HOLIDAY" | "SPECIAL_DATE";
        StaffScheduleSummaryResponse: {
            /** Format: uuid */
            id: string;
            /** Format: uuid */
            lineId: string;
            name: string;
            revision: number;
            status: components["schemas"]["ScheduleStatusEnum"];
            /** Format: date */
            validFrom: string | null;
            /** Format: date */
            validTo: string | null;
            version: number;
        };
        StaffScheduleVariantSummaryResponse: {
            code: string;
            conditionType: components["schemas"]["ScheduleVariantConditionEnum"];
            /** Format: date */
            endDate: string | null;
            holidayDates: string[];
            /** Format: uuid */
            id: string;
            name: string;
            /** Format: date */
            startDate: string | null;
            status: components["schemas"]["NetworkStatusEnum"];
            version: number;
            weekdays: number[];
        };
        StopDepartureItemResponse: {
            arrivalDayOffset: number;
            arrivalTime: string;
            delayMinutes: number | null;
            departureDayOffset: number;
            departureTime: string;
            directionLabel: string;
            disruptions: components["schemas"]["NetworkDisruptionSummary"][];
            /** Format: date-time */
            expectedArrivalAt: string | null;
            expectedArrivalDayOffset: number | null;
            expectedArrivalTime: string | null;
            /** Format: date-time */
            expectedDepartureAt: string | null;
            expectedDepartureDayOffset: number | null;
            expectedDepartureTime: string | null;
            lineCode: string;
            /** Format: uuid */
            lineId: string;
            lineName: string;
            operationalStatus: components["schemas"]["TripOperationalStatusEnum"];
            /** Format: uuid */
            patternId: string;
            /** Format: uuid */
            patternStopId: string;
            publicIdentifier: string;
            /** Format: uuid */
            scheduleId: string;
            scheduleRevision: number;
            /** Format: date-time */
            scheduledArrivalAt: string;
            /** Format: date-time */
            scheduledDepartureAt: string;
            stopPosition: number;
            /** Format: uuid */
            tripId: string;
            variantCode: string;
            /** Format: uuid */
            variantId: string;
        };
        StopDeparturesResponse: {
            departures: components["schemas"]["StopDepartureItemResponse"][];
            disruptions: components["schemas"]["NetworkDisruptionSummary"][];
            /** Format: date */
            serviceDate: string;
            stopCode: string;
            /** Format: uuid */
            stopId: string;
            stopName: string;
        };
        StopLinesResponse: {
            disruptions: components["schemas"]["NetworkDisruptionSummary"][];
            lines: components["schemas"]["StopServingLineResponse"][];
            stopCode: string;
            /** Format: uuid */
            stopId: string;
            stopName: string;
        };
        StopResponse: {
            code: string;
            readonly disruptions: components["schemas"]["NetworkDisruptionSummary"][];
            /** Format: uuid */
            id: string;
            name: string;
        };
        StopServingLineResponse: {
            code: string;
            directions: string[];
            disruptions: components["schemas"]["NetworkDisruptionSummary"][];
            /** Format: uuid */
            id: string;
            name: string;
        };
        /**
         * @description * `Bearer` - Bearer
         * @enum {string}
         */
        TokenTypeEnum: "Bearer";
        /** @description One scheduled trip on a service date (FR-009): the line schedule's trip plus its line and date. */
        TripDetailResponse: {
            delayMinutes: number | null;
            directionLabel: string;
            disruptions: components["schemas"]["NetworkDisruptionSummary"][];
            /** Format: uuid */
            id: string;
            lineCode: string;
            /** Format: uuid */
            lineId: string;
            lineName: string;
            operationalStatus: components["schemas"]["TripOperationalStatusEnum"];
            /** Format: uuid */
            patternId: string;
            publicIdentifier: string;
            /** Format: date */
            serviceDate: string;
            startTime: string;
            stopTimes: components["schemas"]["LineScheduleStopTimeResponse"][];
            variantCode: string;
        };
        /**
         * @description * `ON_TIME` - On Time
         *     * `DELAYED` - Delayed
         *     * `CANCELLED` - Cancelled
         *     * `DIVERTED` - Diverted
         * @enum {string}
         */
        TripOperationalStatusEnum: "ON_TIME" | "DELAYED" | "CANCELLED" | "DIVERTED";
        /**
         * @description * `ACTIVE` - Active
         *     * `DISABLED` - Disabled
         * @enum {string}
         */
        UserStatusEnum: "ACTIVE" | "DISABLED";
    };
    responses: never;
    parameters: never;
    requestBodies: never;
    headers: never;
    pathItems: never;
}
export type $defs = Record<string, never>;
export interface operations {
    auth_register_create: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["RegisterRequest"];
            };
        };
        responses: {
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["PassengerAccountResponse"];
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
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    auth_login_create: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["LoginRequest"];
            };
        };
        responses: {
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["LoginResponse"];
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
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    auth_logout_create: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description No response body */
            204: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    me_profile_retrieve: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ProfileResponse"];
                };
            };
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    me_profile_partial_update: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: {
            content: {
                "application/json": components["schemas"]["PatchedProfileUpdateRequest"];
            };
        };
        responses: {
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ProfileResponse"];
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
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    me_account_destroy: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["AccountDeleteRequest"];
            };
        };
        responses: {
            /** @description No response body */
            204: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    lines_list: {
        parameters: {
            query?: {
                at?: string;
                /** @description The pagination cursor value. */
                cursor?: string;
                /** @description Number of results to return per page. */
                limit?: number;
                periodFrom?: string;
                periodTo?: string;
                /** @description Search: name contains, or code starts with, this text (case-insensitive). 2-100 characters. */
                q?: string;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["PaginatedLineResponseList"];
                };
            };
        };
    };
    lines_stops_retrieve: {
        parameters: {
            query?: {
                at?: string;
                periodFrom?: string;
                periodTo?: string;
            };
            header?: never;
            path: {
                line_id: string;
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
                    "application/json": components["schemas"]["LineOrderedStopsResponse"];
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
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    stops_list: {
        parameters: {
            query?: {
                at?: string;
                /** @description The pagination cursor value. */
                cursor?: string;
                /** @description Number of results to return per page. */
                limit?: number;
                periodFrom?: string;
                periodTo?: string;
                /** @description Search: name contains, or code starts with, this text (case-insensitive). 2-100 characters. */
                q?: string;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["PaginatedStopResponseList"];
                };
            };
        };
    };
    stops_lines_retrieve: {
        parameters: {
            query?: {
                at?: string;
                periodFrom?: string;
                periodTo?: string;
            };
            header?: never;
            path: {
                stop_id: string;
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
                    "application/json": components["schemas"]["StopLinesResponse"];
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
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    stops_departures_retrieve: {
        parameters: {
            query?: {
                fromTime?: string;
                serviceDate?: string;
                toTime?: string;
            };
            header?: never;
            path: {
                stop_id: string;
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
                    "application/json": components["schemas"]["StopDeparturesResponse"];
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
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    disruptions_list: {
        parameters: {
            query?: {
                at?: string;
                /** @description The pagination cursor value. */
                cursor?: string;
                /** @description Number of results to return per page. */
                limit?: number;
                lineId?: string;
                /**
                 * @description any (default, FR-091): affecting any given line/stop/trip; all (FR-014): affecting every one given.
                 *
                 *     * `any` - any
                 *     * `all` - all
                 */
                match?: "any" | "all";
                periodFrom?: string;
                periodTo?: string;
                /**
                 * @description * `PLANNED` - Planned
                 *     * `ACTIVE` - Active
                 *     * `CLOSED` - Closed
                 */
                status?: "PLANNED" | "ACTIVE" | "CLOSED";
                stopId?: string;
                tripId?: string;
                /**
                 * @description * `DELAY` - Delay
                 *     * `CANCELLATION` - Cancellation
                 *     * `DIVERSION` - Diversion
                 *     * `OTHER` - Other
                 */
                type?: "DELAY" | "CANCELLATION" | "DIVERSION" | "OTHER";
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["PaginatedDisruptionResponseList"];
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
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    trips_retrieve: {
        parameters: {
            query?: {
                /** @description Service date (YYYY-MM-DD); today when omitted. */
                serviceDate?: string;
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
                    "application/json": components["schemas"]["TripDetailResponse"];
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
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    lines_schedule_retrieve: {
        parameters: {
            query?: {
                fromTime?: string;
                serviceDate?: string;
                toTime?: string;
            };
            header?: never;
            path: {
                line_id: string;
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
                    "application/json": components["schemas"]["LineScheduleResponse"];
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
            404: {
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
