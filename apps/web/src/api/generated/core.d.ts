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
        post: operations["register_create"];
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
        post: operations["login_create"];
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
        post: operations["logout_create"];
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
        /**
         * @description * `Bearer` - Bearer
         * @enum {string}
         */
        TokenTypeEnum: "Bearer";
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
    register_create: {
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
    login_create: {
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
    logout_create: {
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
}
