import { emptyNutrition, nextAmount, trackedFields, type CatalogPortion, type Food } from "./journal";

export const ingredients = [
  ["oil", "油"], ["sugar", "糖"], ["honey", "蜂蜜"], ["soy", "酱油"], ["salt", "盐"],
] as const;

export function blankFood(name = ""): Food {
  return {
    name, unit: "g", amount: null, category: "food", weight: "unknown",
    source: "manual", note: "", nutrition: { ...emptyNutrition }, explicitAmount: true,
  };
}

// Older drafts record the source but have no editor flag. An explicitly
// cleared note also wins over a new estimate.
function userNote(food: Food): Pick<Food, "note" | "noteEdited"> | undefined {
  if (food.noteEdited || (food.source === "manual" && food.note)) {
    return { note: food.note, noteEdited: true };
  }
}

// Changing a number breaks the link to a label or recipe. A stale basis must
// never silently overwrite the edited nutrition when the server validates it.
export function asManual(food: Food): Food {
  return {
    ...blankFood(food.name), unit: food.unit, amount: food.amount, weight: food.weight,
    category: food.category, mealHint: food.mealHint, traceId: food.traceId,
    nutrition: food.nutrition, ...userNote(food),
  };
}

// Editing the same serving retains its user note. A different lookup must
// not inherit remarks about the previous food.
export function replaceServing(food: Food, next: Food): Food {
  const sameItem = food.name === next.name ||
    (!!food.catalog && food.catalog.code === next.catalog?.code);
  return {
    ...next, mealHint: food.mealHint, traceId: food.traceId,
    ...(sameItem ? userNote(food) : undefined),
  };
}

export function changeUnit(food: Food, unit: Food["unit"]): Food {
  if (unit === food.unit) return food;
  if (food.basis?.portion && food.amount) {
    const { basis } = food, { portion } = basis;
    if (portion && ((food.unit === portion.unit && unit === basis.unit) ||
        (food.unit === basis.unit && unit === portion.unit))) {
      const amount = unit === basis.unit ? food.amount * portion.size : food.amount / portion.size;
      return { ...food, amount, unit };
    }
  }
  return { ...asManual(food), unit, amount: null, weight: "unknown", nutrition: { ...emptyNutrition } };
}

export function resizeFood(food: Food, amount: number): Food {
  return food.amount ? nextAmount(food, amount) : { ...food, amount, explicitAmount: true };
}

export function servingStep(unit: Food["unit"]) {
  return unit === "g" || unit === "mL" ? 10 : 1;
}

// Stepping never removes a row, changes the unit or rounds a measured serving
// to a multiple of ten. Use the same nutrient basis as manual edits.
export function stepServing(food: Food, current: number | null, direction: -1 | 1) {
  if (current == null || !Number.isFinite(current) || current <= 0 || current > 50000) return;
  const next = Number((current + direction * servingStep(food.unit)).toFixed(6));
  if (next < 0.001 || next > 50000) return;
  const result = resizeFood(food, next);
  return validServing(result) ? result : undefined;
}

// Inline edits resize a serving proportionally. Re-open the calculator with
// the equivalent weights, so that seasoning is never counted a second time.
export function portionFor(food: Food, code: string): CatalogPortion {
  if (!food.catalog || !food.basis || !food.amount) {
    return { code, gross: food.unit === "g" && food.amount ? food.amount : 100 };
  }
  const ratio = food.amount / food.basis.amount;
  const copy = { ...food.catalog };
  const keys = ["gross", "discard", ...ingredients.map(([k]) => k)] as const;
  for (const k of keys) {
    const grams = copy[k];
    if (grams) copy[k] = Math.round(grams * ratio * 1000) / 1000;
  }
  if (copy.code !== code) {
    // A different recipe may include the oil or sauce already. Transfer only
    // edible base weight. Let the user explicitly add any further ingredients.
    return { code, gross: Math.round((copy.gross - (copy.discard ?? 0)) * 1000) / 1000 };
  }
  return copy;
}

export function validServing(food: Food) {
  return trackedFields.every(({ key }) => {
    const n = food.nutrition[key];
    return n == null || (Number.isFinite(n) && n >= 0 && n <= 100000);
  });
}
