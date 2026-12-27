export interface Submission<A> { id: string; message: string; action?: A; conversation?: string }
/** A new logical message gets a fresh ID. Retry reuses the whole submission, ID included. */
export const submission = <A>(message: string, action?: A, conversation?: string): Submission<A> =>
  ({ id: crypto.randomUUID(), message, action, conversation });
