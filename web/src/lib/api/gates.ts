/**
 * §7.9's gate vocabulary, read from `contract.json` rather than retyped.
 *
 * Two screens decide what to draw from this: S4 renders every gate's verdict,
 * and the review queue renders `failed_gate` as the reason a draft was
 * refused. Both were wrong about it once — S4 drew G3 and G4 as pass/fail
 * verdicts, and the queue's story fixture named G4 as a failure, which is
 * data the API cannot produce. §8.10 measured G3 and G4 *inverted* (AUC 0.393
 * and 0.319), so drawing either as a finding tells a reviewer the opposite of
 * what was measured.
 *
 * `api/tests/test_m7_contract.py` asserts these two lists against
 * `margin.generate.gates.GATE_ORDER` and `.TELEMETRY`, so a gate added or
 * reclassified in the backend fails there rather than here.
 */

import CONTRACT from './contract.json';

/** The gates that can reject a draft, in the order they run. */
export const GATE_ORDER: readonly string[] = CONTRACT.gates.order;

/** G3 and G4: statistics, never verdicts. Both always abstain. */
export const TELEMETRY: ReadonlySet<string> = new Set(CONTRACT.gates.telemetry);

export function isTelemetry(gate: string): boolean {
  return TELEMETRY.has(gate);
}
