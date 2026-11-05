// api-types.mjs의 타입 선언(codegen.test.ts가 가져다 쓴다).
export declare const CONTRACT: string
export declare const SNAPSHOT: string
export declare const GENERATED: string
export declare function generateSchemaTypes(spec: unknown): Promise<string>
