// 자동 생성 파일 — 고치지 않는다. `npm run gen:api`가 docs/api/openapi.json(S4 계약)에서 만든다.
/* eslint-disable */
export interface paths {
    "/health": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Health */
        get: operations["health_health_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/health/db": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Health Db */
        get: operations["health_db_health_db_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/recommendations/areas": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Recommend Areas
         * @description 예산·통근 하드 필터를 통과한 행정동을 중요도 가중합 순으로 돌려준다. 인증 없는 공개 API다.
         *
         *     요청 로그에는 지연시간과 결과 수만 남긴다(목적지 없음).
         */
        post: operations["recommend_areas_v1_recommendations_areas_post"];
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
        /** Area */
        Area: {
            /** Rank */
            rank: number;
            /** Adm Cd10 */
            adm_cd10: string;
            /** Name */
            name: string;
            /**
             * Score
             * @description Σ 중요도 × breakdown / Σ 중요도(0~100). null인 breakdown 항목은 50으로 넣는다
             */
            score: number;
            breakdown: components["schemas"]["Breakdown"];
            rent: components["schemas"]["Rent"];
            commute: components["schemas"]["Commute"];
            nearest_station: components["schemas"]["NearestStation"];
            /**
             * Amenity
             * @description 카테고리별 시설 수. null = 그 카테고리 자료가 없어 모른다
             */
            amenity: {
                [key: string]: number | null;
            };
            reason: components["schemas"]["Reason"];
        };
        /** AreaData */
        AreaData: {
            /** Areas */
            areas: components["schemas"]["Area"][];
        };
        /** AreaEnvelope */
        AreaEnvelope: {
            /**
             * Success
             * @constant
             */
            success: true;
            data: components["schemas"]["AreaData"];
            /** Error */
            error: null;
            meta: components["schemas"]["AreaMeta"];
        };
        /** AreaMeta */
        AreaMeta: {
            /**
             * Rent Period
             * @description 월세 통계 기간 YYYY-MM~YYYY-MM
             */
            rent_period: string;
            sources: components["schemas"]["Sources"];
            commute: components["schemas"]["CommuteMeta"];
            /**
             * Candidates
             * @description 하드 필터를 통과한 행정동 수
             */
            candidates: number;
            /**
             * Scores Missing
             * @description 돌려준 동 중 교통·생활편의 점수를 하나라도 모르는(breakdown null) 동의 수
             */
            scores_missing: number;
            /**
             * Empty Reason
             * @description areas가 비었을 때만 값이 있다
             */
            empty_reason: ("NO_AREA_IN_BUDGET" | "NO_AREA_IN_COMMUTE" | "NO_AREA_IN_BOTH") | null;
        };
        /** AreaRequest */
        AreaRequest: {
            destination: components["schemas"]["Destination"];
            budget: components["schemas"]["Budget"];
            /**
             * Max Commute Min
             * @description 최대 통근시간(분)
             */
            max_commute_min: number;
            /**
             * Mode
             * @description D4: 지하철+도보만(버스는 2단계)
             * @default subway
             * @constant
             */
            mode: "subway";
            weights: components["schemas"]["Weights"];
            /**
             * Area Band
             * @description 전용면적 구간: ≤33㎡, 33~60㎡, >60㎡
             * @enum {string}
             */
            area_band: "le33" | "33to60" | "gt60";
            /** Housing Types */
            housing_types?: ("apartment" | "officetel" | "rowhouse" | "detached")[];
            /**
             * Limit
             * @default 10
             */
            limit: number;
        };
        /**
         * Breakdown
         * @description 후보 안 백분위(0~100). 후보끼리의 상대값이다.
         */
        Breakdown: {
            /** Cost */
            cost: number;
            /** Commute */
            commute: number;
            /**
             * Station
             * @description null = 이 동의 교통 점수를 모른다. 아는 동끼리의 백분위에서 빠지고 총점에는 중간값 50으로 들어간다
             */
            station: number | null;
            /**
             * Amenity
             * @description null = 이 동의 생활편의 점수를 모른다. 아는 동끼리의 백분위에서 빠지고 총점에는 중간값 50으로 들어간다
             */
            amenity: number | null;
        };
        /** Budget */
        Budget: {
            /**
             * Max Deposit
             * @description 최대 보증금(만원)
             */
            max_deposit: number;
            /**
             * Max Rent
             * @description 최대 월세(만원)
             */
            max_rent: number;
        };
        /** Commute */
        Commute: {
            /** Minutes */
            minutes: number;
            /**
             * Transfers
             * @description walk_only면 0
             */
            transfers: number;
            /**
             * Mode
             * @description subway = 지하철 경로, walk_only = 걷는 편이 가장 빨랐다
             * @enum {string}
             */
            mode: "subway" | "walk_only";
            /**
             * Legs
             * @description 경로. 정수 분의 합 = minutes(최대 나머지 반올림). walk_only면 walk 하나
             */
            legs: (components["schemas"]["WalkLeg"] | components["schemas"]["RideLeg"] | components["schemas"]["TransferLeg"])[];
        };
        /** CommuteMeta */
        CommuteMeta: {
            /**
             * Mode
             * @description 요청 수단. D4: 지하철+도보만
             * @constant
             */
            mode: "subway";
            /**
             * Dest Far From Station
             * @description 목적지 1km 안에 역이 없어 모든 동을 도보만으로 계산했다
             */
            dest_far_from_station: boolean;
            /**
             * Walk Only
             * @description 돌려준 동 중 걷는 편이 가장 빠른 동의 수
             */
            walk_only: number;
            /**
             * Unreachable
             * @description 지하철로 닿지 않고 도보도 상한을 넘어 통근을 못 재서 뺀 행정동 수(전체 기준)
             */
            unreachable: number;
        };
        /** ConversionRateSource */
        ConversionRateSource: {
            /**
             * As Of
             * @description YYYY-MM. 전환율이 없으면 null
             */
            as_of: string | null;
            /**
             * Stale
             * @description 월세 기간 끝보다 3개월 넘게 오래됐거나 값이 없다
             */
            stale: boolean;
            /**
             * Rate Pct
             * @description 전환율이 없으면 null(환산월세도 null)
             */
            rate_pct: number | null;
        };
        /** Destination */
        Destination: {
            /**
             * Lat
             * @description 위도(서울 경계 상자 안)
             */
            lat: number;
            /**
             * Lng
             * @description 경도(서울 경계 상자 안)
             */
            lng: number;
        };
        /** ErrorBody */
        ErrorBody: {
            /**
             * Code
             * @enum {string}
             */
            code: "VALIDATION_ERROR" | "NOT_FOUND" | "METHOD_NOT_ALLOWED" | "HTTP_ERROR" | "DB_UNAVAILABLE" | "COMMUTE_DATA_UNAVAILABLE" | "RENT_DATA_UNAVAILABLE" | "INTERNAL_ERROR";
            /**
             * Message
             * @description 고정 문구. 입력값·내부 정보는 넣지 않는다
             */
            message: string;
            /**
             * Fields
             * @description 문제가 된 입력 경로(예: budget.max_rent). 최대 20개
             */
            fields: string[];
        };
        /** ErrorEnvelope */
        ErrorEnvelope: {
            /**
             * Success
             * @constant
             */
            success: false;
            /** Data */
            data: null;
            error: components["schemas"]["ErrorBody"];
            /** Meta */
            meta: null;
        };
        /** NearestStation */
        NearestStation: {
            /** Id */
            id: string;
            /** Name */
            name: string;
            /** Lines */
            lines: string[];
            /** Walk Min */
            walk_min: number;
            /**
             * Far From Station
             * @description D4: 1km 안에 역이 없다. 버스 이용 시 달라질 수 있음
             */
            far_from_station: boolean;
        };
        /** Reason */
        Reason: {
            /** Text */
            text: string;
            /**
             * Source
             * @description D5: 계산된 수치로 만든 템플릿 문장
             * @constant
             */
            source: "template";
        };
        /** Rent */
        Rent: {
            /** Median Rent */
            median_rent: number;
            /** Median Deposit */
            median_deposit: number;
            /**
             * Median Converted Rent
             * @description 월세 중앙값 + 보증금 중앙값 × 전월세전환율 / 12(중앙값끼리 환산한 값이고 계약별 환산 월세의 중앙값이 아니다). 전환율이 없으면 null
             */
            median_converted_rent: number | null;
            /** Budget Fit Share */
            budget_fit_share: number;
            /** N */
            n: number;
            /**
             * Fallback
             * @description 표본이 적으면 구 → 서울 값으로 대체한다
             * @enum {string}
             */
            fallback: "dong" | "gu" | "seoul";
            /**
             * Source
             * @description D5: 12개월 중앙값. S7a 모델이 붙으면 늘어난다
             * @constant
             */
            source: "median";
        };
        /** RideLeg */
        RideLeg: {
            /**
             * @description discriminator enum property added by openapi-typescript
             * @enum {string}
             */
            mode: "ride";
            /**
             * Line
             * @enum {string}
             */
            line: "1" | "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9" | "신분당" | "경의중앙" | "공항철도" | "수인분당" | "경춘" | "우이신설" | "신림";
            /** From Station */
            from_station: string;
            /** To Station */
            to_station: string;
            /**
             * Stops
             * @description 역 사이 이동 수
             */
            stops: number;
            /**
             * Minutes
             * @description 그 노선 평균 대기(배차 절반) + 차내 시간
             */
            minutes: number;
        };
        /** Sources */
        Sources: {
            /**
             * Rent
             * @description 월세 통계 계산일(YYYY-MM-DD)
             */
            rent: string;
            conversion_rate: components["schemas"]["ConversionRateSource"];
            /**
             * Scores
             * @description 생활편의·교통 점수 계산일. 점수가 없으면 null
             */
            scores: string | null;
        };
        /** TransferLeg */
        TransferLeg: {
            /**
             * @description discriminator enum property added by openapi-typescript
             * @enum {string}
             */
            mode: "transfer";
            /** Station */
            station: string;
            /**
             * Minutes
             * @description 환승 통로 도보 + 체감 페널티(새 노선 대기는 다음 ride)
             */
            minutes: number;
        };
        /** WalkLeg */
        WalkLeg: {
            /**
             * @description discriminator enum property added by openapi-typescript
             * @enum {string}
             */
            mode: "walk";
            /** Minutes */
            minutes: number;
            /**
             * To Station
             * @description 첫 도보면 승차역, 아니면 null
             */
            to_station?: string | null;
            /**
             * From Station
             * @description 마지막 도보면 하차역, 아니면 null
             */
            from_station?: string | null;
        };
        /**
         * Weights
         * @description 항목별 중요도 0~100. 합이 100이 아니면 비율로 정규화한다(합 0은 거부).
         */
        Weights: {
            /** Cost */
            cost: number;
            /** Commute */
            commute: number;
            /** Station */
            station: number;
            /** Amenity */
            amenity: number;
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
    health_health_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": {
                        [key: string]: string;
                    };
                };
            };
        };
    };
    health_db_health_db_get: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": unknown;
                };
            };
        };
    };
    recommend_areas_v1_recommendations_areas_post: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["AreaRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["AreaEnvelope"];
                };
            };
            /** @description Request Entity Too Large */
            413: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorEnvelope"];
                };
            };
            /** @description Unprocessable Entity */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorEnvelope"];
                };
            };
            /** @description Internal Server Error */
            500: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorEnvelope"];
                };
            };
            /** @description Service Unavailable */
            503: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ErrorEnvelope"];
                };
            };
        };
    };
}
