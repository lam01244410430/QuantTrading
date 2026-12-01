import { afterEach, describe, expect, it, vi } from "vitest";
import { backendFetch } from "../src/lib/backend";

afterEach(() => {
  vi.useRealTimers();
});

function pendingFetch(onSignal: (signal: AbortSignal) => void): typeof fetch {
  return (async (_input: RequestInfo | URL, init?: RequestInit) => {
    const signal = init?.signal as AbortSignal;
    onSignal(signal);
    return new Promise<Response>((_resolve, reject) => {
      signal.addEventListener(
        "abort",
        () => reject(new DOMException("Aborted", "AbortError")),
        { once: true },
      );
    });
  }) as typeof fetch;
}

describe("backendFetch timeout", () => {
  it("supports the 60-second Knowledge ask timeout", async () => {
    vi.useFakeTimers();
    let signal: AbortSignal | undefined;
    const request = backendFetch("/slow-ask", {
      fetchImpl: pendingFetch((value) => {
        signal = value;
      }),
      timeoutMs: 60_000,
    });

    await vi.advanceTimersByTimeAsync(15_000);
    expect(signal?.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(45_000);
    await expect(request).resolves.toMatchObject({
      status: 503,
      error: "Backend request timed out",
    });
  });

  it("keeps the default 15-second timeout when no override is provided", async () => {
    vi.useFakeTimers();
    let signal: AbortSignal | undefined;
    const request = backendFetch("/regular", {
      fetchImpl: pendingFetch((value) => {
        signal = value;
      }),
    });

    await vi.advanceTimersByTimeAsync(14_999);
    expect(signal?.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    await expect(request).resolves.toMatchObject({
      status: 503,
      error: "Backend request timed out",
    });
  });
});
