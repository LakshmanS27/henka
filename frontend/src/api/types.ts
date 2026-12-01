import type { components } from "./generated/schema";

export type Repository = components["schemas"]["RepositoryView"];
export type Investigation = components["schemas"]["InvestigationView"];
export type Report = components["schemas"]["AnalysisReport"];
export type Finding = components["schemas"]["Finding"];
export type Evidence = components["schemas"]["Evidence"];
export type Symbol = components["schemas"]["Symbol"];
export type Provider = components["schemas"]["ProviderView"];
export type RepositoryInput = components["schemas"]["RepositoryCreate"];
export type InvestigationInput = components["schemas"]["InvestigationCreate"];
export type InvestigationPreview =
  components["schemas"]["InvestigationPreview"];
export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}
