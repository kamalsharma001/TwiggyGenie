import { expect, it } from "vitest";
import { submission } from "./requestId";
it("gives each new submission its own id", () => expect(submission("a").id).not.toBe(submission("a").id));
