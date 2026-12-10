export interface paths {
    "/api/ticketing/v1/ticket-types": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List ticket types that can be bought (FR-031) */
        get: operations["ticket_types_list"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/ticketing/v1/purchases": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Buy one ticket (FR-032, FR-033) */
        post: operations["purchases_create"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/ticketing/v1/tickets": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List passenger tickets (FR-034) */
        get: operations["tickets_list"];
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
        PaginatedTicketResponseList: {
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
            results: components["schemas"]["TicketResponse"][];
        };
        PaginatedTicketTypeResponseList: {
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
            results: components["schemas"]["TicketTypeResponse"][];
        };
        PurchaseCreateRequest: {
            expectedPriceCents: number;
            paymentMethodToken: string;
            /** Format: uuid */
            ticketTypeId: string;
        };
        PurchaseResponse: {
            /** Format: date-time */
            completedAt?: string;
            /** Format: date-time */
            createdAt: string;
            currency: string;
            failureCode?: string;
            /** Format: uuid */
            id: string;
            priceCents: number;
            status: components["schemas"]["PurchaseResponseStatusEnum"];
            /** Format: uuid */
            ticketId?: string;
            /** Format: uuid */
            ticketTypeId: string;
        };
        /**
         * @description * `PENDING` - PENDING
         *     * `COMPLETED` - COMPLETED
         *     * `FAILED` - FAILED
         * @enum {string}
         */
        PurchaseResponseStatusEnum: "PENDING" | "COMPLETED" | "FAILED";
        /**
         * @description * `ACCEPTED` - ACCEPTED
         *     * `REJECTED` - REJECTED
         * @enum {string}
         */
        ResultEnum: "ACCEPTED" | "REJECTED";
        TicketResponse: {
            /** Format: date-time */
            activatedAt: string | null;
            /** Format: date-time */
            createdAt: string;
            currency: string;
            /** Format: uuid */
            id: string;
            /** Format: date-time */
            issuedAt: string;
            priceCents: number;
            remainingJourneys: number | null;
            stateChanges?: components["schemas"]["TicketStateChange"][];
            status: components["schemas"]["TicketResponseStatusEnum"];
            terms: unknown;
            ticketType: components["schemas"]["TicketTypeSummary"];
            /** Format: date-time */
            validUntil: string | null;
            validationHistory: components["schemas"]["ValidationHistoryItem"][];
        };
        /**
         * @description * `ISSUED` - ISSUED
         *     * `ACTIVE` - ACTIVE
         *     * `USED_UP` - USED_UP
         *     * `EXPIRED` - EXPIRED
         *     * `CANCELLED` - CANCELLED
         * @enum {string}
         */
        TicketResponseStatusEnum: "ISSUED" | "ACTIVE" | "USED_UP" | "EXPIRED" | "CANCELLED";
        TicketStateChange: {
            fromStatus?: string | null;
            /** Format: uuid */
            id: string;
            /** Format: date-time */
            occurredAt: string;
            reason: string;
            toStatus: string;
        };
        TicketTypeResponse: {
            code: string;
            currency: string;
            description: string;
            /** Format: uuid */
            id: string;
            name: string;
            priceCents: number;
        };
        TicketTypeSummary: {
            code: string;
            description?: string;
            /** Format: uuid */
            id: string;
            name: string;
        };
        ValidationHistoryItem: {
            /** Format: date-time */
            decidedAt: string;
            /** Format: date-time */
            deviceTime?: string | null;
            /** Format: uuid */
            id: string;
            reason?: string | null;
            result: components["schemas"]["ResultEnum"];
            /** Format: uuid */
            stopId?: string | null;
            /** Format: uuid */
            validatorId?: string | null;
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
    ticket_types_list: {
        parameters: {
            query?: {
                /** @description The pagination cursor value. */
                cursor?: string;
                /** @description Number of results to return per page. */
                limit?: number;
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
                    "application/json": components["schemas"]["PaginatedTicketTypeResponseList"];
                };
            };
        };
    };
    purchases_create: {
        parameters: {
            query?: never;
            header: {
                "Idempotency-Key": string;
            };
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["PurchaseCreateRequest"];
            };
        };
        responses: {
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["PurchaseResponse"];
                };
            };
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["PurchaseResponse"];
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
            404: {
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
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
            503: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorResponse"];
                };
            };
        };
    };
    tickets_list: {
        parameters: {
            query?: {
                /** @description The pagination cursor value. */
                cursor?: string;
                /** @description Number of results to return per page. */
                limit?: number;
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
                    "application/json": components["schemas"]["PaginatedTicketResponseList"];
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
}
