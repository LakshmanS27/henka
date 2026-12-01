import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "../src/app/App";
import { getToken, setToken } from "../src/api/client";

beforeEach(() => {
  sessionStorage.clear();
});
afterEach(() => {
  vi.restoreAllMocks();
});

function renderApp() {
  return render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <MemoryRouter>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

test("a new session asks for a token without inventing investigations", () => {
  renderApp();
  expect(
    screen.getByRole("heading", { name: /Understand what/ }),
  ).toBeInTheDocument();
  expect(screen.getByLabelText("Access token")).toHaveAttribute(
    "type",
    "password",
  );
  expect(screen.queryByText("Findings identified")).not.toBeInTheDocument();
});

test("invalid credentials show server error and clear the temporary token", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(
      JSON.stringify({
        error: {
          code: "unauthorized",
          message: "A valid local access token is required",
        },
      }),
      { status: 401, headers: { "Content-Type": "application/json" } },
    ),
  );
  renderApp();
  await userEvent.type(screen.getByLabelText("Access token"), "invalid");
  await userEvent.click(
    screen.getByRole("button", { name: "Connect workspace" }),
  );
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "A valid local access token is required",
  );
  expect(getToken()).toBe("");
});

test("a connected empty repository shows the real empty state", async () => {
  setToken("test-session-token");
  vi.spyOn(globalThis, "fetch").mockImplementation(
    async () =>
      new Response(JSON.stringify({ items: [], next_cursor: null }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
  );
  renderApp();
  expect(
    await screen.findByText("Your next change starts here"),
  ).toBeInTheDocument();
  expect(
    screen.getByRole("button", { name: "New investigation" }),
  ).toBeInTheDocument();
});
