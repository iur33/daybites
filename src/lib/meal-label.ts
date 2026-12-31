import { completeMeal } from "./meal-nutrients";
import { matches, normalized } from "./food-library";
import { nextAmount, type Food, type Product } from "./journal";

const perHundred = /每(?:100|百)(g|克|ml|毫升)/g;
const metric = (unit: string) => /^(?:ml|毫升)$/.test(unit) ? "mL" : "g";
const serving = /(\d+(?:\.\d+)?)(g|克|ml|毫升)/;
const energy = /(\d+(?:\.\d+)?)(千焦|kj|千卡|大卡|kcal)/g;

function nutrient(text: string, key: string) {
  const match = text.match(new RegExp(`(?:${key}):?(\\d+(?:\\.\\d+)?)(?:g|克)|(\\d+(?:\\.\\d+)?)(?:g|克)(?:${key})`));
  return match ? Number(match[1] ?? match[2]) : null;
}

// Bind explicit label data to the named item, never to a neighbouring dish
// or to an estimate produced by the model.
export function applyMealLabels(raw: string, foods: Food[], products: Product[]): Food[] {
  const text = normalized(raw);
  const labels = [...text.matchAll(perHundred)];
  if (!labels.length) return foods;
  return foods.map(food => {
    const name = normalized(food.name);
    if (food.partialSoup || food.source === "label" || !food.amount || (food.unit !== "g" && food.unit !== "mL") || food.official || !name ||
        matches(products, food.name).length ||
        foods.filter(f => normalized(f.name) === name).length !== 1) return food;
    const candidates = labels.filter(label => {
      const before = text.slice(0, label.index);
      const index = before.lastIndexOf(name);
      return index >= 0 && /^(?:\d+(?:\.\d+)?(?:g|克|ml|毫升))?[,(:、]*$/.test(before.slice(index + name.length));
    });
    if (candidates.length !== 1) return food;
    const label = candidates[0];
    if (metric(label[1]) !== food.unit) return food;
    const before = text.slice(0, label.index);
    const index = before.lastIndexOf(name);
    const portion = before.slice(index + name.length).match(serving)
      ?? before.slice(0,index).match(/(\d+(?:\.\d+)?)(g|克|ml|毫升)$/);
    if (portion && metric(portion[2]) !== food.unit) return food;
    const amount = portion ? Number(portion[1]) : food.amount;
    const tail = text.slice(label.index + label[0].length).split(/[);。\n]|每(?:100|百)/)[0];
    const parts: string[] = [];
    for (const part of tail.split(/[,、]/)) {
      if (part && !/^(?:[:含为]|能量|热量|蛋白质|脂肪|碳水|钠|膳食纤维|\d+(?:\.\d+)?(?:千焦|kj|千卡|大卡|kcal|(?:mg|毫克|g|克)(?:蛋白质|脂肪|碳水|钠|膳食纤维)))/.test(part)) break;
      parts.push(part);
    }
    const info = parts.join(",");
    const values = [...info.matchAll(energy)];
    if (values.length !== 1 || amount <= 0 || amount > 50000) return food;
    const [,value,unit] = values[0];
    const kcal = /kj|千焦/.test(unit) ? Math.round(Number(value) / 4.184 * 10) / 10 : Number(value);
    const sodium = info.match(/钠:?(\d+(?:\.\d+)?)(mg|毫克|g|克)|(\d+(?:\.\d+)?)(mg|毫克|g|克)钠/);
    const sodiumMg = sodium ? Number(sodium[1] ?? sodium[3]) * (["g","克"].includes(sodium[2] ?? sodium[4]) ? 1000 : 1) : null;
    const fiberG = nutrient(info, "膳食纤维");
    const protein = nutrient(info, "蛋白质");
    const fat = nutrient(info, "脂肪");
    const carbs = nutrient(info, "碳水化合物|碳水");
    if (kcal > 1000 || (protein ?? 0)+(fat ?? 0)+(carbs ?? 0) > 101) return food;
    return completeMeal(nextAmount({
      ...food, source: "label", fromLibrary: false,
      category: name.endsWith("蛋白粉") ? "supplement" : food.category,
      basis: { amount: 100, unit: food.unit, nutrition: { kcal, protein, fat, carbs, ...(sodiumMg != null && { sodiumMg }), ...(fiberG != null && { fiberG }) } },
      note: "按你提供的每 100 " + (food.unit === "g" ? "克" : "毫升") + "营养信息换算",
    }, amount), food);
  });
}
