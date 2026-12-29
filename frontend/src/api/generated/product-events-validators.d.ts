// Generated from production response schemas. Run npm run contracts:generate.
import type { components } from './product-events-types';
export declare function validateProductEvent(value: unknown): value is components['schemas']['ProductEvent'];
export declare function validateProductMessageHidden(value: unknown): value is components['schemas']['ProductMessageHidden'];
export declare function validateProductMessageUpsert(value: unknown): value is components['schemas']['ProductMessageUpsert'];
export declare function validateProductResponseDisplay(value: unknown): value is components['schemas']['ProductResponseDisplay'];
export declare function validateProductResponsePreview(value: unknown): value is components['schemas']['ProductResponsePreview'];
export declare function validateProductTurnControl(value: unknown): value is components['schemas']['ProductTurnControl'];
export declare function validateProductTurnPresentation(value: unknown): value is components['schemas']['ProductTurnPresentation'];
export declare function validateProductContextUsage(value: unknown): value is components['schemas']['ProductContextUsage'];
