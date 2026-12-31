import { estimateSettingsSchema, type EstimateSettings } from "./estimate-settings";
import { z } from "zod";
import type { ModelProvider } from "./site-model";

export const nutritionFields = [
  { key: "kcal", label: "热量", unit: "kcal" },
  { key: "carbs", label: "碳水", unit: "g" },
  { key: "protein", label: "蛋白质", unit: "g" },
  { key: "fat", label: "脂肪", unit: "g" },
] as const;

export const trackedFields = [
  ...nutritionFields,
  { key: "sodiumMg", label: "钠", unit: "mg" },
  { key: "fiberG", label: "膳食纤维", unit: "g" },
] as const;

const nutritionValue = z.number().finite().nonnegative().max(100_000).nullable();
export const nutritionSchema = z.object({
  kcal: nutritionValue,
  carbs: nutritionValue,
  protein: nutritionValue,
  fat: nutritionValue,
  sodiumMg: nutritionValue.optional(), fiberG: nutritionValue.optional(),
});
export type Nutrition = z.infer<typeof nutritionSchema>;
export const dailyGoalsSchema = nutritionSchema.omit({ sodiumMg: true, fiberG: true }).extend({
  sodiumLimitMg: nutritionValue.optional(), fiberMinimumG: nutritionValue.optional(),
});
export type DailyGoals = z.infer<typeof dailyGoalsSchema>;
export const emptyNutrition: Nutrition = { kcal: null, carbs: null, protein: null, fat: null };

export const meals = [
  { id: "breakfast", label: "早餐" },
  { id: "lunch", label: "午餐" },
  { id: "dinner", label: "晚餐" },
  { id: "snack", label: "加餐" },
] as const;

export const mealSchema = z.enum(["breakfast", "lunch", "dinner", "snack"]);
export type Meal = z.infer<typeof mealSchema>;
export const categorySchema = z.enum(["food", "drink", "snack", "supplement"]);
export const categoryLabels = { food: "食物", drink: "饮品", snack: "零食", supplement: "补剂" };
export const countUnitSchema = z.enum(["份", "杯", "瓶", "个", "碗", "颗", "勺", "片", "块", "袋", "包", "根", "条", "盒", "粒", "罐"]);
export const unitSchema = z.enum(["g", "mL", ...countUnitSchema.options]);
export const weightSchema = z.enum(["unknown", "cooked", "raw", "bone_in"]);
export const weightLabels = { unknown: "", cooked: "熟重", raw: "生重", bone_in: "带骨重" };
export const sourceSchema = z.enum(["estimate", "label", "manual", "official"]);
export const sourceLabels = { estimate: "估算", label: "营养标签", manual: "手动记录", official: "官网营养表" };

const quantity = z.number().positive().max(50_000);
export const dishServingSchema = z.object({
  amount:quantity, unit:z.enum(["g",...countUnitSchema.options]), grams:quantity,
}).refine(s=>(s.unit!=="g" || s.grams===1) && s.amount*s.grams<=50000);
const foodName = z.string().trim().min(1).max(100);
const aliases = z.array(foodName).max(10);
export const basisSchema = z.object({
  amount: quantity, unit: unitSchema, nutrition: nutritionSchema,
  // One count unit contains this much of the label's g or mL.
  portion: z.object({ unit: countUnitSchema, size: quantity, estimated: z.boolean().optional() }).optional(),
}).refine(b => !b.portion || b.unit === "g" || b.unit === "mL");
export type Basis = z.infer<typeof basisSchema>;
export const productSchema = z.object({
  name: foodName, aliases, category: categorySchema, basis: basisSchema,
  source: z.enum(["label", "estimate"]),
}).refine(p => Object.values(p.basis.nutrition).some(n => n !== null));
export type ProductDraft = z.infer<typeof productSchema>;
export type Product = ProductDraft & { id: string; official?:Food["official"] };

export function basisFactor(basis: Basis, amount: number, unit: Basis["unit"]) {
  if (basis.unit === unit) return amount / basis.amount;
  if (basis.portion?.unit === unit) return amount * basis.portion.size / basis.amount;
  return null;
}

export function estimatedPortion(food: Food) {
  const portion = food.basis?.portion;
  return portion?.estimated && portion.unit === food.unit;
}

// A snapshot of the sources actually selected for one food or answer.
export const evidenceSchema = z.object({
  kind: z.enum(["library", "history", "official", "web"]),
  title: z.string().trim().min(1).max(120),
  detail: z.string().trim().min(1).max(260),
  url: z.url({ protocol: /^https$/ }).max(1200).optional(),
});
export type EvidenceSource = z.infer<typeof evidenceSchema>;
export const researchSchema = z.object({
  sources: z.array(evidenceSchema).min(1).max(5),
  comparison: z.string().trim().max(300),
});
export type Research = z.infer<typeof researchSchema>;

// An editable calculation basis, in grams. Keep it separate from user-entered totals.
const ingredientGrams = z.number().finite().min(0).max(50_000).optional();
export const catalogPortionSchema = z.object({
  code: foodName, gross: quantity, discard: ingredientGrams, oil: ingredientGrams,
  honey: ingredientGrams, sugar: ingredientGrams, salt: ingredientGrams, soy: ingredientGrams,
});
export type CatalogPortion = z.infer<typeof catalogPortionSchema>;

export const foodSchema = z.object({
  catalog: catalogPortionSchema.optional(),
  partialSoup: z.boolean().optional(),
  skipDish:z.boolean().optional(),
  differentRecipe:z.boolean().optional(),
  estimateRange:z.tuple([z.number().nonnegative(),z.number().nonnegative()]).optional(),
  traceId: z.uuid().optional(),
  noteEdited: z.literal(true).optional(),
  mealHint: mealSchema.optional(),
  name: foodName,
  amount: quantity.nullable(),
  unit: unitSchema,
  weight: weightSchema,
  category: categorySchema,
  nutrition: nutritionSchema,
  source: sourceSchema,
  explicitAmount: z.boolean(),
  note: z.string().trim().max(300),
  basis: basisSchema.optional(),
  research: researchSchema.optional(),
  fromLibrary: z.boolean().optional(),
  official: z.object({
    url: z.url({ protocol: /^https$/ }).max(500),
    checkedAt: z.iso.datetime(), explanation: z.string().min(1).max(250).default("按官网公布的标准份量换算。"),
  }).optional(),
});
export type Food = z.infer<typeof foodSchema>;
export type Entry = Food & {
  id: string;
  groupId: string;
  day: string;
  meal: Meal;
  status: "recorded" | "trial";
  createdAt: string;
};

export const daySchema = z.iso.date();
export type MealStatus = { day: string; meal: Meal };
export const measureSchema=z.object({name:foodName,scoops:quantity,grams:quantity});
export type Measure=z.infer<typeof measureSchema>;
export type Ledger = { measures?:Measure[]; dishes?:import("./dishes").DishView[]; habits?:string[]; estimateSettings?: EstimateSettings; entries: Entry[]; skipped: MealStatus[]; goals: DailyGoals; products?: Product[]; suggestions?: Product[] };
export type DayMetrics = {
  count: number;
  totals: Required<Nutrition>;
  missing: Record<keyof Nutrition, number>;
};
export type LedgerView = Ledger & { metrics?: DayMetrics; contributionEpoch?: string; shareWording?: boolean; day: string; undoToken: string | null; analysisEnabled: boolean; analysisProvider?: ModelProvider };

const mutationBase = z.object({ requestId: z.uuid() });
const entryIdSchema = z.uuid();
export const changeSchema = z.object({ entryId: entryIdSchema.nullable(), food: foodSchema, aliases: aliases.optional(), askToRemember: z.boolean().optional() });
export type FoodChange = z.infer<typeof changeSchema>;
export const batchItem=z.object({
  id:entryIdSchema, day:daySchema.optional(), meal:mealSchema.optional(), remove:z.boolean().optional(),
  grams:quantity.optional(), milliliters:quantity.optional(),
}).refine(edit => edit.grams == null || edit.milliliters == null);
export const revisionSchema = z.discriminatedUnion("op", [
  // A server that only knows "batch" must reject the whole volume edit.
  z.object({
    op: z.enum(["batch", "batchWithVolume"]),
    edits: z.array(batchItem).min(1).max(20),
    snapshots: z.record(daySchema,z.string().max(200000)),
  }).refine(batch => (batch.op === "batchWithVolume") === batch.edits.some(edit => edit.milliliters != null)),
  z.object({ op: z.literal("move"), meal: mealSchema }),
  z.object({ op: z.enum(["grams", "milliliters"]), amount: quantity }),
  z.object({ op: z.literal("delete") }),
  z.object({ op: z.literal("replace"), food:foodSchema.pick({
    name:true,amount:true,unit:true,category:true,weight:true,nutrition:true,source:true,note:true,explicitAmount:true,
  }).extend({amount:quantity,unit:z.enum(["g","mL"]),source:z.literal("estimate")}) }),
]);
export type Revision = z.infer<typeof revisionSchema>;

export const editUnits = { grams: "g", milliliters: "mL" } as const;

export function singleResize(revision: Revision) {
  if (!("edits" in revision)) return "amount" in revision;
  if (revision.edits.length !== 1) return false;
  const [edit] = revision.edits;
  return (edit.grams != null || edit.milliliters != null) && !edit.remove && !edit.day && !edit.meal;
}

const wording = z.array(z.string().max(800)).max(100).optional().catch(undefined);
export const mutationSchema = z.discriminatedUnion("kind", [
  mutationBase.extend({
    kind: z.literal("save"), day: daySchema, meal: mealSchema, status: z.enum(["recorded", "trial"]),
    changes: z.array(changeSchema).min(1).max(20),
    contribution: z.object({
      corrections: wording, manualEdits: wording, epoch: z.uuid(), text: z.string().max(800), hasImages: z.boolean(), corrected: z.boolean(), usedModel:z.boolean(),
    }).optional(),
    collectDishes:z.boolean().optional(),
    handledReferences:z.boolean().optional(),
    dishChoices:z.array(z.object({name:foodName,fix:z.boolean()})).max(20).optional(),
    duplicateCheck: z.string().max(64).optional(),
  }),
  mutationBase.extend({
    kind: z.literal("reviseDay"), day: daySchema,
    snapshot: z.string().max(200000),
    entryIds: z.array(entryIdSchema).min(1).max(200),
    revision: revisionSchema,
    correctionText: wording,
  }),
  mutationBase.extend({kind:z.literal("dish"),name:foodName,op:z.enum(["forget","fix","unfix","rename","edit"]),
    fixed:nutritionSchema.nullable().optional(), serving:dishServingSchema.optional(),
    recipe:z.string().trim().max(120).optional(),newName:foodName.optional(),sampleId:z.uuid().optional(),expected:nutritionSchema.optional()}),
  mutationBase.extend({kind:z.literal("measure"),value:measureSchema,previous:measureSchema.optional(),remove:z.boolean()}),
  mutationBase.extend({kind:z.literal("acceptReference"),product:productSchema,
  official: z.object({
    url: z.url({ protocol: /^https$/ }).max(500),
    checkedAt: z.iso.datetime(), explanation: z.string().min(1).max(250).default("按官网公布的标准份量换算。"),
  }).optional(),
  }),
  mutationBase.extend({kind:z.literal("habit"), previous:z.string().trim().min(1).max(120).optional(), text:z.string().trim().min(1).max(120), remove:z.boolean()}),
  mutationBase.extend({ kind: z.literal("delete"), entryId: entryIdSchema }),
  mutationBase.extend({
    kind: z.literal("deleteMeal"), day: daySchema, meal: mealSchema,
    entryIds: z.array(entryIdSchema).min(1),
  }),
  mutationBase.extend({ kind: z.literal("confirm"), entryId: entryIdSchema }),
  mutationBase.extend({ kind: z.literal("skip"), day: daySchema, meal: mealSchema, skipped: z.boolean() }),
  mutationBase.extend({ kind: z.literal("estimateSettings"), settings: estimateSettingsSchema }),
  mutationBase.extend({ kind: z.literal("goals"), goals: dailyGoalsSchema }),
  mutationBase.extend({ kind: z.literal("remember"), products: z.array(productSchema).min(1).max(20), productId: z.uuid().optional() }),
  mutationBase.extend({ kind: z.literal("answerSuggestion"), entryId: entryIdSchema, accept: z.boolean() }),
  mutationBase.extend({ kind: z.literal("forget"), productId: z.uuid() }),
  mutationBase.extend({ kind: z.literal("undo"), token: z.uuid() }),
]);
export type Mutation = z.infer<typeof mutationSchema>;

const chinaDateFormat = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
});
export function beijingDate(now = new Date()) {
  const parts = Object.fromEntries(chinaDateFormat.formatToParts(now).map(part => [part.type, part.value]));
  return [parts.year, parts.month, parts.day].join("-");
}

export function offsetDay(day: string, offset: number) {
  const date = new Date(day + "T00:00:00Z");
  date.setUTCDate(date.getUTCDate() + offset);
  return date.toISOString().slice(0, 10);
}

export function beijingMeal(now = new Date()): Meal {
  const hour = Number(new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Shanghai", hourCycle: "h23", hour: "2-digit",
  }).format(now));
  if (hour < 10) return "breakfast";
  if (hour < 15) return "lunch";
  if (hour < 22) return "dinner";
  return "snack";
}

export function shortDate(day: string) {
  const [, month, date] = day.split("-");
  return `${Number(month)}月${Number(date)}日`;
}

export const displayNumber = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 });

export function scaleNutrition(nutrition: Nutrition, factor: number): Nutrition {
  const result = { ...emptyNutrition };
  for (const { key } of trackedFields) {
    const amount = nutrition[key];
    if (amount === undefined) continue;
    result[key] = amount === null ? null : Math.round(amount * factor * 100) / 100;
  }
  return result;
}

export function sumNutrition(items: readonly Food[]) {
  const totals = { ...emptyNutrition };
  const missing: (typeof nutritionFields[number]["key"])[] = [];
  for (const { key } of nutritionFields) {
    const known = items.map((item) => item.nutrition[key]).filter((value) => value !== null);
    if (known.length) totals[key] = known.reduce((sum, value) => sum + value, 0);
    if (known.length < items.length) missing.push(key);
  }
  return { totals, missing };
}

// Estimate gaps separately from measured values without modifying the product basis.
export function scaledMeal(basis: Basis, factor: number, previous: Nutrition, change: number) {
  const values = scaleNutrition(basis.nutrition, factor);
  const extra = scaleNutrition(previous, change);
  for (const { key } of trackedFields) {
    if (values[key] == null && extra[key] != null) values[key] = extra[key];
  }
  return values;
}

export function nextAmount(food: Food, amount: number): Food {
  const basis = food.basis && basisFactor(food.basis, amount, food.unit) !== null ? food.basis
    : food.amount === null ? undefined : { amount: food.amount, unit: food.unit, nutrition: food.nutrition };
  return {
    ...food,
    basis,
    amount,
    explicitAmount: true,
    estimateRange: food.estimateRange && food.amount ? [food.estimateRange[0]*amount/food.amount,food.estimateRange[1]*amount/food.amount] : undefined,
    nutrition: basis ? scaledMeal(basis, basisFactor(basis, amount, food.unit)!, food.nutrition, food.amount ? amount / food.amount : 1) : { ...emptyNutrition },
  };
}

export type Proposal =
  | { kind: "answer"; text: string; research?: Research }
  | { kind: "remember"; products: ProductDraft[] }
  | { kind: "save"; status: "recorded" | "trial"; changes: FoodChange[] }
  | { kind: "clarify"; question: string; research?: Research }
  | { kind: "select"; question: string; entryIds: string[]; amount: number }
  | { kind: "view"; day: string }
  | { kind: "skip"; meal: Meal }
  | { kind: "confirm"; entryId: string };
