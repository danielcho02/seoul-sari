// 자동 생성 파일 — 고치지 않는다. `npm run gen:api`가 docs/api/openapi.json(S4 계약)에서 만든다.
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
    "/v1/recommendations/buildings": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Recommend Buildings
         * @description 대상 행정동 안에서 하드 필터를 통과한 건물·단지를 동마다 적합도 순으로 돌려준다.
         *
         *     인증 없는 공개 API다. 요청 로그에는 지연시간과 결과 수만 남긴다(목적지 없음).
         */
        post: operations["recommend_buildings_v1_recommendations_buildings_post"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/dongs/{adm_cd10}/safety-facilities": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /**
         * Dong Safety Facilities
         * @description 동 경계 안 승인 CCTV·안전비상벨. 자료가 확인된 종류의 빈 목록은 0개, NULL은 모름.
         */
        get: operations["dong_safety_facilities_v1_dongs__adm_cd10__safety_facilities_get"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/v1/explanations": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Explain */
        post: operations["explain_v1_explanations_post"];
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
             * @description Σ 중요도 × breakdown / Σ 중요도(0~100). null인 교통·생활편의 항목은 50으로 넣는다. null인 안심 값은 50이 아니라 그 후보의 가중합에서 뺀다(S10b)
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
            safety: components["schemas"]["Safety"];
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
            /**
             * Safety Ranking
             * @description 안심 중요도(>0) 반영 상태. 전원 반영 applied, 일부 partial, 전원 NULL이면 요청의 기존 중요도로 unavailable, 기본 중요도로 fallback_partial·fallback_unavailable. 안심 중요도 생략·0이거나 후보가 없으면 키가 없다
             * @enum {string}
             */
            safety_ranking?: "applied" | "partial" | "unavailable" | "fallback_partial" | "fallback_unavailable";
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
            /**
             * Safety
             * @description S10b 순위용 안심 백분위(후보 안). null = 안심 점수를 모른다(총점에 50으로 넣지 않는다). 안심 중요도 생략·0에도 항상 있다. 화면에 숫자로 보이지 않는다
             */
            safety: number | null;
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
        /** Building */
        Building: {
            /**
             * Rank
             * @description 그 동 안의 순위
             */
            rank: number;
            /**
             * Building Id
             * @description S6a 건물 키(PNU 19자리 + '-' + 유형)
             */
            building_id: string;
            /** Name */
            name: string;
            /**
             * Type
             * @enum {string}
             */
            type: "apartment" | "officetel" | "rowhouse";
            /**
             * Address
             * @description 지번 주소(구 법정동 [산]본번-부번). 좌표가 없으면 프런트가 이 주소로 브라우저에서 지오코딩해 표시만 한다(데이터 규칙 1)
             */
            address: string;
            /** @description 저장된 좌표(D1: OA-15818 아파트만). 없으면 null */
            location: components["schemas"]["Point"] | null;
            /**
             * Area Band
             * @enum {string}
             */
            area_band: "le33" | "33to60" | "gt60";
            /**
             * Area M2
             * @description 전용면적 중앙값(㎡). 적재 전 행이면 null
             */
            area_m2: number | null;
            /**
             * Build Year
             * @description 가장 많이 적힌 건축연도. 모르면 null
             */
            build_year: number | null;
            recent: components["schemas"]["Recent"];
            expected: components["schemas"]["Expected"];
            station: components["schemas"]["BuildingStation"];
            commute: components["schemas"]["BuildingCommute"];
            amenity: components["schemas"]["BuildingAmenity"];
            /**
             * Score
             * @description Σ 중요도 × breakdown / Σ 중요도(0~100). null인 안심 값은 가중합에서 뺀다(S10b)
             */
            score: number;
            breakdown: components["schemas"]["BuildingBreakdown"];
            reason: components["schemas"]["Reason"];
            /** @description S10b 방범시설 현황. basis = 좌표가 저장된 아파트면 building, 아니면 dong */
            safety: components["schemas"]["BuildingSafety"];
        };
        /** BuildingAmenity */
        BuildingAmenity: {
            /**
             * Counts
             * @description 카테고리별 시설 수. null = 그 카테고리 자료가 없어 모른다
             */
            counts: {
                [key: string]: number | null;
            };
            /**
             * Basis
             * @enum {string}
             */
            basis: "building" | "dong";
        };
        /**
         * BuildingBreakdown
         * @description 같은 요청의 모든 후보 건물 안 백분위(0~100). 후보끼리의 상대값이다.
         */
        BuildingBreakdown: {
            /** Cost */
            cost: number;
            /** Commute */
            commute: number;
            /**
             * Station
             * @description null = 교통 점수를 모른다. 총점에는 50
             */
            station: number | null;
            /**
             * Amenity
             * @description null = 생활편의 점수를 모른다. 총점에는 50
             */
            amenity: number | null;
            /**
             * Safety
             * @description S10b 순위용 안심 백분위(모든 대상 동의 후보 안). null = 모른다(총점에 50으로 넣지 않는다). 안심 중요도 생략·0에도 항상 있다. 화면에 숫자로 보이지 않는다
             */
            safety: number | null;
        };
        /** BuildingCommute */
        BuildingCommute: {
            /** Minutes */
            minutes: number;
            /**
             * Transfers
             * @description walk_only면 0
             */
            transfers: number;
            /**
             * Mode
             * @enum {string}
             */
            mode: "subway" | "walk_only";
            /**
             * Basis
             * @description building = 건물 좌표(D1: OA-15818 아파트) 기준으로 새로 계산, dong = 좌표가 없어 동 대표점 값(화면에 '동 기준'으로 밝힌다)
             * @enum {string}
             */
            basis: "building" | "dong";
        };
        /** BuildingCommuteMeta */
        BuildingCommuteMeta: {
            /**
             * Mode
             * @constant
             */
            mode: "subway";
            /** Dest Far From Station */
            dest_far_from_station: boolean;
            /**
             * Building Basis
             * @description 돌려준 건물 중 건물 좌표 기준 통근 수
             */
            building_basis: number;
            /**
             * Dong Basis
             * @description 돌려준 건물 중 동 대표점 기준 통근 수
             */
            dong_basis: number;
        };
        /** BuildingData */
        BuildingData: {
            /**
             * Dongs
             * @description 요청한 adm_cd10s 순서
             */
            dongs: components["schemas"]["BuildingDong"][];
        };
        /** BuildingDong */
        BuildingDong: {
            /** Adm Cd10 */
            adm_cd10: string;
            /** Name */
            name: string;
            /** @description 동 시세. 같은 조건 계약이 서울 전체에도 없으면 null */
            rent: components["schemas"]["DongRent"] | null;
            /** @description 동 대표점 통근. 닿지 않으면 null */
            commute: components["schemas"]["DongCommute"] | null;
            /**
             * Candidates
             * @description 하드 필터를 모두 통과한 건물 수(limit 전)
             */
            candidates: number;
            funnel: components["schemas"]["Funnel"];
            /**
             * Shortage Reason
             * @description candidates가 5개 미만일 때만 값이 있다. 처음으로 5개 밑이 된 단계
             */
            shortage_reason: ("NO_BUILDING_TYPE" | "FEW_BUILDINGS" | "FEW_IN_AREA_BAND" | "FEW_IN_BUDGET" | "FEW_IN_BUILD_YEAR" | "FEW_IN_COMMUTE") | null;
            /** Buildings */
            buildings: components["schemas"]["Building"][];
        };
        /** BuildingEnvelope */
        BuildingEnvelope: {
            /**
             * Success
             * @constant
             */
            success: true;
            data: components["schemas"]["BuildingData"];
            /** Error */
            error: null;
            meta: components["schemas"]["BuildingMeta"];
        };
        /** BuildingMeta */
        BuildingMeta: {
            /**
             * Rent Period
             * @description 월세 통계 기간 YYYY-MM~YYYY-MM
             */
            rent_period: string;
            sources: components["schemas"]["BuildingSources"];
            commute: components["schemas"]["BuildingCommuteMeta"];
            /**
             * Candidates
             * @description 모든 대상 동의 하드 필터 통과 건물 수 합
             */
            candidates: number;
            /**
             * Min Candidates
             * @description 이보다 적은 동에 shortage_reason을 붙인다
             */
            min_candidates: number;
            /**
             * Detached Dong Only
             * @description 요청에 단독다가구가 있다. 지번이 없어 건물 후보가 없고 동 시세에만 쓴다(D2)
             */
            detached_dong_only: boolean;
            /**
             * Safety Ranking
             * @description 안심 중요도(>0) 반영 상태. 전원 반영 applied, 일부 partial, 전원 NULL이면 요청의 기존 중요도로 unavailable, 기본 중요도로 fallback_partial·fallback_unavailable. 안심 중요도 생략·0이거나 후보가 없으면 키가 없다
             * @enum {string}
             */
            safety_ranking?: "applied" | "partial" | "unavailable" | "fallback_partial" | "fallback_unavailable";
        };
        /**
         * BuildingRequest
         * @description 지역 추천(S4)과 같은 조건 + 대상 행정동 + 건축연도 하한. 검증은 AreaRequest를 그대로 쓴다.
         *
         *     선호 면적은 area_band(건물 × 면적 구간 통계로 거른다), limit은 동마다 돌려줄 건물 수다.
         */
        BuildingRequest: {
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
            /**
             * Adm Cd10S
             * @description 대상 행정동(1~10개, 겹치면 거부). 모르는 코드는 422
             */
            adm_cd10s: string[];
            /**
             * Min Build Year
             * @description 건축연도 하한. 값이 있으면 건축연도를 모르는 건물도 뺀다
             */
            min_build_year?: number | null;
        };
        /** BuildingSafety */
        BuildingSafety: {
            /**
             * Band
             * @description 안심 구간. null = 모름(점수 NULL)
             */
            band: ("high" | "medium" | "low") | null;
            /**
             * Cctv Count
             * @description 반경 안 방범 CCTV 개소 수. null = 모름, 0 = 없음
             */
            cctv_count: number | null;
            /**
             * Bell Count
             * @description 반경 안 안전비상벨 개소 수(일체형 포함). null = 모름
             */
            bell_count: number | null;
            /**
             * Basis
             * @description building = 건물 좌표 기준, dong = 동 값을 쓴다
             * @enum {string}
             */
            basis: "building" | "dong";
        };
        /** BuildingSources */
        BuildingSources: {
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
            /** @description 예상 월세에 쓴 S7a 내보내기. 없으면 null(모든 expected가 recent_median) */
            rent_model: components["schemas"]["RentModelSource"] | null;
            /**
             * Rent Model Status
             * @description ok = 내보내기를 읽었다, not_configured = 설정이 없다, unavailable = 설정은 있지만 읽지 못했다(파일 없음·깨짐, 모든 expected가 recent_median)
             * @enum {string}
             */
            rent_model_status: "ok" | "not_configured" | "unavailable";
        };
        /** BuildingStation */
        BuildingStation: {
            /** Id */
            id: string;
            /** Name */
            name: string;
            /** Lines */
            lines: string[];
            /**
             * Walk Min
             * @description 직선거리 × 우회계수 ÷ 보행속도로 낸 추정 도보 분
             */
            walk_min: number;
            /**
             * Distance M
             * @description 가장 가까운 역까지 직선거리(m)
             */
            distance_m: number;
            /**
             * Far From Station
             * @description D4: 1km 안에 역이 없다
             */
            far_from_station: boolean;
            /**
             * Basis
             * @description building = 건물 좌표 기준, dong = 동 대표점 기준
             * @enum {string}
             */
            basis: "building" | "dong";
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
        /** DongCommute */
        DongCommute: {
            /** Minutes */
            minutes: number;
            /** Transfers */
            transfers: number;
            /**
             * Mode
             * @enum {string}
             */
            mode: "subway" | "walk_only";
        };
        /**
         * DongRent
         * @description 같은 유형(단독다가구 제외)·면적 구간의 동 시세(S1b rent_stats). 건물 값과 나란히 본다.
         */
        DongRent: {
            /** Median Rent */
            median_rent: number;
            /** Median Deposit */
            median_deposit: number;
            /** N */
            n: number;
            /**
             * Fallback
             * @enum {string}
             */
            fallback: "dong" | "gu" | "seoul";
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
        /** Expected */
        Expected: {
            /**
             * Source
             * @description model·baseline = S7a 내보내기(보증금 단계별), recent_median = S7a 결과가 없어 최근 중앙값(단계 하나)
             * @enum {string}
             */
            source: "model" | "baseline" | "recent_median";
            /**
             * Steps
             * @description 보증금 오름차순
             */
            steps: components["schemas"]["ExpectedStep"][];
            /** @description 화면에 표시할 예상 월세 단계 하나(PRD 5.5). model·baseline은 이유 문장에도 이 단계를 사용한다. min(보증금 상한, 건물 보증금 p75(표본 5건 미만이면 p50)) 이하 가장 높은 단계, 없으면 상한 이하 가장 낮은 단계. 상한이 모든 단계보다 낮으면 null. recent_median은 단계 하나라 상한 이하면 화면에 표시하고, 넘으면 null */
            shown: components["schemas"]["ExpectedStep"] | null;
        };
        /** ExpectedStep */
        ExpectedStep: {
            /**
             * Deposit
             * @description 보증금(만원)
             */
            deposit: number;
            /**
             * Rent
             * @description 그 보증금일 때 예상 월세(만원)
             */
            rent: number;
        };
        /** ExplanationData */
        ExplanationData: {
            /** Items */
            items: components["schemas"]["ExplanationResult"][];
        };
        /** ExplanationEnvelope */
        ExplanationEnvelope: {
            /**
             * Success
             * @default true
             * @constant
             */
            success: true;
            data: components["schemas"]["ExplanationData"];
            /** Error */
            error?: null;
            /** Meta */
            meta?: null;
        };
        /** ExplanationFacts */
        ExplanationFacts: {
            /** Adm Cd10 */
            adm_cd10: string;
            /** Station Id */
            station_id: string;
            /**
             * Median Rent
             * @description 월세 중앙값(만원)
             */
            median_rent: number;
            /** Commute Min */
            commute_min: number;
            /** Walk Min */
            walk_min: number;
            /** Budget Fit Share */
            budget_fit_share: number;
        };
        /** ExplanationItem */
        ExplanationItem: {
            /**
             * Id
             * @description 한 자리 순번 또는 facts.adm_cd10과 같은 행정동 코드
             */
            id: string;
            facts: components["schemas"]["ExplanationFacts"];
        };
        /** ExplanationRequest */
        ExplanationRequest: {
            /** Items */
            items: components["schemas"]["ExplanationItem"][];
        };
        /** ExplanationResult */
        ExplanationResult: {
            /** Id */
            id: string;
            /** Text */
            text: string;
            /**
             * Source
             * @enum {string}
             */
            source: "llm" | "template";
        };
        /**
         * Funnel
         * @description 하드 필터 단계별로 남은 건물 수(앞 단계를 통과한 것 중).
         */
        Funnel: {
            /**
             * Buildings
             * @description 요청 유형의 후보 건물(S6a 후보 기준 통과)
             */
            buildings: number;
            /** Area Band */
            area_band: number;
            /**
             * Budget
             * @description 최근 중앙값이 보증금·월세 상한 안
             */
            budget: number;
            /** Build Year */
            build_year: number;
            /**
             * Commute
             * @description = candidates
             */
            commute: number;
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
        /** Point */
        Point: {
            /** Lat */
            lat: number;
            /** Lng */
            lng: number;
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
        /**
         * Recent
         * @description 건물 × 선호 면적 구간의 최근 12개월 월세 신규 계약(S6a building_stats).
         */
        Recent: {
            /** Median Rent */
            median_rent: number;
            /** Median Deposit */
            median_deposit: number;
            /** Rent P25 */
            rent_p25: number;
            /** Rent P75 */
            rent_p75: number;
            /**
             * N
             * @description 표본 수. 인기 지표가 아니다(2025-09-30 이후 공개 건수 감소)
             */
            n: number;
            /**
             * Latest Contract
             * @description 가장 최근 계약일(YYYY-MM-DD)
             */
            latest_contract: string;
            /**
             * Small Sample
             * @description 표본이 적어 중앙값이 흔들릴 수 있다. 동 시세(dongs[].rent)와 나란히 본다
             */
            small_sample: boolean;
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
        /** RentModelSource */
        RentModelSource: {
            /**
             * As Of
             * @description S7a 원본 수집일(YYYY-MM-DD)
             */
            as_of: string;
            /**
             * Base Date
             * @description S7a 학습 마지막 날(YYYY-MM-DD)
             */
            base_date: string;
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
        /**
         * Safety
         * @description S10b 표시용 방범시설 현황(CCTV·안전비상벨 개소 수로 만든 대리지표. 범죄 통계가 아니다).
         */
        Safety: {
            /**
             * Band
             * @description 안심 구간. null = 모름(점수 NULL)
             */
            band: ("high" | "medium" | "low") | null;
            /**
             * Cctv Count
             * @description 반경 안 방범 CCTV 개소 수. null = 모름, 0 = 없음
             */
            cctv_count: number | null;
            /**
             * Bell Count
             * @description 반경 안 안전비상벨 개소 수(일체형 포함). null = 모름
             */
            bell_count: number | null;
        };
        /** SafetyFacilitiesData */
        SafetyFacilitiesData: {
            /**
             * Adm Cd10
             * @description 서울 행정동 코드 10자리(2026-07-01 기준)
             */
            adm_cd10: string;
            /**
             * Cctv
             * @description 승인 CCTV 점. 빈 목록은 0개, null은 모름
             */
            cctv: components["schemas"]["Point"][] | null;
            /**
             * Bell
             * @description 승인 안전비상벨 점. 일체형 설비 포함, null은 모름
             */
            bell: components["schemas"]["Point"][] | null;
        };
        /** SafetyFacilitiesEnvelope */
        SafetyFacilitiesEnvelope: {
            /**
             * Success
             * @constant
             */
            success: true;
            data: components["schemas"]["SafetyFacilitiesData"];
            /** Error */
            error: null;
            /** Meta */
            meta: null;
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
         * @description 항목별 중요도 0~100. 합이 100이 아니면 비율로 정규화한다(다섯 항목 합 0은 거부).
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
            /**
             * Safety
             * @description S10b 안심 중요도(기본 0). 생략·0이면 기존 순위·점수 그대로. 0보다 크면 meta.safety_ranking에 반영 상태가 나온다. 안심 값이 없는 후보는 안심을 뺀 나머지 중요도로 정렬한다(S10a 자료가 없는 동안은 모든 후보가 그렇다)
             */
            safety?: number;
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
    recommend_buildings_v1_recommendations_buildings_post: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["BuildingRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["BuildingEnvelope"];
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
    dong_safety_facilities_v1_dongs__adm_cd10__safety_facilities_get: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description 서울 행정동 코드 10자리(2026-07-01 기준) */
                adm_cd10: string;
            };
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
                    "application/json": components["schemas"]["SafetyFacilitiesEnvelope"];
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
    explain_v1_explanations_post: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ExplanationRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ExplanationEnvelope"];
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
        };
    };
}
