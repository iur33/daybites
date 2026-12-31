import type { SiteServices } from "./site-model";
import type { MonthView } from "./calendar";
import type { relevantProducts } from "./food-lookup";
import type { Entry, LedgerView, Meal, Mutation, Product, ProductDraft, Proposal } from "./journal";
import type { OfficialLookup } from "./food-library";

type TokenSummary = { total: number; missing: number };
export type AccountCapabilities = {
  members?: boolean;
  dataset?: boolean;
  siteUsage?: boolean;
};
export type Account = SiteServices & { id: string; name: string; local: boolean; capabilities?: AccountCapabilities; quota?: {tokens?: {
  since: string | null;
  self: TokenSummary;
  site?: TokenSummary & { requests: number; since: string | null };
  users?: (TokenSummary & { name: string; requests: number })[];
};day:string;used:number;extra:number;total:number|null;remaining:number|null} };
export const imageRoles = ["before", "after", "label", "food", "other"] as const;
export type ImageRole = (typeof imageRoles)[number];
export const maxPhotos = 6;
export const maxImageBytes = 1_500_000;
export type AnalysisMode = "record" | "amend" | "trial";
export type Exchange = { input: string; reply: string };
export type AnalysisRequest = {
  day: string; meal: Meal; mode: AnalysisMode; text: string; conversation?: Exchange[];
  queryOnly?: boolean; noWeb?: boolean;
};
export type AnalysisResponse = { proposal: Proposal; meal: Meal; roles?: ImageRole[] };
export type AnalyzerInput = Omit<AnalysisRequest, "day"> & {
  images: { url: string }[];
  entries: Entry[];
  references?: ReturnType<typeof relevantProducts>;
};
// Only the server constructs this scope. A tool cannot choose an account or write data.
export interface AnalysisScope {
  day: string;
  allowWeb: boolean;
  products: Product[];
  history: (daysAgo: number, meal: Meal) => Promise<Entry[]>;
  official?: OfficialLookup;
}
export type Analyzer = (input: AnalyzerInput, scope: AnalysisScope) => Promise<unknown>;
export type LabelReader = (text: string, images: AnalyzerInput["images"]) => Promise<ProductDraft>;

type WithoutId<T> = T extends unknown ? Omit<T, "requestId"> : never;
export type Action = WithoutId<Mutation>;
export type Photos = File[];
export interface JournalApi {
  session(): Promise<Account | null>;
  login(code: string): Promise<Account>;
  logout(): Promise<void>;
  history(month: string): Promise<MonthView>;
  read(day: string, fresh?: boolean): Promise<LedgerView>;
  invalidate?(days: string[]): void;
  write(day: string, mutation: Mutation): Promise<LedgerView>;
  analyze(input: AnalysisRequest, photos: Photos): Promise<AnalysisResponse>;
  scanLabel(text: string, photos: Photos): Promise<ProductDraft>;
}
