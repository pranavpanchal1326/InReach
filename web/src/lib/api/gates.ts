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

/**
 * What each check is called on screen, and what it asks of a letter.
 *
 * The names are the site's, so a person who read "Swap test" on the landing
 * page finds the same words beside their draft. G0 is the floor under the
 * others: it runs before a word is written and refuses when there are not
 * enough strong facts to say anything true.
 */
export const GATE_NAME: Record<string, string> = {
  G0: 'Enough to say',
  G1: 'Structure',
  G2: 'Phrases',
  G3: 'Rhythm',
  G4: 'Specificity',
  G5: 'Currency',
  G6: 'Entailment',
  G7: 'Swap test',
  G8: 'Machine tone',
};

export const GATE_ABOUT: Record<string, string> = {
  G0: 'At least two strong, specific facts to write from.',
  G1: 'Short, shaped like a letter, with one clear ask.',
  G2: 'None of the lines every founder has read before.',
  G3: 'Sentences that vary the way a person’s do.',
  G4: 'How much of it is about them, not you.',
  G5: 'Every fact still true at the moment you approve.',
  G6: 'The source says what the sentence says.',
  G7: 'It would not fit anyone else.',
  G8: 'It doesn’t read as generated.',
};

/** Why a refused draft was refused, as one plain sentence. */
export const GATE_REFUSAL: Record<string, string> = {
  G0: 'Not enough strong facts about them to write an honest letter yet.',
  G1: 'The letter came out the wrong shape: too long, or without one clear ask.',
  G2: 'It used phrases founders have read a hundred times.',
  G5: 'A fact it relied on is no longer true.',
  G6: 'A sentence said more than its source does.',
  G7: 'It could have been sent to someone else almost unchanged.',
  G8: 'It read as machine-written.',
};

export function gateName(gate: string): string {
  return GATE_NAME[gate] ?? gate;
}
