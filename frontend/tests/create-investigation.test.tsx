import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import { CreateInvestigation } from "../src/features/investigations/CreateInvestigation";
import { ReviewCoverage } from "../src/features/investigations/ReviewCoverage";
import { reportFixture } from "./fixtures";

const preview = {
  source_mode: "working-tree",
  review_policy: "standard",
  base_sha: "a".repeat(40),
  target_sha: "a".repeat(40),
  capture_hash: "c".repeat(64),
  provider_profile_id: null,
  changed_files: [
    { path: "pricing.py", status: "modified", tracked: true, selected: true },
  ],
  excluded_paths: [],
  untracked_candidates: ["new_test.py"],
  scope_warnings: [],
  forecast: {
    basis: "diff-metadata",
    estimated_input_tokens: null,
    estimated_output_tokens: null,
    estimated_cost_usd: null,
    estimated_model_calls: null,
    context_window_tokens: null,
    max_packet_input_tokens: null,
    coverage: "bounded",
    cache_available: false,
    limitations: [],
  },
};
function json(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
function setup() {
  const requests: { path: string; body: Record<string, unknown> }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, options) => {
    const path = String(input);
    if (options?.method === "POST") {
      const body = JSON.parse(String(options.body)) as Record<string, unknown>;
      requests.push({ path, body });
      if (path.endsWith("/preview"))
        return json({
          ...preview,
          source_mode: body.source_mode,
          review_policy: body.review_policy,
        });
      return json({ error: { message: "Controlled creation response" } }, 409);
    }
    if (path.endsWith("/repositories"))
      return json({
        items: [
          {
            id: "repo1",
            name: "Shop",
            path: "/repositories/shop",
            data_policy: "local_only",
          },
        ],
      });
    return json({
      items: [
        {
          id: "local",
          model: "small-model",
          provider: "local",
          local: true,
          configured: true,
        },
      ],
    });
  });
  render(
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: {
            queries: { retry: false },
            mutations: { retry: false },
          },
        })
      }
    >
      <MemoryRouter>
        <CreateInvestigation open onClose={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return requests;
}
afterEach(() => vi.restoreAllMocks());

test("working edits require a fresh preview and creation includes its capture identity", async () => {
  const requests = setup();
  await screen.findByRole("option", { name: "Shop" });
  await userEvent.selectOptions(screen.getByLabelText("Repository"), "repo1");
  expect(screen.getByLabelText("Changes to review")).toHaveValue(
    "working-tree",
  );
  expect(
    screen.getByRole("button", { name: "Start investigation" }),
  ).toBeDisabled();
  await userEvent.click(
    screen.getByRole("button", { name: "Preview changes and budget" }),
  );
  await screen.findByText("Review preview");
  expect(
    screen.getByRole("button", { name: "Start investigation" }),
  ).toBeEnabled();
  await userEvent.click(
    screen.getByRole("button", { name: "Start investigation" }),
  );
  await screen.findByRole("alert");
  const creation = requests.find(
    (request) => request.path === "/api/v1/investigations",
  );
  expect(creation?.body).toMatchObject({
    source_mode: "working-tree",
    base: "HEAD",
    untracked_paths: [],
    expected_capture_hash: "c".repeat(64),
  });
});

test("selecting new files invalidates the preview and explicitly adds only selected paths", async () => {
  const requests = setup();
  await screen.findByRole("option", { name: "Shop" });
  await userEvent.selectOptions(screen.getByLabelText("Repository"), "repo1");
  await userEvent.click(
    screen.getByRole("button", { name: "Preview changes and budget" }),
  );
  await screen.findByText("Review preview");
  await userEvent.click(screen.getByRole("checkbox", { name: "new_test.py" }));
  expect(
    screen.getByRole("button", { name: "Start investigation" }),
  ).toBeDisabled();
  expect(screen.getByText("Preview needs refreshing")).toBeInTheDocument();
  await userEvent.click(
    screen.getByRole("button", { name: "Preview changes and budget" }),
  );
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "Start investigation" }),
    ).toBeEnabled(),
  );
  expect(requests.at(-1)?.body.untracked_paths).toEqual(["new_test.py"]);
});

test("changing the review budget invalidates its forecast", async () => {
  setup();
  await screen.findByRole("option", { name: "Shop" });
  await userEvent.selectOptions(screen.getByLabelText("Repository"), "repo1");
  await userEvent.selectOptions(
    screen.getByLabelText("Investigation mode"),
    "single-agent",
  );
  await userEvent.selectOptions(
    screen.getByLabelText("Model provider"),
    "local",
  );
  await userEvent.click(
    screen.getByRole("button", { name: "Preview changes and budget" }),
  );
  await screen.findByText("Review preview");
  await userEvent.selectOptions(
    screen.getByLabelText("Review budget"),
    "quick",
  );
  expect(
    screen.getByRole("button", { name: "Start investigation" }),
  ).toBeDisabled();
});

test("a blocked AI run is visibly distinguished from a completed review with no findings", () => {
  render(
    <ReviewCoverage
      report={{
        ...reportFixture,
        metadata: { ai: { complete: false, budget: { model_calls: 0 } } },
      }}
      requestedMode="single-agent"
    />,
  );
  expect(screen.getByText(/AI review did not run/)).toBeInTheDocument();
  expect(screen.getByText(/static findings/)).toBeInTheDocument();
});
