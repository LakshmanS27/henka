import type {
  Investigation,
  InvestigationInput,
  InvestigationPreview,
  Page,
  Provider,
  Repository,
  RepositoryInput,
} from "./types";

const TOKEN_KEY = "henka-session-token";

export function getToken(): string {
  return sessionStorage.getItem(TOKEN_KEY) ?? "";
}
export function setToken(token: string): void {
  if (token) sessionStorage.setItem(TOKEN_KEY, token);
  else sessionStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${getToken()}`,
      ...options.headers,
    },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const message =
      body?.error?.message ??
      body?.message ??
      body?.detail?.message ??
      (typeof body?.detail === "string" ? body.detail : null);
    throw new ApiError(
      response.status,
      message ?? `Request failed (${response.status}).`,
    );
  }
  return response.json() as Promise<T>;
}

export const api = {
  repositories: () => request<Page<Repository>>("/repositories"),
  registerRepository: (data: RepositoryInput) =>
    request<Repository>("/repositories", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  investigations: (cursor?: string) =>
    request<Page<Investigation>>(
      `/investigations${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""}`,
    ),
  investigation: (id: string) =>
    request<Investigation>(`/investigations/${encodeURIComponent(id)}`),
  createInvestigation: (data: InvestigationInput) =>
    request<Investigation>("/investigations", {
      method: "POST",
      body: JSON.stringify(data),
      headers: { "Idempotency-Key": crypto.randomUUID() },
    }),
  previewInvestigation: (data: InvestigationInput) =>
    request<InvestigationPreview>("/investigations/preview", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  cancel: (id: string) =>
    request<Investigation>(`/investigations/${encodeURIComponent(id)}/cancel`, {
      method: "POST",
    }),
  providers: () => request<{ items: Provider[] }>("/providers"),
  async exportReport(id: string, format: "json" | "markdown"): Promise<void> {
    const response = await fetch(
      `/api/v1/investigations/${encodeURIComponent(id)}/report?format=${format}`,
      { headers: { Authorization: `Bearer ${getToken()}` } },
    );
    if (!response.ok)
      throw new ApiError(response.status, "The report could not be exported.");
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = `henka-${id}.${format === "json" ? "json" : "md"}`;
    document.body.append(link);
    link.click();
    link.remove();
    // Let the browser start consuming the blob before releasing its URL.
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  },
};
