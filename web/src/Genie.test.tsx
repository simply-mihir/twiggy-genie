import { render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Genie } from "./Genie";

afterEach(() => vi.unstubAllGlobals());

it("keeps the same picture while someone types, so that it never blinks", () => {
  const { container, rerender } = render(<Genie here reading={false} />), first = container.querySelector(".spirit");
  expect(first?.tagName).toBe("CANVAS");
  for (const reading of [true, false, true]) rerender(<Genie here reading={reading} />);
  rerender(<Genie here={false} reading={false} />); rerender(<Genie here reading={false} />);
  expect(container.querySelector(".spirit")).toBe(first);
});

it("stands still for someone who asked for less motion", () => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  const { container } = render(<Genie here reading={false} />);
  expect(container.querySelector("svg.spirit")?.getAttribute("aria-hidden")).toBe("true");
  expect(container.querySelector("canvas")).toBeNull();
});
